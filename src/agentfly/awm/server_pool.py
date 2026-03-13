"""AWM Server Pool Manager.

Manages a pool of persistent AWM server processes with per-slot DB isolation.
Each slot runs a FastAPI+MCP server for a specific scenario. On release, the
slot's DB is reset via the server's ``/_reset`` endpoint (no process restart).

Global slot limit + LRU eviction ensures bounded resource usage across scenarios.

Key design decisions (v2):
- OS ephemeral ports (port=0) eliminate port conflicts between workers
- SlotState state machine for explicit lifecycle tracking
- /_identity endpoint for server identity verification
- Preflight checks (serial + concurrent) before training starts
- PID file tracking for stale process cleanup
"""
from __future__ import annotations

import ast
import asyncio
import enum
import hashlib
import json
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .debug_logging import AWMDebugRunLogger

logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("VERL_LOGGING_LEVEL", "WARN"))

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


class SlotState(enum.Enum):
    FREE = "free"
    STARTING = "starting"
    READY = "ready"
    IN_USE = "in_use"
    BROKEN = "broken"


@dataclass
class ScenarioInfo:
    scenario: str
    full_code: str
    template_db_path: str          # read-only DB template
    toolset_hash: str = ""         # hash of tool names for identity verification
    tool_names: list[str] = field(default_factory=list)
    cached_tools_text: str = ""    # compressed tools/list cache


@dataclass
class ServerSlot:
    port: int                      # 0 = ephemeral (assigned on startup)
    process: subprocess.Popen | None
    scenario: str
    instance_db_path: str
    template_db_path: str
    base_url: str
    in_use: bool = False
    mcp_session_id: str | None = None
    last_used: float = 0.0
    reset_count: int = 0
    slot_index: int = 0
    state: SlotState = SlotState.FREE
    stderr_file: Any = None        # open file handle for stderr
    owner_instance_id: str | None = None
    acquire_seq: int = 0
    acquired_at: float = 0.0
    last_activity_at: float = 0.0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)


# ---------------------------------------------------------------------------
# Code generation helpers
# ---------------------------------------------------------------------------

_RESET_ENDPOINT_CODE = '''
# --- Injected by ServerPoolManager ---
import shutil as _shutil
import hashlib as _hashlib
_TEMPLATE_DB = os.environ.get("TEMPLATE_DB_PATH", "")
_INSTANCE_DB = os.environ.get("INSTANCE_DB_PATH", "")
_reset_counter = 0

def _find_engine():
    """Find SQLAlchemy engine from common variable names."""
    import gc
    from sqlalchemy import Engine as _Engine
    for name in ("engine", "_engine", "db_engine", "sql_engine"):
        obj = globals().get(name)
        if obj is not None and hasattr(obj, "dispose"):
            return obj
    # Fallback: search gc for Engine instances
    for obj in gc.get_referrers(_Engine):
        if isinstance(obj, dict):
            for v in obj.values():
                if isinstance(v, _Engine):
                    return v
    return None

@app.post("/_reset")
def _reset_database():
    """Dispose SQLAlchemy connections, overwrite DB with template, reconnect."""
    global _reset_counter
    _reset_counter += 1
    _eng = _find_engine()
    disposed = False
    if _eng is not None:
        _eng.dispose()
        disposed = True
    tpl_hash = ""
    if _TEMPLATE_DB and _INSTANCE_DB:
        _shutil.copy2(_TEMPLATE_DB, _INSTANCE_DB)
        with open(_TEMPLATE_DB, "rb") as _f:
            tpl_hash = _hashlib.md5(_f.read()).hexdigest()[:8]
    return {"status": "ok", "reset_count": _reset_counter, "disposed": disposed, "template_hash": tpl_hash}
'''

# Identity endpoint code — injected into server for runtime verification
_IDENTITY_ENDPOINT_CODE = '''
# --- Identity endpoint injected by ServerPoolManager ---
@app.get("/_identity")
def _identity_endpoint():
    return {
        "scenario_id": os.environ.get("SCENARIO_ID", ""),
        "toolset_hash": os.environ.get("TOOLSET_HASH", ""),
        "run_id": os.environ.get("RUN_ID", ""),
        "pid": os.getpid(),
    }
'''

# Ephemeral port startup code — replaces uvicorn.run() with programmatic API
_EPHEMERAL_STARTUP_CODE = '''
    import os as _os, asyncio as _asyncio, uvicorn as _uvicorn

    _host = _os.environ.get('HOST', '127.0.0.1')

    async def _serve():
        _config = _uvicorn.Config(app, host=_host, port=0)
        _server = _uvicorn.Server(_config)
        _task = _asyncio.create_task(_server.serve())
        # Wait for uvicorn to actually bind the port
        while not _server.started:
            if _task.done():
                await _task  # re-raise startup exception
            await _asyncio.sleep(0.05)
        # Read OS-assigned port
        _actual_port = _server.servers[0].sockets[0].getsockname()[1]
        # Write port file only after bind succeeds (race-free)
        _pf = _os.environ.get('PORT_FILE', '')
        if _pf:
            with open(_pf, 'w') as _f:
                _f.write(str(_actual_port))
        print(f'Server ready on port={_actual_port}')
        await _task

    _asyncio.run(_serve())
'''


# ---------------------------------------------------------------------------
# Route reordering — fix parameterized routes shadowing literal routes
# ---------------------------------------------------------------------------


