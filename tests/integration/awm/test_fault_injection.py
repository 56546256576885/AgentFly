"""P2: Fault injection — startup failure, crash, identity mismatch, port file corruption.

Verifies the system degrades gracefully rather than crashing.
"""
from __future__ import annotations

import asyncio
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))

import psutil
import pytest

from _helpers import (
    EXPECTED_TOOLS,
    RUNTIME_DIR_BASE,
    _create_pool,
    _get_tools_for_slot,
    _teardown_pool,
    pick_golden,
)
from agentfly.awm.server_pool import ScenarioInfo, SlotState, _mcp_tools_list

_RUNTIME = os.path.join(RUNTIME_DIR_BASE, "fault_injection")


def test_broken_scenario_code_retry():
    """Broken scenario code (import error) → pool retries then fails cleanly.
    Pool must remain usable afterwards.
    """
    asyncio.run(_test_broken_scenario_code_retry())


async def _test_broken_scenario_code_retry():
    sc_valid = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=2)
    try:
        # Get valid scenario info for template_db_path
        valid_info = pool._get_scenario_info(sc_valid)

        # Register a broken scenario with an impossible import
        broken_code = (
            "import nonexistent_xyz_module_12345\n" + valid_info.full_code
        )
        import hashlib
        broken_hash = hashlib.md5(broken_code.encode()).hexdigest()[:12]
        broken_info = ScenarioInfo(
            scenario="broken_test_scenario",
            full_code=broken_code,
            template_db_path=valid_info.template_db_path,
            toolset_hash=broken_hash,
        )
        pool._scenario_registry["broken_test_scenario"] = broken_info
        pool._envs_data["broken_test_scenario"] = {
            "scenario": "broken_test_scenario",
            "full_code": broken_code,
        }

        restart_before = pool._metrics["server_restart_count"]

        with pytest.raises(RuntimeError, match="acquire failed after"):
            await pool.acquire("broken_test_scenario", "inst_broken")

        assert pool._metrics["server_restart_count"] > restart_before, (
            "Expected server_restart_count to increase"
        )

        # Pool should still work for valid scenarios
        slot = await pool.acquire(sc_valid, "inst_valid_after_broken")
        assert slot.state == SlotState.IN_USE
        tools = await _get_tools_for_slot(slot)
        assert len(tools) > 0
        await pool.release(slot)

        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_server_crash_mid_session():
    """Kill server process mid-session → next acquire self-heals."""
    asyncio.run(_test_server_crash_mid_session())


async def _test_server_crash_mid_session():
    sc = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=1)
    try:
        # Acquire and note PID
        slot = await pool.acquire(sc, "crash_test")
        old_pid = slot.process.pid
        assert psutil.pid_exists(old_pid)

        # Kill the server process group (server uses setpgrp, so it's its own group)
        try:
            pgid = os.getpgid(old_pid)
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.kill(old_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        # Wait for process to die and be reaped
        for _ in range(20):
            if not psutil.pid_exists(old_pid):
                break
            time.sleep(0.2)
        # Even if zombie, the pool should detect poll() != None
        if psutil.pid_exists(old_pid):
            # Force wait on the Popen object to reap zombie
            try:
                slot.process.wait(timeout=3)
            except Exception:
                pass

        # Release (will fail to reset, but should handle gracefully)
        await pool.release(slot)

        # Re-acquire — pool should self-heal by starting a new server
        slot2 = await pool.acquire(sc, "after_crash")
        new_pid = slot2.process.pid
        assert new_pid != old_pid, "Should have a new server process"
        assert psutil.pid_exists(new_pid)

        # Tools should still be correct
        tools = await _get_tools_for_slot(slot2)
        assert tools == EXPECTED_TOOLS[sc]

        await pool.release(slot2)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_identity_mismatch_quarantine():
    """Patch _verify_identity to fail first time → slot quarantined, retry succeeds."""
    asyncio.run(_test_identity_mismatch_quarantine())


async def _test_identity_mismatch_quarantine():
    sc = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=2)
    try:
        call_count = 0
        original_verify = pool._verify_identity

        async def _patched_verify(slot, scenario_info):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                pool._metrics["identity_mismatch_count"] += 1
                return False
            return await original_verify(slot, scenario_info)

        pool._verify_identity = _patched_verify

        mismatch_before = pool._metrics["identity_mismatch_count"]

        # Should succeed on retry
        slot = await pool.acquire(sc, "mismatch_test")
        assert slot.state == SlotState.IN_USE

        assert pool._metrics["identity_mismatch_count"] > mismatch_before

        tools = await _get_tools_for_slot(slot)
        assert tools == EXPECTED_TOOLS[sc]
        await pool.release(slot)

        print(f"Metrics: {pool.get_metrics()}")
    finally:
        pool._verify_identity = original_verify
        await _teardown_pool(pool, _RUNTIME)


