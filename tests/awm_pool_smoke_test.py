"""AWM Server Pool Smoke Test — 不需要训练，直接测试基础设施和工具链。

对每个场景执行 5 步验证：acquire → mcp_init → tools_list → tool_call → release
输出清晰的诊断报告，用于排查应用层 vs 模型行为问题。

用法：
  cd /home/jovyan1/AgentFly
  PYTHONPATH=src /home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python \
    tests/awm_pool_smoke_test.py [--scenarios N] [--runtime-dir DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from dataclasses import dataclass, field

import pandas as pd

# Pool and MCP helpers from agentfly
from agentfly.awm.server_pool import (
    AWMServerPoolManager,
    _mcp_call_tool,
    _mcp_initialize,
    _mcp_tools_list,
)

# ---------------------------------------------------------------------------
# Config defaults
# ---------------------------------------------------------------------------

_DEFAULT_PARQUET = "examples/awm_agent/datasets/awm_10scenarios_smoke.parquet"
_DEFAULT_ENVS = "/home/jovyan1/data/AgentWorldModel-1K/gen_envs.jsonl"
_DEFAULT_DB_DIR = "/home/jovyan1/data/AgentWorldModel-1K/databases"
_DEFAULT_RUNTIME = "/tmp/awm_test_runtime"
_DEFAULT_PORT_START = 11000  # legacy, no longer used (ephemeral ports)
_SCENARIO_TIMEOUT = 60  # seconds per scenario

# ---------------------------------------------------------------------------
# Result data
# ---------------------------------------------------------------------------


@dataclass
class StepResult:
    name: str
    ok: bool
    detail: str = ""
    elapsed: float = 0.0


@dataclass
class ScenarioResult:
    scenario: str
    steps: list[StepResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(s.ok for s in self.steps)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pick_list_tool(tools: list[dict]) -> tuple[str, dict]:
    """Pick a tool suitable for a read-only smoke test call.

    Prefers tools whose name starts with ``list_`` or ``get_``, falling back
    to the first tool.  Returns (tool_name, arguments) where arguments is
    always ``{}`` (empty) — list/get endpoints typically work with no args.
    """
    for prefix in ("list_", "get_"):
        for t in tools:
            name = t.get("name", "")
            if name.startswith(prefix):
                return name, {}
    # Fallback: first tool with empty args
    return tools[0].get("name", "unknown"), {}


def _fmt_step(step: StepResult) -> str:
    tag = "OK" if step.ok else "FAIL"
    detail = f" ({step.detail})" if step.detail else ""
    timing = f", {step.elapsed:.1f}s" if step.elapsed > 0.1 else ""
    return f"  {step.name + ':':14s}{tag}{detail}{timing}"


# ---------------------------------------------------------------------------
# Core test routine
# ---------------------------------------------------------------------------


async def test_scenario(
    pool: AWMServerPoolManager,
    scenario: str,
    idx: int,
    total: int,
) -> ScenarioResult:
    """Run the 5-step smoke test for one scenario."""
    result = ScenarioResult(scenario=scenario)
    print(f"\n[{idx}/{total}] {scenario}")

    slot = None
    try:
        # Step 1: acquire
        t0 = time.time()
        slot = await asyncio.wait_for(
            pool.acquire(scenario, f"smoke_test_{idx}"),
            timeout=_SCENARIO_TIMEOUT,
        )
        elapsed = time.time() - t0
        result.steps.append(StepResult(
            "acquire", True,
            f"port {slot.port}", elapsed,
        ))
        print(_fmt_step(result.steps[-1]))

        # Step 2: mcp_init (already done by acquire, verify session_id)
        t0 = time.time()
        session_id = slot.mcp_session_id
        ok = bool(session_id)
        elapsed = time.time() - t0
        result.steps.append(StepResult(
            "mcp_init", ok,
            f"session={session_id[:12]}..." if session_id and len(session_id) > 12 else f"session={session_id}",
            elapsed,
        ))
        print(_fmt_step(result.steps[-1]))
        if not ok:
            return result

        # Step 3: tools_list
        t0 = time.time()
        tools = await asyncio.wait_for(
            _mcp_tools_list(slot.base_url, session_id),
            timeout=30,
        )
        elapsed = time.time() - t0
        n_tools = len(tools)
        ok = n_tools >= 1
        result.steps.append(StepResult(
            "tools_list", ok,
            f"{n_tools} tools", elapsed,
        ))
        print(_fmt_step(result.steps[-1]))
        if not ok:
            return result

        # Step 4: tool_call — pick a list_*/get_* tool and call with empty args
        tool_name, tool_args = _pick_list_tool(tools)
        t0 = time.time()
        try:
            call_result = await asyncio.wait_for(
                _mcp_call_tool(slot.base_url, session_id, tool_name, tool_args),
                timeout=30,
            )
            elapsed = time.time() - t0
            # Check isError flag if present
            is_error = call_result.get("isError", False)
            content = call_result.get("content", [])
            # Summarise first content block
            summary = ""
            if content and isinstance(content, list) and len(content) > 0:
                text = content[0].get("text", "")
                if len(text) > 80:
                    summary = text[:80] + "..."
                else:
                    summary = text
            detail = f"{tool_name}"
            if is_error:
                # isError=True means the tool returned an application error,
                # but the MCP server itself responded correctly (HTTP 200).
                # This is typically a missing-required-arg issue, not an
                # infrastructure bug, so we treat it as WARN (still ok=True).
                detail += " → isError=True (WARN: tool returned error, server OK)"
                ok_step = True
            elif summary:
                detail += f" → {summary}"
                ok_step = True
            else:
                ok_step = True
            result.steps.append(StepResult(
                "tool_call", ok_step, detail, elapsed,
            ))
        except Exception as e:
            elapsed = time.time() - t0
            result.steps.append(StepResult(
                "tool_call", False,
                f"{tool_name} → {type(e).__name__}: {e}", elapsed,
            ))
        print(_fmt_step(result.steps[-1]))

        # Step 5: release
        t0 = time.time()
        await asyncio.wait_for(
            pool.release(slot),
            timeout=30,
        )
        elapsed = time.time() - t0
        result.steps.append(StepResult(
            "release", True,
            f"reset_count={slot.reset_count}", elapsed,
        ))
        slot = None  # Mark released so finally block doesn't double-release
        print(_fmt_step(result.steps[-1]))

    except Exception as e:
        result.steps.append(StepResult(
            "error", False,
            f"{type(e).__name__}: {e}",
        ))
        print(_fmt_step(result.steps[-1]))
    finally:
        # Safety release if we acquired but didn't release
        if slot is not None:
            try:
                await pool.release(slot)
            except Exception:
                pass

    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def main():
    parser = argparse.ArgumentParser(description="AWM Server Pool Smoke Test")
    parser.add_argument("--scenarios", type=int, default=10,
                        help="Number of scenarios to test (default: 10)")
    parser.add_argument("--parquet", type=str, default=_DEFAULT_PARQUET,
                        help="Path to parquet with scenario list")
    parser.add_argument("--runtime-dir", type=str, default=_DEFAULT_RUNTIME,
                        help="Runtime directory for test slots")
    parser.add_argument("--pool-size", type=int, default=4,
                        help="Pool size (concurrent slots)")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Enable verbose logging")
    args = parser.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    else:
        logging.basicConfig(level=logging.WARNING)

    # Load scenario list from parquet
    df = pd.read_parquet(args.parquet)
    # The parquet should have a 'scenario' or 'extra_info' column
    if "scenario" in df.columns:
        scenarios = df["scenario"].unique().tolist()
    elif "extra_info" in df.columns:
        import json as _json
        scenarios = list({
            _json.loads(r)["scenario"] if isinstance(r, str) else r["scenario"]
            for r in df["extra_info"]
        })
    else:
        print("ERROR: Cannot find scenario column in parquet. Columns:", df.columns.tolist())
        sys.exit(1)

    scenarios = scenarios[: args.scenarios]

    print("=== AWM Pool Smoke Test ===")
    print(f"Runtime:   {args.runtime_dir}")
    print(f"Ports:     ephemeral (OS-assigned)")
    print(f"Scenarios: {len(scenarios)}")

    # Create pool
    pool_config = {
        "envs_load_path": _DEFAULT_ENVS,
        "db_base_dir": _DEFAULT_DB_DIR,
        "runtime_dir": args.runtime_dir,
        "pool_size": args.pool_size,
        "server_startup_timeout": 30,
        "slot_acquire_timeout": 60,
    }
    pool = AWMServerPoolManager(pool_config)
    await pool.initialize()

    results: list[ScenarioResult] = []
    try:
        for i, scenario in enumerate(scenarios, 1):
            r = await test_scenario(pool, scenario, i, len(scenarios))
            results.append(r)
    finally:
        print("\nShutting down pool...")
        await pool.shutdown()

    # Summary
    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed
    tool_errors = sum(
        1 for r in results
        for s in r.steps
        if s.name == "tool_call" and not s.ok
    )
    tool_warns = sum(
        1 for r in results
        for s in r.steps
        if s.name == "tool_call" and s.ok and "isError=True" in s.detail
    )

    print("\n=== Summary ===")
    print(f"Total:            {len(results)} scenarios")
    print(f"Pass:             {passed}")
    print(f"Fail:             {failed}")
    print(f"Tool call errors: {tool_errors}")
    print(f"Tool call warns:  {tool_warns}  (isError=True but server responded OK)")

    if failed > 0:
        print("\nFailed scenarios:")
        for r in results:
            if not r.passed:
                fail_steps = [s for s in r.steps if not s.ok]
                print(f"  - {r.scenario}: {', '.join(s.name + '=' + s.detail for s in fail_steps)}")

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    asyncio.run(main())