def _reorder_fastapi_routes(code: str) -> str:
    """Reorder FastAPI route definitions so literal routes precede parameterized ones.

    FastAPI matches routes in registration order.  If ``@app.get("/items/{id}")``
    is registered before ``@app.get("/items/bulk")``, a request to ``/items/bulk``
    will be captured by the ``{id}`` parameter route and fail with a 422.

    This function uses the ``ast`` module to identify top-level decorated function
    blocks that are FastAPI route handlers, then reorders them so that parameterized
    routes don't shadow literal routes with the same HTTP method.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code  # don't touch unparseable code

    source_lines = code.split("\n")

    # 1. Identify route blocks: (start_line, end_line, http_method, path)
    route_infos: list[tuple[int, int, str, str]] = []  # (block_start_0idx, block_end_0idx, method, path)

    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.decorator_list:
            continue

        route_dec = None
        for dec in node.decorator_list:
            if (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and isinstance(dec.func.value, ast.Name)
                and dec.func.value.id == "app"
                and dec.func.attr in ("get", "post", "put", "patch", "delete", "head", "options")
                and dec.args
                and isinstance(dec.args[0], ast.Constant)
                and isinstance(dec.args[0].value, str)
            ):
                route_dec = dec
                break

        if route_dec is None:
            continue

        method = route_dec.func.attr
        path = route_dec.args[0].value
        block_start = node.decorator_list[0].lineno - 1
        block_end = node.end_lineno - 1

        route_infos.append((block_start, block_end, method, path))

    if not route_infos:
        return code

    # 2. Detect shadowing conflicts using pairwise comparison.
    #    Route A shadows route B if:
    #    - Same HTTP method
    #    - Same number of path segments
    #    - For every segment position: A's segment is a {param} OR equals B's segment
    #    - A has at least one {param} where B has a literal (otherwise they're identical)
    #    If A is registered before B and A shadows B, B's literal path can never be reached.

    def _segments(p: str) -> list[str]:
        return [s for s in p.strip("/").split("/") if s]

    def _shadows(a_path: str, b_path: str) -> bool:
        """Return True if route A would shadow route B (A is less specific, captures B's requests)."""
        a_segs = _segments(a_path)
        b_segs = _segments(b_path)
        if len(a_segs) != len(b_segs):
            return False
        has_param_diff = False
        for a_s, b_s in zip(a_segs, b_segs):
            a_is_param = "{" in a_s
            b_is_param = "{" in b_s
            if a_is_param and not b_is_param:
                has_param_diff = True  # A has param where B has literal
            elif not a_is_param and a_s != b_s:
                return False  # A has a different literal — no shadow
            # If both are params, or both are same literal, continue
        return has_param_diff

    # Build a set of (i, j) pairs where route i shadows route j and i < j (i registered first).
    # These are the conflicts: j should come before i.
    conflicts = set()
    for i in range(len(route_infos)):
        for j in range(i + 1, len(route_infos)):
            if route_infos[i][2] != route_infos[j][2]:  # different HTTP method
                continue
            if _shadows(route_infos[i][3], route_infos[j][3]):
                conflicts.add((i, j))

    if not conflicts:
        return code

    # 3. Reorder: for each conflict (i, j), route j must be placed before route i.
    #    Use a simple approach: collect all routes involved in conflicts and
    #    sort them so more-specific routes (fewer params) come first within
    #    each conflict group.

    # Build conflict groups using union-find for connected components.
    parent = list(range(len(route_infos)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        px, py = find(x), find(y)
        if px != py:
            parent[px] = py

    for i, j in conflicts:
        union(i, j)

    # Group routes by their conflict component.
    from collections import defaultdict
    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(len(route_infos)):
        root = find(idx)
        if any(idx == ci or idx == cj for ci, cj in conflicts):
            components[root].append(idx)

    # Within each component, sort by specificity: fewer param segments first.
    # For equal specificity, keep original order (stable sort).
    def _param_count(path: str) -> int:
        return sum(1 for s in _segments(path) if "{" in s)

    new_order = list(range(len(route_infos)))
    for root, indices in components.items():
        # Sort the route contents by specificity, map back to original positions.
        sorted_by_specificity = sorted(indices, key=lambda idx: _param_count(route_infos[idx][3]))
        for pos, content_idx in zip(indices, sorted_by_specificity):
            new_order[pos] = content_idx

    # 4. Reconstruct code.
    route_blocks_text = []
    for start, end, _, _ in route_infos:
        route_blocks_text.append(source_lines[start : end + 1])

    new_lines: list[str] = []
    route_positions = {ri[0]: idx for idx, ri in enumerate(route_infos)}
    i = 0
    while i < len(source_lines):
        if i in route_positions:
            orig_idx = route_positions[i]
            content_idx = new_order[orig_idx]
            new_lines.extend(route_blocks_text[content_idx])
            i = route_infos[orig_idx][1] + 1
        else:
            new_lines.append(source_lines[i])
            i += 1

    return "\n".join(new_lines)


def _lift_pydantic_models_before_routes(code: str) -> str:
    """Move top-level Pydantic model classes before the first FastAPI route.

    Some generated scenario files define ``response_model=FooModel`` routes before
    ``FooModel`` is declared, which raises ``NameError`` during import and makes
    the slot fail to start.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code

    source_lines = code.split("\n")

    def _route_start_lineno(node: ast.AST) -> int | None:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return None
        if not node.decorator_list:
            return None
        for dec in node.decorator_list:
            if (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and isinstance(dec.func.value, ast.Name)
                and dec.func.value.id == "app"
                and dec.func.attr in ("get", "post", "put", "patch", "delete", "head", "options")
                and dec.args
                and isinstance(dec.args[0], ast.Constant)
                and isinstance(dec.args[0].value, str)
            ):
                return node.decorator_list[0].lineno - 1
        return None

    def _is_pydantic_model_class(node: ast.AST) -> bool:
        if not isinstance(node, ast.ClassDef):
            return False
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id == "BaseModel":
                return True
            if isinstance(base, ast.Attribute) and base.attr == "BaseModel":
                return True
        return False

    first_route_start = None
    for node in ast.iter_child_nodes(tree):
        route_start = _route_start_lineno(node)
        if route_start is not None:
            first_route_start = route_start if first_route_start is None else min(first_route_start, route_start)

    if first_route_start is None:
        return code

    model_blocks: list[tuple[int, int]] = []
    for node in ast.iter_child_nodes(tree):
        if _is_pydantic_model_class(node) and node.lineno - 1 > first_route_start:
            model_blocks.append((node.lineno - 1, node.end_lineno - 1))

    if not model_blocks:
        return code

    model_blocks.sort(key=lambda x: x[0])
    moved_blocks: list[list[str]] = [source_lines[start : end + 1] for start, end in model_blocks]

    kept_lines = source_lines[:]
    removed_before_insert = 0
    for start, end in sorted(model_blocks, key=lambda x: x[0], reverse=True):
        if start < first_route_start:
            removed_before_insert += (end - start + 1)
        del kept_lines[start : end + 1]

    insert_idx = first_route_start - removed_before_insert
    flattened: list[str] = []
    for block in moved_blocks:
        flattened.extend(block)
        flattened.append("")
    if flattened and flattened[-1] == "":
        flattened.pop()

    kept_lines[insert_idx:insert_idx] = flattened
    return "\n".join(kept_lines)


def _inject_future_annotations_import(code: str) -> str:
    """Ensure generated module has postponed evaluation of annotations.

    This avoids import-time NameError when model annotations refer to classes
    that are defined later in the same generated file.
    """
    future_import = "from __future__ import annotations"
    if re.search(r"^\s*from\s+__future__\s+import\s+annotations\s*$", code, flags=re.MULTILINE):
        return code

    lines = code.split("\n")
    insert_idx = 0

    # Keep shebang as first line if present.
    if lines and lines[0].startswith("#!"):
        insert_idx = 1

    # Keep module docstring before future import.
    try:
        tree = ast.parse(code)
    except SyntaxError:
        tree = None
    if tree and tree.body:
        first_stmt = tree.body[0]
        if (
            isinstance(first_stmt, ast.Expr)
            and isinstance(getattr(first_stmt, "value", None), ast.Constant)
            and isinstance(first_stmt.value.value, str)
        ):
            insert_idx = max(insert_idx, first_stmt.end_lineno or insert_idx)

    lines.insert(insert_idx, future_import)
    return "\n".join(lines)


def _validate_generated_server_code(code: str, slot_index: int) -> None:
    """Validate generated code before launching slot process."""
    try:
        ast.parse(code)
    except SyntaxError as e:
        raise RuntimeError(
            "generated-server-code-invalid "
            f"(slot={slot_index}, line={e.lineno}, offset={e.offset}): {e.msg}"
        ) from e


def _generate_server_code(
    full_code: str,
    host: str,
    instance_db_path: str,
) -> str:
    """Transform the raw FastAPI code into a runnable server with MCP + reset + identity endpoints.

    Uses OS ephemeral port (port=0) — the actual port is written to PORT_FILE
    after successful bind.
    """
    # Fix route ordering conflicts: literal routes must precede parameterized ones
    full_code = _reorder_fastapi_routes(full_code)
    # Ensure Pydantic models are available before route decorators use response_model=
    full_code = _lift_pydantic_models_before_routes(full_code)

    new_lines = [
        'import warnings',
        'warnings.filterwarnings("ignore", category=DeprecationWarning)',
    ]

    for line in full_code.split("\n"):
        if 'create_engine(' in line:
            left = line.split('create_engine(')[0]
            sql_path = f"os.environ.get('DATABASE_URL', 'sqlite:///{instance_db_path}')"
            right = f"create_engine({sql_path}, connect_args={{'check_same_thread': False}})"
            line = f"{left}{right}"

        if 'uvicorn.run(app' in line:
            # Inject global exception handler before MCP mount
            exception_handler_code = textwrap.dedent("""
                from fastapi.responses import JSONResponse
                from starlette.requests import Request

                @app.exception_handler(Exception)
                async def _global_exception_handler(request: Request, exc: Exception):
                    return JSONResponse(
                        status_code=422,
                        content={"detail": f"Server processing error: {type(exc).__name__}: {exc}"}
                    )
            """).strip()
            new_lines.append(textwrap.indent(exception_handler_code, '    '))

            # Inject MCP mount + reset + identity endpoints before startup
            mcp_code = textwrap.dedent("""
                from fastapi_mcp import FastApiMCP
                mcp = FastApiMCP(app)
                mcp.mount_http()
            """).strip()
            new_lines.append(textwrap.indent(mcp_code, '    '))

            # Inject the /_reset endpoint
            new_lines.append(textwrap.indent(textwrap.dedent(_RESET_ENDPOINT_CODE).strip(), '    '))

            # Inject the /_identity endpoint
            new_lines.append(textwrap.indent(textwrap.dedent(_IDENTITY_ENDPOINT_CODE).strip(), '    '))

            # Replace uvicorn.run with ephemeral port startup
            new_lines.append(_EPHEMERAL_STARTUP_CODE.rstrip())
            continue  # skip original uvicorn.run line

        new_lines.append(line)

    generated = "\n".join(new_lines)
    return _inject_future_annotations_import(generated)


# ---------------------------------------------------------------------------
# MCP session helpers
# ---------------------------------------------------------------------------

_MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


async def _mcp_initialize(base_url: str, timeout: float = 15.0) -> str:
    """Send MCP initialize and return session ID."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "awm-pool", "version": "1.0"},
        },
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url}/mcp",
            json=payload,
            headers=_MCP_HEADERS,
            timeout=timeout,
        )
        resp.raise_for_status()
        session_id = resp.headers.get("mcp-session-id", "")
        return session_id