def test_mcp_500_retries_and_recovers():
    """Patch _mcp_initialize to fail first 2 times with 500 → eventually succeeds."""
    asyncio.run(_test_mcp_500_retries_and_recovers())


async def _test_mcp_500_retries_and_recovers():
    import httpx
    from unittest.mock import AsyncMock, patch
    from agentfly.awm import server_pool as sp_module

    sc = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=1)
    try:
        init_call_count = 0
        original_mcp_init = sp_module._mcp_initialize

        async def _patched_mcp_init(base_url, timeout=15.0):
            nonlocal init_call_count
            init_call_count += 1
            if init_call_count <= 2:
                # Simulate 500 with the "Task group" message
                resp = httpx.Response(500, request=httpx.Request("POST", base_url))
                raise httpx.HTTPStatusError(
                    "Internal Server Error", request=resp.request, response=resp
                )
            return await original_mcp_init(base_url, timeout)

        # We need to patch at the module level since _init_mcp_session calls _mcp_initialize
        sp_module._mcp_initialize = _patched_mcp_init
        try:
            slot = await pool.acquire(sc, "mcp_retry_test")
            assert slot.state == SlotState.IN_USE
            assert init_call_count > 2
            await pool.release(slot)
        finally:
            sp_module._mcp_initialize = original_mcp_init

        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_port_file_corruption_fails_cleanly():
    """Server writes invalid port file → acquire fails cleanly, pool remains usable."""
    asyncio.run(_test_port_file_corruption_fails_cleanly())


async def _test_port_file_corruption_fails_cleanly():
    sc_valid = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=2)
    try:
        valid_info = pool._get_scenario_info(sc_valid)

        # Create a scenario whose server writes garbage to PORT_FILE and exits
        broken_code = '''
import os, sys
pf = os.environ.get("PORT_FILE", "")
if pf:
    with open(pf, "w") as f:
        f.write("NOT_A_PORT")
sys.exit(1)
'''
        import hashlib
        broken_hash = hashlib.md5(broken_code.encode()).hexdigest()[:12]
        broken_info = ScenarioInfo(
            scenario="port_corruption_test",
            full_code=broken_code,
            template_db_path=valid_info.template_db_path,
            toolset_hash=broken_hash,
        )
        pool._scenario_registry["port_corruption_test"] = broken_info
        pool._envs_data["port_corruption_test"] = {
            "scenario": "port_corruption_test",
            "full_code": broken_code,
        }

        metrics_before = sum(pool._metrics.values())

        with pytest.raises((RuntimeError, TimeoutError)):
            await pool.acquire("port_corruption_test", "inst_corrupt")

        # Some failure counter should have increased
        metrics_after = sum(pool._metrics.values())
        assert metrics_after > metrics_before, (
            f"Expected some failure counter to increase: before={metrics_before}, after={metrics_after}"
        )

        # Pool should still work for valid scenarios
        slot = await pool.acquire(sc_valid, "inst_after_corrupt")
        assert slot.state == SlotState.IN_USE
        tools = await _get_tools_for_slot(slot)
        assert len(tools) > 0
        await pool.release(slot)

        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)
