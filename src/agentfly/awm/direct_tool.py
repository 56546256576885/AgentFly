"""AWM Direct Tool — HTTP REST tool executor for OpenAI function calling.

Replaces the MCP 2-tool architecture (list_tools + call_tool) with direct
per-scenario tool execution via HTTP REST calls to the AWM FastAPI server.

Each tool call is routed using the scenario's routing_map (loaded from parquet
via interaction_instance) to the correct HTTP endpoint.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional
from uuid import uuid4

import requests

from verl.tools.base_tool import BaseTool
from verl.tools.schemas import OpenAIFunctionToolSchema, ToolResponse
from verl.utils.rollout_trace import rollout_trace_op

logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("VERL_LOGGING_LEVEL", "WARN"))


def _http_call_tool(
    base_url: str,
    routing_map: dict,
    tool_name: str,
    arguments: dict,
    timeout: int = 30,
) -> str:
    """Execute a tool via HTTP REST, return JSON string."""
    if tool_name not in routing_map:
        return json.dumps({"error": f"Unknown tool: {tool_name}"})

    info = routing_map[tool_name]
    path: str = info["path"]
    method: str = info["method"].upper()
    param_routing: dict = info.get("param_routing", {})

    path_params, query_params, body_params = {}, {}, {}
    for k, v in arguments.items():
        ptype = param_routing.get(k, "query")
        if ptype == "path":
            path_params[k] = v
        elif ptype == "body":
            body_params[k] = v
        else:
            query_params[k] = v

    for k, v in path_params.items():
        path = path.replace(f"{{{k}}}", str(v))

    url = base_url.rstrip("/") + path

    try:
        if method == "GET":
            resp = requests.get(url, params=query_params, timeout=timeout)
        elif method == "POST":
            resp = requests.post(url, params=query_params, json=body_params or None, timeout=timeout)
        elif method == "PATCH":
            resp = requests.patch(url, params=query_params, json=body_params or None, timeout=timeout)
        elif method == "PUT":
            resp = requests.put(url, params=query_params, json=body_params or None, timeout=timeout)
        elif method == "DELETE":
            resp = requests.delete(url, params=query_params, timeout=timeout)
        else:
            resp = requests.request(method, url, params=query_params, json=body_params or None, timeout=timeout)

        try:
            return json.dumps(resp.json(), ensure_ascii=False)
        except Exception:
            return resp.text
    except requests.exceptions.Timeout:
        return json.dumps({"error": f"Tool call timed out after {timeout}s"})
    except requests.exceptions.ConnectionError as e:
        return json.dumps({"error": f"Connection error: {e}"})
    except Exception as e:
        return json.dumps({"error": str(e)})


# Recoverable error patterns (same as mcp_tool.py)
_RECOVERABLE_PATTERNS = [
    "is a required property",
    "is not of type",
    "is not valid under any of the given schemas",
    "does not match",
    "is too short",
    "is too long",
    "is less than the minimum",
    "is greater than the maximum",
    "additional properties are not allowed",
    "integrityerror",
    "unique constraint failed",
    "not null constraint failed",
    "foreign key constraint failed",
    "check constraint failed",
]


def _is_recoverable_error(text: str) -> bool:
    lower = text.lower()
    return any(p in lower for p in _RECOVERABLE_PATTERNS)


class AWMDirectTool(BaseTool):
    """Direct HTTP REST tool executor for AWM environments.

    Unlike AWMMCPTool which uses list_tools/call_tool meta-tools,
    this tool directly executes any scenario tool by name via HTTP REST.
    The routing_map and base_url come from the interaction_instance.
    """

    def __init__(self, config: dict, tool_schema: OpenAIFunctionToolSchema):
        super().__init__(config, tool_schema)
        self._instance_dict: dict[str, dict[str, Any]] = {}
        self.timeout = float(config.get("timeout", 30))

    async def create(
        self, instance_id: Optional[str] = None, **kwargs
    ) -> tuple[str, ToolResponse]:
        if instance_id is None:
            instance_id = str(uuid4())
        self._instance_dict[instance_id] = {
            "interaction_ref": kwargs.get("interaction_instance", {}),
        }
        return instance_id, ToolResponse()

    @rollout_trace_op
    async def execute(
        self, instance_id: str, parameters: dict[str, Any], **kwargs
    ) -> tuple[ToolResponse, float | None, dict]:
        inst = self._instance_dict.get(instance_id, {})
        interaction_ref = inst.get("interaction_ref", {})

        routing_map = interaction_ref.get("routing_map", {})
        base_url = interaction_ref.get("base_url", "")
        tool_name = kwargs.get("_tool_name", self.name)

        metrics: dict[str, Any] = {"tool_name": tool_name}

        # Expose runtime verifier inputs to agent_data
        agent_data = kwargs.get("agent_data")
        if agent_data is not None:
            for key in [
                "scenario", "task_idx", "task", "verifier_code",
                "initial_db_path", "final_db_path", "final_answer",
                "initial_db_artifact",
            ]:
                if key in interaction_ref:
                    agent_data.extra_fields[key] = interaction_ref[key]

        if not routing_map or not base_url:
            self._record_tool_call(interaction_ref, {
                "name": tool_name, "success": False, "error": "no routing/url",
            })
            return ToolResponse(text="Error: no routing map or base URL"), None, metrics

        # Check tool exists in routing map
        if tool_name not in routing_map:
            self._record_tool_call(interaction_ref, {
                "name": tool_name, "success": False, "violation": "unknown_tool",
            })
            available = sorted(routing_map.keys())
            metrics["force_terminate"] = True
            metrics["violation"] = "hallucinated_tool"
            return (
                ToolResponse(text=f"Error: tool '{tool_name}' not found. "
                             f"Available: {available[:20]}"),
                None,
                metrics,
            )

        # Execute via HTTP REST
        try:
            result = _http_call_tool(
                base_url, routing_map, tool_name, parameters,
                timeout=int(self.timeout),
            )
            # Check for server errors
            is_error = False
            try:
                parsed = json.loads(result)
                if isinstance(parsed, dict) and "error" in parsed:
                    error_text = str(parsed["error"]).lower()
                    is_error = not _is_recoverable_error(error_text)
            except Exception:
                pass

            self._record_tool_call(interaction_ref, {
                "name": tool_name,
                "arguments": parameters,
                "success": not is_error,
                "is_server_error": is_error,
            })

            if is_error:
                metrics["force_terminate"] = True
                metrics["is_server_error"] = True

            return ToolResponse(text=result), None, metrics

        except Exception as e:
            self._record_tool_call(interaction_ref, {
                "name": tool_name, "success": False, "error": str(e),
            })
            return ToolResponse(text=f"Error: {e}"), None, metrics

    def _record_tool_call(self, interaction_ref: dict, entry: dict) -> None:
        history = interaction_ref.get("tool_call_history")
        if history is not None:
            history.append(entry)

    async def release(self, instance_id: str, **kwargs) -> None:
        self._instance_dict.pop(instance_id, None)