async def _mcp_tools_list(base_url: str, session_id: str, timeout: float = 15.0) -> list[dict]:
    """Fetch MCP tools/list and return list of tool dicts."""
    payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }
    headers = {**_MCP_HEADERS, "Mcp-Session-Id": session_id}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url}/mcp",
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("result", {}).get("tools", [])


async def _mcp_call_tool(
    base_url: str,
    session_id: str,
    tool_name: str,
    arguments: dict,
    call_id: int = 3,
    timeout: float = 30.0,
) -> dict:
    """Call an MCP tool and return the result."""
    payload = {
        "jsonrpc": "2.0",
        "id": call_id,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    headers = {**_MCP_HEADERS, "Mcp-Session-Id": session_id}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url}/mcp",
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("result", data)


# ---------------------------------------------------------------------------
# Tool rendering — aligned with paper's format_tools_for_response()
# ---------------------------------------------------------------------------


def _compact_render_tools(tools: list[dict]) -> str:
    """Render MCP tools list — aligned with paper's format_tools_for_response()."""

    def format_input_schema(schema: dict, indent_level: int = 6, parent_required: list | None = None) -> str:
        if not schema:
            return ""
        result = ""
        indent_str = " " * indent_level
        properties = schema.get('properties', {})
        required_fields = parent_required if parent_required is not None else schema.get('required', [])
        for prop_name, prop_info in properties.items():
            is_required = prop_name in required_fields
            required_str = " (required)" if is_required else " (optional)"
            prop_type = prop_info.get('type', 'unknown')
            description = prop_info.get('description', '')
            default = prop_info.get('default')
            enum_values = prop_info.get('enum')
            nested_properties = prop_info.get('properties', {})
            nested_required = prop_info.get('required', [])
            result += f"{indent_str}- {prop_name}: {prop_type}{required_str}\n"
            if description:
                result += f"{indent_str}  Description: {description}\n"
            if default is not None:
                result += f"{indent_str}  Default: {default}\n"
            if enum_values:
                result += f"{indent_str}  Allowed values: {enum_values}\n"
            if prop_type == "object" and nested_properties:
                result += f"{indent_str}  Properties:\n"
                nested_schema = {"properties": nested_properties, "required": nested_required}
                result += format_input_schema(nested_schema, indent_level + 4, nested_required)
        return result

    # Filter out list_tools meta-tool (per paper)
    actual_tools = [t for t in tools if t.get('name') != 'list_tools']

    docs_text = f"Available MCP Tools ({len(actual_tools)} tools):\n"
    docs_text += "=" * 80 + "\n\n"

    for i, tool in enumerate(actual_tools, 1):
        name = tool.get("name", "")
        description = tool.get("description", "")
        input_schema = tool.get("inputSchema", tool.get("input_schema", {}))

        # Add mcp_tool_ prefix (per paper)
        mcp_name = f"mcp_tool_{name}" if not name.startswith("mcp_tool_") else name

        desc_lines = description.split('\n')
        first_line = desc_lines[0].strip() if desc_lines else "No description"
        more_desc = '\n'.join(line.strip() for line in desc_lines[1:]).strip() if len(desc_lines) > 1 else ""

        docs_text += f"{i}. {mcp_name}\n"
        docs_text += f"   Description: {first_line}\n"
        if more_desc:
            for line in more_desc.split('\n'):
                if line.strip():
                    docs_text += f"   {line}\n"

        if input_schema and input_schema.get('properties'):
            docs_text += f"   Parameters:\n"
            docs_text += format_input_schema(input_schema)
        else:
            docs_text += f"   Parameters: None\n"

        docs_text += "\n"

    return docs_text.strip()


# ---------------------------------------------------------------------------
# AWMServerPoolManager
# ---------------------------------------------------------------------------

