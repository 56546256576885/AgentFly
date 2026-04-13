"""Shared fixtures and helpers for AWM server pool integration tests.

Uses real AWM server processes (no mocks) against actual scenario data.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import sys
import time
import warnings
from dataclasses import dataclass, field

import psutil

# ---------------------------------------------------------------------------
# Pool imports
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))

from agentfly.awm.server_pool import (  # noqa: E402
    AWMServerPoolManager,
    ScenarioInfo,
    ServerSlot,
    SlotState,
    _mcp_initialize,
    _mcp_tools_list,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ENVS_LOAD_PATH = os.getenv("AWM_ENVS_PATH", "data/AgentWorldModel-1K/gen_envs.jsonl")
DB_BASE_DIR = os.getenv("AWM_DB_DIR", "data/AgentWorldModel-1K/databases")
RUNTIME_DIR_BASE = "/tmp/awm_integration_tests"
PYTHON_BIN = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    ".pixi", "envs", "agentfly-locked", "bin", "python",
)

GOLDEN_SCENARIOS = [
    "discussion_forum_7",
    "b2b_workflow_line_of_business_app_1",
    "patient_portal_1",
    "q_a_forum_1",
    "transportation_logistics_1",
    "community_forum_2",
]

# Populated at module load time by _warmup_golden_scenarios()
EXPECTED_TOOLS: dict[str, list[str]] = {}
_VALIDATED_GOLDEN: list[str] = []

logger = logging.getLogger("awm_integration")


# ---------------------------------------------------------------------------
# Core helpers (defined before warmup so it can use them)
# ---------------------------------------------------------------------------


async def _create_pool(
    runtime_dir: str,
    pool_size: int = 4,
    run_id: str | None = None,
) -> AWMServerPoolManager:
    """Create and initialize a pool manager."""
    os.makedirs(runtime_dir, exist_ok=True)
    config = {
        "envs_load_path": ENVS_LOAD_PATH,
        "db_base_dir": DB_BASE_DIR,
        "runtime_dir": runtime_dir,
        "pool_size": pool_size,
        "server_startup_timeout": 30,
        "slot_acquire_timeout": 60,
    }
    if run_id:
        config["run_id"] = run_id
    pool = AWMServerPoolManager(config)
    await pool.initialize()
    return pool


async def _teardown_pool(pool: AWMServerPoolManager, runtime_dir: str) -> None:
    """Shutdown pool and clean up runtime directory."""
    try:
        await pool.shutdown()
    except Exception as e:
        logger.warning("Pool shutdown error: %s", e)
    shutil.rmtree(runtime_dir, ignore_errors=True)


def _count_open_fds() -> int:
    """Count open file descriptors for the current process."""
    fd_dir = f"/proc/{os.getpid()}/fd"
    try:
        return len(os.listdir(fd_dir))
    except OSError:
        return -1


def _assert_no_orphan_processes(pids: list[int]) -> None:
    """Assert all given PIDs are dead."""
    alive = [pid for pid in pids if psutil.pid_exists(pid)]
    assert not alive, f"Orphan processes still alive: {alive}"


async def _get_tools_for_slot(slot: ServerSlot) -> list[str]:
    """Get sorted tool names (excluding list_tools) from a live slot."""
    tools = await _mcp_tools_list(slot.base_url, slot.mcp_session_id)
    return sorted(t.get("name", "") for t in tools if t.get("name") != "list_tools")


# ---------------------------------------------------------------------------
# WorkerResult for stress tests
# ---------------------------------------------------------------------------


@dataclass
class WorkerResult:
    worker_id: int
    total: int = 0
    mismatch: int = 0
    errors: int = 0
    error_details: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pool config dict builder (for subprocess-based tests)
# ---------------------------------------------------------------------------


def make_pool_config_dict(runtime_dir: str, pool_size: int = 2) -> dict:
    """Return a serializable pool config dict for use in subprocess scripts."""
    return {
        "envs_load_path": ENVS_LOAD_PATH,
        "db_base_dir": DB_BASE_DIR,
        "runtime_dir": runtime_dir,
        "pool_size": pool_size,
        "server_startup_timeout": 30,
        "slot_acquire_timeout": 60,
    }


# ---------------------------------------------------------------------------
# Scenario pickers
# ---------------------------------------------------------------------------


def pick_golden(n: int | None = None) -> list[str]:
    """Return validated golden scenarios (up to n)."""
    if n is None:
        return list(_VALIDATED_GOLDEN)
    return list(_VALIDATED_GOLDEN[:n])


def pick_random_scenarios(n: int) -> list[str]:
    """Pick n random clean scenarios from the full envs file."""
    import random

    with open(ENVS_LOAD_PATH) as f:
        all_scenarios = [json.loads(line.strip())["scenario"] for line in f if line.strip()]
    # Filter: DB must exist
    clean = [
        sc for sc in all_scenarios
        if os.path.exists(os.path.join(DB_BASE_DIR, f"{sc}.db"))
    ]
    return random.sample(clean, min(n, len(clean)))


# ---------------------------------------------------------------------------
# Module-level warmup: validate GOLDEN_SCENARIOS and cache expected tools
# ---------------------------------------------------------------------------


def _warmup_golden_scenarios() -> None:
    """Validate each golden scenario and cache its tool names.

    Runs a real acquire + tools_list for each scenario. Failed scenarios are
    removed from the validated set with a WARNING.
    """
    global _VALIDATED_GOLDEN

    runtime_dir = os.path.join(RUNTIME_DIR_BASE, "warmup")

    async def _do_warmup():
        pool = await _create_pool(runtime_dir, pool_size=2)
        try:
            for sc in GOLDEN_SCENARIOS:
                try:
                    slot = await asyncio.wait_for(
                        pool.acquire(sc, f"warmup_{sc}"),
                        timeout=60,
                    )
                    try:
                        tools = await _mcp_tools_list(slot.base_url, slot.mcp_session_id)
                        tool_names = sorted(
                            t.get("name", "") for t in tools if t.get("name") != "list_tools"
                        )
                        EXPECTED_TOOLS[sc] = tool_names
                        _VALIDATED_GOLDEN.append(sc)
                        logger.info("Warmup OK: %s (%d tools)", sc, len(tool_names))
                    finally:
                        await pool.release(slot)
                except Exception as e:
                    warnings.warn(
                        f"Golden scenario '{sc}' failed warmup: {e}. Excluding from tests.",
                        stacklevel=2,
                    )
        finally:
            await _teardown_pool(pool, runtime_dir)

    asyncio.run(_do_warmup())
    if len(_VALIDATED_GOLDEN) < 2:
        raise RuntimeError(
            f"Only {len(_VALIDATED_GOLDEN)} golden scenarios validated. Need at least 2."
        )
    logger.info(
        "Warmup complete: %d/%d golden scenarios validated",
        len(_VALIDATED_GOLDEN), len(GOLDEN_SCENARIOS),
    )


# ---------------------------------------------------------------------------
# Run warmup at import time
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
_warmup_golden_scenarios()