class AWMServerPoolManager:
    """Pool of persistent AWM server processes with per-slot DB isolation.

    v2 changes:
    - OS ephemeral ports (no more port_range_start)
    - SlotState state machine
    - /_identity endpoint verification
    - Preflight checks
    - PID file tracking for stale cleanup
    - Metrics counters
    """

    def __init__(self, config: dict[str, Any]):
        self._pool_size: int = int(config.get("pool_size", 24))
        self._runtime_dir: str = config.get("runtime_dir", "/tmp/awm_runtime")
        self._db_base_dir: str = config.get("db_base_dir", "")
        self._envs_load_path: str = config.get("envs_load_path", "")
        self._startup_timeout: float = float(config.get("server_startup_timeout", 30))
        self._slot_acquire_timeout: float = float(config.get("slot_acquire_timeout", 120))
        self._host: str = config.get("host", "127.0.0.1")
        self._run_id: str = config.get("run_id", "")
        self._debug_logger = AWMDebugRunLogger(self._run_id)
        self._acquire_seq: int = 0

        self._scenario_registry: dict[str, ScenarioInfo] = {}
        self._all_slots: list[ServerSlot] = []
        self._scenario_free: dict[str, asyncio.Queue[ServerSlot]] = {}
        self._unassigned: asyncio.Queue[ServerSlot] = asyncio.Queue()
        self._global_lock = asyncio.Lock()
        self._initialized = False
        self._envs_data: dict[str, dict] | None = None
        self._active_instances: dict[str, dict[str, Any]] = {}

        # Python binary: use same Python that is running this process
        self._python_bin = sys.executable

        # Runtime metrics
        self._metrics: dict[str, int] = {
            "identity_mismatch_count": 0,
            "server_restart_count": 0,
            "slot_acquire_timeout_count": 0,
            "port_file_timeout_count": 0,
            "stale_process_cleanup_count": 0,
        }

        logger.warning("AWM debug logs directory: %s", self._debug_logger.run_dir)

    def register_instance(self, instance_id: str, **fields: Any) -> None:
        self._active_instances[instance_id] = {"registered_at": time.time(), **fields}
        self._debug_logger.event("interaction", "INSTANCE_REGISTERED", instance_id=instance_id, **fields)

    def update_instance(self, instance_id: str, **fields: Any) -> None:
        state = self._active_instances.setdefault(instance_id, {"registered_at": time.time()})
        state.update(fields)
        state["updated_at"] = time.time()

    def unregister_instance(self, instance_id: str) -> None:
        state = self._active_instances.pop(instance_id, None)
        self._debug_logger.event(
            "interaction",
            "INSTANCE_UNREGISTERED",
            instance_id=instance_id,
            existed=state is not None,
        )

    def has_active_instance(self, instance_id: str | None) -> bool:
        return bool(instance_id) and instance_id in self._active_instances

    def _slot_process_alive(self, slot: ServerSlot) -> bool:
        return slot.process is not None and slot.process.poll() is None

    def _slot_event(self, event: str, slot: ServerSlot, level: int = logging.INFO, **fields: Any) -> None:
        payload = {
            "slot_index": slot.slot_index,
            "scenario": slot.scenario,
            "state": slot.state.value,
            "in_use": slot.in_use,
            "owner_instance_id": slot.owner_instance_id,
            "process_pid": slot.process.pid if slot.process else None,
            "port": slot.port,
        }
        payload.update(fields)
        self._debug_logger.event("pool", event, level=level, **payload)

    def _pool_summary(self) -> dict[str, Any]:
        alive_processes = sum(1 for slot in self._all_slots if self._slot_process_alive(slot))
        dead_processes = sum(1 for slot in self._all_slots if slot.process is not None and not self._slot_process_alive(slot))
        in_use = sum(1 for slot in self._all_slots if slot.in_use)
        ready_free = sum(1 for slot in self._all_slots if not slot.in_use and slot.state in (SlotState.READY, SlotState.FREE))
        orphan_candidates = sum(1 for slot in self._all_slots if self._is_orphaned_slot(slot)[0])
        scenario_free = sum(q.qsize() for q in self._scenario_free.values())
        return {
            "pool_size": self._pool_size,
            "active_instances": len(self._active_instances),
            "alive_processes": alive_processes,
            "dead_processes": dead_processes,
            "in_use": in_use,
            "ready_free": ready_free,
            "unassigned": self._unassigned.qsize(),
            "scenario_free": scenario_free,
            "orphan_candidates": orphan_candidates,
        }

    def log_pool_summary(self, event: str, level: int = logging.INFO, **fields: Any) -> None:
        self._debug_logger.event("pool", event, level=level, **self._pool_summary(), **fields)

    def _is_orphaned_slot(self, slot: ServerSlot) -> tuple[bool, str]:
        if not slot.in_use:
            return False, ""
        if slot.owner_instance_id and not self.has_active_instance(slot.owner_instance_id):
            return True, "owner_missing"
        if slot.process is not None and not self._slot_process_alive(slot):
            return True, "dead_process"
        return False, ""

    async def reclaim_orphaned_slots(self) -> None:
        for slot in self._all_slots:
            orphaned, reason = self._is_orphaned_slot(slot)
            if not orphaned:
                continue
            self._slot_event("POOL_ORPHAN_DETECTED", slot, level=logging.WARNING, reason=reason)
            async with slot._lock:
                orphaned, reason = self._is_orphaned_slot(slot)
                if not orphaned:
                    continue
                await self._quarantine_slot(slot)
                await self._unassigned.put(slot)
                self._slot_event("POOL_FORCE_RECLAIM", slot, level=logging.WARNING, reason=reason)

    async def initialize(self):
        """Pre-create slot metadata (no processes started yet)."""
        if self._initialized:
            return

        os.makedirs(self._runtime_dir, exist_ok=True)
        os.makedirs(os.path.join(self._runtime_dir, "slots"), exist_ok=True)
        os.makedirs(os.path.join(self._runtime_dir, "snapshots"), exist_ok=True)
        os.makedirs(os.path.join(self._runtime_dir, "server_code"), exist_ok=True)
        os.makedirs(os.path.join(self._runtime_dir, "pids"), exist_ok=True)

        # Clean up stale processes from previous runs
        await self._cleanup_stale_processes()

        # Load envs data
        self._envs_data = self._load_envs()

        # Create empty slots (ephemeral port = 0)
        for i in range(self._pool_size):
            slot = ServerSlot(
                port=0,  # ephemeral, assigned on startup
                process=None,
                scenario="",
                instance_db_path=os.path.join(self._runtime_dir, "slots", f"slot_{i}.db"),
                template_db_path="",
                base_url="",  # set after server starts
                in_use=False,
                slot_index=i,
                state=SlotState.FREE,
            )
            self._all_slots.append(slot)
            await self._unassigned.put(slot)

        self._initialized = True
        logger.info(
            "AWMServerPoolManager initialized: pool_size=%d run_id=%s runtime_dir=%s",
            self._pool_size, self._run_id, self._runtime_dir,
        )
        self.log_pool_summary("POOL_INITIALIZED", runtime_dir=self._runtime_dir)

    def _load_envs(self) -> dict[str, dict]:
        """Load gen_envs.jsonl into a scenario->env dict."""
        if not self._envs_load_path or not os.path.exists(self._envs_load_path):
            raise FileNotFoundError(f"envs_load_path not found: {self._envs_load_path}")
        envs = {}
        with open(self._envs_load_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                scenario = self._normalize(item.get("scenario", ""))
                envs[scenario] = item
        logger.info(f"Loaded {len(envs)} environments from {self._envs_load_path}")
        return envs

    @staticmethod
    def _normalize(s: str) -> str:
        import re
        s = s.lower()
        s = re.sub(r'[^a-z0-9_]', '_', s)
        s = re.sub(r'_+', '_', s).strip('_').strip()
        return s

    def _get_scenario_info(self, scenario: str) -> ScenarioInfo:
        """Get or create ScenarioInfo for a scenario."""
        scenario = self._normalize(scenario)
        if scenario in self._scenario_registry:
            return self._scenario_registry[scenario]

        env = self._envs_data.get(scenario)
        if env is None:
            raise ValueError(f"Scenario '{scenario}' not found in envs data. Available: {list(self._envs_data.keys())[:10]}...")

        template_db = os.path.join(self._db_base_dir, f"{scenario}.db")
        if not os.path.exists(template_db):
            raise FileNotFoundError(f"Template DB not found: {template_db}")

        # Compute toolset hash from full_code for identity verification
        full_code = env.get("full_code", "")
        toolset_hash = hashlib.md5(full_code.encode()).hexdigest()[:12]

        info = ScenarioInfo(
            scenario=scenario,
            full_code=full_code,
            template_db_path=template_db,
            toolset_hash=toolset_hash,
        )
        self._scenario_registry[scenario] = info
        return info

    # -----------------------------------------------------------------------
    # Server process lifecycle
    # -----------------------------------------------------------------------

    async def _start_server_process(self, slot: ServerSlot, scenario_info: ScenarioInfo) -> None:
        """Start a persistent server process for a slot using OS ephemeral port."""
        # Copy template DB to instance DB
        shutil.copy2(scenario_info.template_db_path, slot.instance_db_path)

        # Generate server code (no port parameter — uses ephemeral)
        code = _generate_server_code(
            full_code=scenario_info.full_code,
            host=self._host,
            instance_db_path=slot.instance_db_path,
        )
        _validate_generated_server_code(code, slot_index=slot.slot_index)
        code_path = os.path.join(self._runtime_dir, "server_code", f"slot_{slot.slot_index}.py")
        with open(code_path, "w") as f:
            f.write(code)

        # Port file — server writes actual port here after bind
        port_file = os.path.join(self._runtime_dir, "slots", f"slot_{slot.slot_index}.port")
        if os.path.exists(port_file):
            os.remove(port_file)

        # Set environment
        env = os.environ.copy()
        env["HOST"] = self._host
        env["DATABASE_URL"] = f"sqlite:///{slot.instance_db_path}"
        env["TEMPLATE_DB_PATH"] = scenario_info.template_db_path
        env["INSTANCE_DB_PATH"] = slot.instance_db_path
        env["PORT_FILE"] = port_file
        env["SCENARIO_ID"] = scenario_info.scenario
        env["TOOLSET_HASH"] = scenario_info.toolset_hash
        env["RUN_ID"] = self._run_id

        # Close previous stderr handle if any
        if slot.stderr_file is not None:
            try:
                slot.stderr_file.close()
            except Exception:
                pass

        # Start process with timestamp in stderr filename
        ts = int(time.time())
        stderr_path = os.path.join(
            self._runtime_dir, "slots",
            f"slot_{slot.slot_index}_{ts}.stderr.log",
        )
        stderr_file = open(stderr_path, "w")
        slot.stderr_file = stderr_file
        slot.process = subprocess.Popen(
            [self._python_bin, code_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
            preexec_fn=os.setpgrp,
        )
        slot.scenario = scenario_info.scenario
        slot.template_db_path = scenario_info.template_db_path
        slot.state = SlotState.STARTING
        slot.last_activity_at = time.time()

        # Write PID file for stale cleanup
        self._write_pid_file(slot)

        # Wait for port file (server writes it after successful bind)
        actual_port = await self._wait_for_port_file(port_file, slot)
        slot.port = actual_port
        slot.base_url = f"http://{self._host}:{actual_port}"

        # Wait for server to respond to health checks
        await self._wait_for_server(slot)
        slot.state = SlotState.READY
        slot.last_activity_at = time.time()

    async def _wait_for_port_file(self, port_file: str, slot: ServerSlot, timeout: float | None = None) -> int:
        """Wait for server subprocess to write port file.

        Port file is written only after server actually binds (race-free guarantee).
        """
        start = time.time()
        if timeout is None:
            timeout = self._startup_timeout
        while time.time() - start < timeout:
            if slot.process.poll() is not None:
                stderr_tail = self._read_stderr_tail(slot)
                failure_label = self._classify_startup_failure(stderr_tail)
                raise RuntimeError(
                    f"[{failure_label}] Server for slot {slot.slot_index} exited with code "
                    f"{slot.process.returncode} before writing port file. "
                    f"stderr:\n{stderr_tail}"
                )
            if os.path.exists(port_file):
                with open(port_file) as f:
                    port_str = f.read().strip()
                if port_str.isdigit():
                    return int(port_str)
            await asyncio.sleep(0.1)
        self._metrics["port_file_timeout_count"] += 1
        raise TimeoutError(f"Port file {port_file} not created within {timeout}s")

    @staticmethod
    def _classify_startup_failure(stderr_tail: str) -> str:
        """Classify startup failures for easier log filtering."""
        if "NameError: name" in stderr_tail and "is not defined" in stderr_tail:
            return "forward-reference/import-time-failure"
        return "slot-startup-failure"

    async def _wait_for_server(self, slot: ServerSlot, timeout: float | None = None) -> None:
        """Wait until the server responds to health checks."""
        timeout = timeout or self._startup_timeout
        # Short delay to let uvicorn fully initialize
        await asyncio.sleep(0.3)
        start = time.time()
        while time.time() - start < timeout:
            if slot.process and slot.process.poll() is not None:
                stderr_tail = self._read_stderr_tail(slot)
                raise RuntimeError(
                    f"Server process for slot {slot.slot_index} (port {slot.port}) exited "
                    f"with code {slot.process.returncode}. stderr:\n{stderr_tail}"
                )
            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.get(f"{slot.base_url}/docs", timeout=3.0)
                    if resp.status_code == 200:
                        return
            except Exception:
                pass
            await asyncio.sleep(0.5)
        raise TimeoutError(f"Server on slot {slot.slot_index} (port {slot.port}) did not start within {timeout}s")

    def _read_stderr_tail(self, slot: ServerSlot, max_chars: int = 2000) -> str:
        """Read tail of stderr log for a slot."""
        # Find most recent stderr file
        slots_dir = os.path.join(self._runtime_dir, "slots")
        prefix = f"slot_{slot.slot_index}_"
        stderr_files = sorted(
            [f for f in os.listdir(slots_dir) if f.startswith(prefix) and f.endswith(".stderr.log")],
            reverse=True,
        )
        if not stderr_files:
            return "(no stderr log found)"
        stderr_path = os.path.join(slots_dir, stderr_files[0])
        try:
            with open(stderr_path) as f:
                return f.read()[-max_chars:]
        except Exception:
            return f"(could not read {stderr_path})"

    async def _init_mcp_session(self, slot: ServerSlot) -> None:
        """Initialize MCP session with retry for lazy session manager startup."""
        delays = [0.2, 0.5, 1.0, 2.0, 2.0]
        last_exc = None
        for attempt, delay in enumerate(delays):
            try:
                slot.mcp_session_id = await _mcp_initialize(slot.base_url)
                return
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 500:
                    stderr_tail = self._read_stderr_tail(slot)
                    if "Task group is not initialized" in stderr_tail:
                        last_exc = e
                        logger.warning(
                            "MCP init attempt %d/%d slot %d port %d: task group not ready, retry in %.1fs",
                            attempt + 1, len(delays), slot.slot_index, slot.port, delay,
                        )
                    else:
                        raise RuntimeError(
                            f"MCP init got 500 for slot {slot.slot_index} port {slot.port}, "
                            f"not the known race condition. stderr tail:\n{stderr_tail}"
                        ) from e
                else:
                    raise
            except (httpx.ConnectError, httpx.ReadTimeout) as e:
                last_exc = e
                logger.warning(
                    "MCP init attempt %d/%d slot %d port %d: %s, retry in %.1fs",
                    attempt + 1, len(delays), slot.slot_index, slot.port, type(e).__name__, delay,
                )
            await asyncio.sleep(delay)
        raise RuntimeError(
            f"MCP init failed after {len(delays)} retries for slot {slot.slot_index} port {slot.port}: {last_exc}"
        )

    async def _reset_slot_db(self, slot: ServerSlot) -> dict:
        """Reset slot DB via server's /_reset endpoint. Returns reset info."""
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{slot.base_url}/_reset", timeout=10)
            resp.raise_for_status()
            result = resp.json()
            slot.reset_count += 1
            logger.info(
                "POOL_RESET slot=%d port=%d scenario=%s reset_count=%d "
                "server_reset_count=%s disposed=%s template_hash=%s",
                slot.slot_index, slot.port, slot.scenario,
                slot.reset_count, result.get("reset_count"),
                result.get("disposed"), result.get("template_hash"),
            )
            return result

    async def _kill_slot_process(self, slot: ServerSlot) -> None:
        """Kill the server process for a slot using process group."""
        if slot.process and slot.process.poll() is None:
            try:
                os.killpg(os.getpgid(slot.process.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                slot.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(slot.process.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    slot.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        slot.process = None
        slot.mcp_session_id = None
        slot.owner_instance_id = None
        slot.acquired_at = 0.0
        slot.last_activity_at = time.time()
        # Close stderr file handle
        if slot.stderr_file is not None:
            try:
                slot.stderr_file.close()
            except Exception:
                pass
            slot.stderr_file = None
        # Remove PID file
        self._remove_pid_file(slot)

    async def _quarantine_slot(self, slot: ServerSlot) -> None:
        """Mark slot as BROKEN, kill its process, clear metadata."""
        slot.state = SlotState.BROKEN
        await self._kill_slot_process(slot)
        slot.scenario = ""
        slot.port = 0
        slot.base_url = ""
        slot.in_use = False
        slot.state = SlotState.FREE

    # -----------------------------------------------------------------------
    # Identity verification (Fix 3)
    # -----------------------------------------------------------------------

    async def _get_identity(self, slot: ServerSlot) -> dict:
        """GET /_identity from the server."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{slot.base_url}/_identity", timeout=5.0)
            resp.raise_for_status()
            return resp.json()

    async def _verify_identity(self, slot: ServerSlot, scenario_info: ScenarioInfo) -> bool:
        """Verify that the server is serving the correct scenario.

        Returns True if identity matches. On mismatch: quarantine, rebuild, re-verify.
        Raises on persistent mismatch.
        """
        try:
            identity = await self._get_identity(slot)
        except Exception as e:
            logger.warning(
                "Identity check failed for slot %d: %s (stderr: %s)",
                slot.slot_index, e,
                self._read_stderr_tail(slot, 500),
            )
            return False

        if (
            identity.get("scenario_id") == scenario_info.scenario
            and identity.get("toolset_hash") == scenario_info.toolset_hash
            and identity.get("run_id") == self._run_id
        ):
            return True

        self._metrics["identity_mismatch_count"] += 1
        logger.error(
            "IDENTITY_MISMATCH slot=%d port=%d expected=(scenario=%s hash=%s run=%s) "
            "got=(scenario=%s hash=%s run=%s pid=%s) stderr=%s",
            slot.slot_index, slot.port,
            scenario_info.scenario, scenario_info.toolset_hash, self._run_id,
            identity.get("scenario_id"), identity.get("toolset_hash"),
            identity.get("run_id"), identity.get("pid"),
            self._read_stderr_tail(slot, 500),
        )
        return False

    # -----------------------------------------------------------------------
    # Tools caching
    # -----------------------------------------------------------------------

    async def _ensure_tools_cached(self, scenario_info: ScenarioInfo, slot: ServerSlot) -> None:
        """Cache compressed tools text for this scenario if not already done."""
        if scenario_info.cached_tools_text:
            return
        session_id = slot.mcp_session_id
        if not session_id:
            session_id = await _mcp_initialize(slot.base_url)
            slot.mcp_session_id = session_id
        tools = await _mcp_tools_list(slot.base_url, session_id)
        scenario_info.cached_tools_text = _compact_render_tools(tools)
        # Cache tool names for preflight verification
        scenario_info.tool_names = sorted(
            t.get("name", "") for t in tools if t.get("name") != "list_tools"
        )
        logger.info(
            "Cached %d tools for scenario '%s' (%d chars)",
            len(tools), scenario_info.scenario, len(scenario_info.cached_tools_text),
        )

    # -----------------------------------------------------------------------
    # Acquire / Release with retry (Fix 5 + Fix 12a)
    # -----------------------------------------------------------------------

    async def acquire(self, scenario: str, instance_id: str) -> ServerSlot:
        """Acquire a server slot for the given scenario.

        Includes slot-level retry on failure (Fix 12a).
        """
        await self.initialize()
        scenario = self._normalize(scenario)
        scenario_info = self._get_scenario_info(scenario)
        self._active_instances.setdefault(
            instance_id,
            {
                "registered_at": time.time(),
                "source": "pool_acquire",
                "scenario": scenario,
            },
        )

        max_retries = 2
        last_error = None
        await self.reclaim_orphaned_slots()

        for attempt in range(max_retries + 1):
            # Get a slot (from scenario queue, unassigned, or LRU eviction)
            slot = await self._get_available_slot(scenario, scenario_info)
            if slot is None:
                self._metrics["slot_acquire_timeout_count"] += 1
                self.log_pool_summary(
                    "POOL_ACQUIRE_DENIED",
                    level=logging.ERROR,
                    scenario=scenario,
                    instance_id=instance_id,
                )
                raise RuntimeError(
                    f"No available slots in pool (size={self._pool_size}). All slots are in use."
                )

            try:
                self._slot_event(
                    "POOL_ACQUIRE_BEGIN",
                    slot,
                    scenario=scenario,
                    instance_id=instance_id,
                    attempt=attempt + 1,
                )
                # Start or reuse server process
                async with slot._lock:
                    await self._start_or_reuse(slot, scenario, scenario_info)
                    await self._init_mcp_session(slot)
                    await self._ensure_tools_cached(scenario_info, slot)

                    # Identity verification (Fix 3)
                    if not await self._verify_identity(slot, scenario_info):
                        raise RuntimeError(
                            f"Identity mismatch for slot {slot.slot_index} after start/reuse"
                        )

                    slot.state = SlotState.IN_USE
                    slot.in_use = True
                    slot.last_used = time.time()
                    slot.last_activity_at = slot.last_used
                    slot.owner_instance_id = instance_id
                    self._acquire_seq += 1
                    slot.acquire_seq = self._acquire_seq
                    slot.acquired_at = slot.last_used

                logger.info(
                    "POOL_ACQUIRE slot=%d port=%d scenario=%s instance_id=%s "
                    "session=%s reset_count=%d attempt=%d",
                    slot.slot_index, slot.port, scenario, instance_id,
                    slot.mcp_session_id, slot.reset_count, attempt + 1,
                )
                self._slot_event(
                    "POOL_ACQUIRE_SUCCESS",
                    slot,
                    scenario=scenario,
                    instance_id=instance_id,
                    attempt=attempt + 1,
                    session_id=slot.mcp_session_id,
                    reset_count=slot.reset_count,
                    acquire_seq=slot.acquire_seq,
                )
                return slot

            except Exception as e:
                last_error = e
                logger.error(
                    "acquire attempt %d/%d failed for slot %d: %s",
                    attempt + 1, max_retries + 1, slot.slot_index, e,
                )
                self._metrics["server_restart_count"] += 1
                await self._quarantine_slot(slot)
                # Put the now-clean slot back to unassigned for reuse
                await self._unassigned.put(slot)
                self._slot_event(
                    "POOL_ACQUIRE_FAIL",
                    slot,
                    level=logging.ERROR,
                    scenario=scenario,
                    instance_id=instance_id,
                    attempt=attempt + 1,
                    error=repr(e),
                )
                if attempt < max_retries:
                    continue

        raise RuntimeError(f"acquire failed after {max_retries + 1} attempts: {last_error}")

    async def _get_available_slot(
        self, scenario: str, scenario_info: ScenarioInfo
    ) -> ServerSlot | None:
        """Get an available slot from queues (under global lock)."""
        async with self._global_lock:
            slot = await self._try_acquire_from_scenario(scenario)
            if slot is None:
                slot = await self._try_acquire_unassigned()
            if slot is None:
                slot = await self._try_evict_lru(scenario_info)
        return slot

    async def _start_or_reuse(
        self, slot: ServerSlot, scenario: str, scenario_info: ScenarioInfo
    ) -> None:
        """Start a new server or reuse existing one for the slot."""
        if slot.scenario == scenario and slot.process and slot.process.poll() is None:
            # Same scenario with live process — just reset DB
            await self._reset_slot_db(slot)
        elif slot.process and slot.process.poll() is None:
            # Different scenario — kill and restart
            await self._kill_slot_process(slot)
            await self._start_server_process(slot, scenario_info)
        else:
            # No process running — start fresh
            await self._start_server_process(slot, scenario_info)

    async def _try_acquire_from_scenario(self, scenario: str) -> ServerSlot | None:
        """Try to get a free slot already running this scenario."""
        q = self._scenario_free.get(scenario)
        if q is None or q.empty():
            return None
        stale = []
        result = None
        while not q.empty():
            try:
                slot = q.get_nowait()
            except asyncio.QueueEmpty:
                break
            alive = slot.process is not None and slot.process.poll() is None
            if slot.scenario == scenario and not slot.in_use and alive:
                result = slot
                break
            else:
                logger.warning(
                    "POOL_STALE slot=%d port=%d expected_scenario=%s actual_scenario=%s in_use=%s alive=%s",
                    slot.slot_index, slot.port, scenario, slot.scenario,
                    slot.in_use, alive,
                )
                stale.append(slot)
        for s in stale:
            s_alive = s.process is not None and s.process.poll() is None
            if not s_alive:
                s.process = None
                s.scenario = ""
                s.state = SlotState.FREE
                await self._unassigned.put(s)
            else:
                correct_q = self._scenario_free.setdefault(s.scenario, asyncio.Queue())
                await correct_q.put(s)
        return result

    async def _try_acquire_unassigned(self) -> ServerSlot | None:
        """Try to get an unassigned slot."""
        if self._unassigned.empty():
            return None
        try:
            return self._unassigned.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def _try_evict_lru(self, scenario_info: ScenarioInfo) -> ServerSlot | None:
        """Find the least recently used free slot from another scenario, evict it."""
        candidates: list[ServerSlot] = []
        for sc, q in self._scenario_free.items():
            if sc == scenario_info.scenario:
                continue
            temp_slots = []
            while not q.empty():
                try:
                    s = q.get_nowait()
                    temp_slots.append(s)
                except asyncio.QueueEmpty:
                    break
            candidates.extend(temp_slots)

        if not candidates:
            return None

        candidates.sort(key=lambda s: s.last_used)
        evicted = candidates[0]
        rest = candidates[1:]

        for s in rest:
            q = self._scenario_free.setdefault(s.scenario, asyncio.Queue())
            await q.put(s)

        logger.info(
            "POOL_EVICT slot=%d port=%d old_scenario=%s new_scenario=%s",
            evicted.slot_index, evicted.port, evicted.scenario, scenario_info.scenario,
        )
        await self._kill_slot_process(evicted)
        evicted.scenario = ""
        evicted.state = SlotState.FREE
        return evicted

    async def release(self, slot: ServerSlot, final_artifact_path: str | None = None) -> None:
        """Release a slot back to the pool."""
        reset_ok = False
        artifact_ok = final_artifact_path is None
        release_started_at = time.time()
        owner_instance_id = slot.owner_instance_id
        self._slot_event(
            "POOL_RELEASE_BEGIN",
            slot,
            instance_id=owner_instance_id,
            artifact_path=final_artifact_path or "",
        )
        async with slot._lock:
            if final_artifact_path:
                try:
                    shutil.copy2(slot.instance_db_path, final_artifact_path)
                    artifact_ok = True
                except Exception as e:
                    artifact_ok = False
                    self._slot_event(
                        "POOL_RELEASE_ARTIFACT_COPY_FAILED",
                        slot,
                        level=logging.ERROR,
                        instance_id=owner_instance_id,
                        artifact_path=final_artifact_path,
                        error=repr(e),
                    )

            try:
                await self._reset_slot_db(slot)
                reset_ok = True
            except Exception as e:
                logger.warning(f"Failed to reset slot DB on port {slot.port}: {e}")
                self._slot_event(
                    "POOL_RELEASE_RESET_FAILED",
                    slot,
                    level=logging.WARNING,
                    instance_id=owner_instance_id,
                    error=repr(e),
                )

            slot.in_use = False
            slot.last_used = time.time()
            slot.last_activity_at = slot.last_used
            slot.state = SlotState.READY
            slot.owner_instance_id = None
            slot.acquired_at = 0.0

        logger.info(
            "POOL_RELEASE slot=%d port=%d scenario=%s "
            "artifact=%s reset_ok=%s reset_count=%d",
            slot.slot_index, slot.port, slot.scenario,
            final_artifact_path or "none", reset_ok, slot.reset_count,
        )

        q = self._scenario_free.setdefault(slot.scenario, asyncio.Queue())
        await q.put(slot)
        owner_state = self._active_instances.get(owner_instance_id)
        if owner_state and owner_state.get("source") == "pool_acquire":
            self.unregister_instance(owner_instance_id)
        self._slot_event(
            "POOL_RELEASE_RESULT",
            slot,
            instance_id=None,
            artifact_ok=artifact_ok,
            reset_ok=reset_ok,
            returned_to_queue=True,
            elapsed_ms=round((time.time() - release_started_at) * 1000, 3),
        )

    def get_tools_text(self, scenario: str) -> str:
        """Get cached compressed tools text for a scenario."""
        scenario = self._normalize(scenario)
        info = self._scenario_registry.get(scenario)
        if info:
            return info.cached_tools_text
        return ""

    # -----------------------------------------------------------------------
    # PID file tracking (Fix 8)
    # -----------------------------------------------------------------------

    def _write_pid_file(self, slot: ServerSlot) -> None:
        """Write PID file for stale process tracking."""
        if slot.process is None:
            return
        pid_path = os.path.join(self._runtime_dir, "pids", f"slot_{slot.slot_index}.pid")
        data = {
            "pid": slot.process.pid,
            "run_id": self._run_id,
            "scenario": slot.scenario,
            "slot_index": slot.slot_index,
            "start_time": time.time(),
        }
        with open(pid_path, "w") as f:
            json.dump(data, f)

    def _remove_pid_file(self, slot: ServerSlot) -> None:
        """Remove PID file for a slot."""
        pid_path = os.path.join(self._runtime_dir, "pids", f"slot_{slot.slot_index}.pid")
        if os.path.exists(pid_path):
            os.remove(pid_path)

    async def _cleanup_stale_processes(self) -> None:
        """Clean up stale server processes from previous runs using PID files."""
        pids_dir = os.path.join(self._runtime_dir, "pids")
        if not os.path.exists(pids_dir):
            return

        for fname in os.listdir(pids_dir):
            if not fname.endswith(".pid"):
                continue
            pid_path = os.path.join(pids_dir, fname)
            try:
                with open(pid_path) as f:
                    data = json.load(f)
                pid = data.get("pid")
                if pid is None:
                    continue

                # Verify it's actually our process by checking /proc/{pid}/cmdline
                cmdline_path = f"/proc/{pid}/cmdline"
                if os.path.exists(cmdline_path):
                    with open(cmdline_path, "rb") as f:
                        cmdline = f.read().decode("utf-8", errors="replace")
                    if "slot_" in cmdline and self._python_bin.split("/")[-1] in cmdline:
                        # It's one of our server processes — kill it
                        logger.info(
                            "Cleaning up stale process pid=%d from %s",
                            pid, pid_path,
                        )
                        try:
                            os.killpg(os.getpgid(pid), signal.SIGTERM)
                        except (ProcessLookupError, PermissionError):
                            try:
                                os.kill(pid, signal.SIGTERM)
                            except (ProcessLookupError, PermissionError):
                                pass
                        self._metrics["stale_process_cleanup_count"] += 1
            except Exception as e:
                logger.debug("Error processing PID file %s: %s", pid_path, e)
            finally:
                try:
                    os.remove(pid_path)
                except Exception:
                    pass

    # -----------------------------------------------------------------------
    # Preflight checks (Fix 6)
    # -----------------------------------------------------------------------

    async def _preflight_check(self, num_scenarios: int = 5, concurrent: bool = True) -> None:
        """Verify tool routing correctness before training starts.

        Args:
            num_scenarios: Number of scenarios to sample for verification.
            concurrent: If True, run verifications concurrently (tests real contention).
        """
        await self.initialize()
        scenarios = random.sample(
            list(self._envs_data.keys()),
            min(num_scenarios, len(self._envs_data)),
        )

        if concurrent:
            tasks = [self._verify_scenario(sc) for sc in scenarios]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for sc, r in zip(scenarios, results):
                if isinstance(r, Exception):
                    raise RuntimeError(f"Concurrent preflight FAIL for {sc}: {r}")
        else:
            for sc in scenarios:
                await self._verify_scenario(sc)

        logger.info(
            "Preflight passed for %d scenarios (concurrent=%s)",
            len(scenarios), concurrent,
        )

    async def _verify_scenario(self, scenario: str) -> None:
        """Verify a single scenario: identity + tool names match."""
        slot = await self.acquire(scenario, f"preflight_{scenario}")
        try:
            # 1. Identity verification
            identity = await self._get_identity(slot)
            info = self._get_scenario_info(scenario)
            assert identity["scenario_id"] == scenario, (
                f"scenario_id mismatch: {identity['scenario_id']} != {scenario}"
            )
            assert identity["toolset_hash"] == info.toolset_hash, (
                f"toolset_hash mismatch: {identity['toolset_hash']} != {info.toolset_hash}"
            )
            assert identity["run_id"] == self._run_id, (
                f"run_id mismatch: {identity['run_id']} != {self._run_id}"
            )

            # 2. Verify exposed tools match expected
            if info.tool_names:
                tools = await _mcp_tools_list(slot.base_url, slot.mcp_session_id)
                actual_tools = sorted(
                    t.get("name", "") for t in tools if t.get("name") != "list_tools"
                )
                assert actual_tools == info.tool_names, (
                    f"Tool mismatch for {scenario}: "
                    f"extra={set(actual_tools) - set(info.tool_names)}, "
                    f"missing={set(info.tool_names) - set(actual_tools)}"
                )
        finally:
            await self.release(slot)

    # -----------------------------------------------------------------------
    # Metrics
    # -----------------------------------------------------------------------

    def get_metrics(self) -> dict[str, int]:
        """Return current runtime metrics."""
        return dict(self._metrics)

    # -----------------------------------------------------------------------
    # Shutdown
    # -----------------------------------------------------------------------

    async def shutdown(self) -> None:
        """Kill all persistent server processes."""
        logger.info("Shutting down AWMServerPoolManager (run_id=%s)...", self._run_id)
        self.log_pool_summary("POOL_SHUTDOWN_BEGIN")
        for slot in self._all_slots:
            await self._kill_slot_process(slot)
        logger.info(
            "All server processes terminated. Metrics: %s", self._metrics,
        )
        self.log_pool_summary("POOL_SHUTDOWN_END")
        self._debug_logger.close()
