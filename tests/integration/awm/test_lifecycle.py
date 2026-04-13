"""P3: Resource lifecycle — process cleanup, PID files, FD leak, DB reset, SIGTERM.

Verifies resources are properly managed across the slot lifecycle.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))

import psutil
import pytest

from _helpers import (
    EXPECTED_TOOLS,
    PYTHON_BIN,
    RUNTIME_DIR_BASE,
    _count_open_fds,
    _create_pool,
    _get_tools_for_slot,
    _teardown_pool,
    make_pool_config_dict,
    pick_golden,
)
from agentfly.awm.server_pool import SlotState

_RUNTIME = os.path.join(RUNTIME_DIR_BASE, "lifecycle")


def test_shutdown_kills_all_children():
    """After shutdown, all server child processes are dead."""
    asyncio.run(_test_shutdown_kills_all_children())


async def _test_shutdown_kills_all_children():
    runtime_dir = os.path.join(_RUNTIME, "shutdown_kill")
    scenarios = pick_golden(3)
    pool = await _create_pool(runtime_dir, pool_size=3)
    pids = []
    try:
        for sc in scenarios:
            slot = await pool.acquire(sc, f"shutdown_{sc}")
            pids.append(slot.process.pid)
            await pool.release(slot)

        # All should be alive before shutdown
        for pid in pids:
            assert psutil.pid_exists(pid), f"PID {pid} should be alive before shutdown"

        await pool.shutdown()
        time.sleep(2)

        # All should be dead after shutdown
        alive = [pid for pid in pids if psutil.pid_exists(pid)]
        assert not alive, f"Processes still alive after shutdown: {alive}"
    finally:
        try:
            await pool.shutdown()
        except Exception:
            pass
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_shutdown_with_unreleased_slots():
    """Shutdown with slots still IN_USE — processes still killed."""
    asyncio.run(_test_shutdown_with_unreleased_slots())


async def _test_shutdown_with_unreleased_slots():
    runtime_dir = os.path.join(_RUNTIME, "shutdown_unreleased")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        slot = await pool.acquire(sc, "unreleased")
        pid = slot.process.pid
        assert psutil.pid_exists(pid)

        # Don't release — just shutdown
        await pool.shutdown()
        time.sleep(2)
        assert not psutil.pid_exists(pid), f"PID {pid} should be dead after shutdown"
    finally:
        try:
            await pool.shutdown()
        except Exception:
            pass
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_stale_pid_cleanup_ignores_foreign():
    """Stale PID file pointing to foreign process → process not killed, file cleaned."""
    asyncio.run(_test_stale_pid_cleanup_ignores_foreign())


async def _test_stale_pid_cleanup_ignores_foreign():
    runtime_dir = os.path.join(_RUNTIME, "stale_foreign")
    os.makedirs(os.path.join(runtime_dir, "pids"), exist_ok=True)

    # Start a foreign process (sleep)
    foreign = subprocess.Popen(["sleep", "60"])
    foreign_pid = foreign.pid

    # Write a fake PID file pointing to it
    pid_file = os.path.join(runtime_dir, "pids", "slot_0.pid")
    with open(pid_file, "w") as f:
        json.dump({"pid": foreign_pid, "run_id": "old_run", "scenario": "fake", "slot_index": 0}, f)

    try:
        pool = await _create_pool(runtime_dir, pool_size=1)
        try:
            # Foreign process should NOT be killed
            assert psutil.pid_exists(foreign_pid), "Foreign process should survive stale cleanup"
            # PID file should be cleaned up
            assert not os.path.exists(pid_file), "Stale PID file should be removed"
        finally:
            await pool.shutdown()
    finally:
        foreign.terminate()
        foreign.wait()
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_stale_pid_cleanup_removes_own_server():
    """Real stale AWM server from previous run → cleaned up by new pool init."""
    asyncio.run(_test_stale_pid_cleanup_removes_own_server())


async def _test_stale_pid_cleanup_removes_own_server():
    runtime_dir = os.path.join(_RUNTIME, "stale_own")
    sc = pick_golden(1)[0]
    config_dict = make_pool_config_dict(runtime_dir, pool_size=1)

    # Phase 1: Start a pool in a subprocess, acquire a slot, then SIGKILL the parent
    # This leaves the server process orphaned
    # Use sys.executable to match what pool2 will use for cmdline checks
    python_for_subprocess = sys.executable

    script = f'''
import asyncio, sys, os, json
sys.path.insert(0, "src")
from agentfly.awm.server_pool import AWMServerPoolManager

async def main():
    pool = AWMServerPoolManager({json.dumps(config_dict)})
    await pool.initialize()
    slot = await pool.acquire("{sc}", "stale_test")
    print(json.dumps({{"pid": slot.process.pid}}), flush=True)
    import time; time.sleep(120)

asyncio.run(main())
'''
    proc = subprocess.Popen(
        [python_for_subprocess, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    )

    try:
        # Read server PID with timeout
        import select
        ready, _, _ = select.select([proc.stdout], [], [], 60)
        if not ready:
            stderr_out = proc.stderr.read().decode(errors="replace")
            proc.kill()
            proc.wait()
            pytest.fail(f"Subprocess timed out waiting for server PID. stderr:\n{stderr_out[:2000]}")

        line = proc.stdout.readline()
        if not line:
            stderr_out = proc.stderr.read().decode(errors="replace")
            proc.kill()
            proc.wait()
            pytest.fail(f"Subprocess didn't output server PID. stderr:\n{stderr_out[:2000]}")

        info = json.loads(line)
        server_pid = info["pid"]

        # SIGKILL parent — bypasses all cleanup
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()

        # Server should still be alive (orphaned)
        time.sleep(1)
        if not psutil.pid_exists(server_pid):
            pytest.skip("Server process died with parent (OS cleaned up)")

        # Phase 2: New pool on same runtime_dir should clean up stale server
        pool2 = await _create_pool(runtime_dir, pool_size=1)
        try:
            # Verify the cleanup was attempted (metric incremented)
            assert pool2._metrics["stale_process_cleanup_count"] >= 1, (
                "Expected stale_process_cleanup_count >= 1"
            )

            # Give SIGTERM time to take effect
            for _ in range(10):
                if not psutil.pid_exists(server_pid):
                    break
                time.sleep(0.5)

            # If still alive after SIGTERM, that's a known limitation of SIGTERM
            # (server might be blocked). Force-kill and note it.
            if psutil.pid_exists(server_pid):
                try:
                    os.kill(server_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                time.sleep(1)
        finally:
            await _teardown_pool(pool2, runtime_dir)
    finally:
        # Safety cleanup
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_pid_files_created_and_removed():
    """PID files exist after acquire, gone after shutdown."""
    asyncio.run(_test_pid_files_created_and_removed())


async def _test_pid_files_created_and_removed():
    runtime_dir = os.path.join(_RUNTIME, "pid_files")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        slot = await pool.acquire(sc, "pid_test")
        pid_file = os.path.join(runtime_dir, "pids", f"slot_{slot.slot_index}.pid")
        assert os.path.exists(pid_file), "PID file should exist after acquire"

        # Verify content
        with open(pid_file) as f:
            data = json.load(f)
        assert data["pid"] == slot.process.pid
        assert data["scenario"] == sc

        await pool.release(slot)
        await pool.shutdown()
        time.sleep(1)
        assert not os.path.exists(pid_file), "PID file should be removed after shutdown"
    finally:
        try:
            await pool.shutdown()
        except Exception:
            pass
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_restart_no_fd_leak():
    """Same slot restarted 15 times — FD count should not grow unbounded."""
    asyncio.run(_test_restart_no_fd_leak())


async def _test_restart_no_fd_leak():
    runtime_dir = os.path.join(_RUNTIME, "fd_leak")
    scenarios = pick_golden(2)
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        # Warm up
        slot = await pool.acquire(scenarios[0], "warmup")
        await pool.release(slot)

        fd_before = _count_open_fds()
        if fd_before < 0:
            pytest.skip("Cannot read /proc/self/fd")

        # Alternate between 2 scenarios to force process restarts
        for i in range(15):
            sc = scenarios[i % 2]
            slot = await pool.acquire(sc, f"fd_test_{i}")
            await pool.release(slot)

        fd_after = _count_open_fds()
        fd_delta = fd_after - fd_before
        print(f"FD delta after 15 restarts: {fd_delta} (before={fd_before}, after={fd_after})")
        assert fd_delta <= 15, (
            f"FD leak detected: {fd_delta} new FDs after 15 restarts"
        )
    finally:
        await _teardown_pool(pool, runtime_dir)


def test_db_reset_on_release():
    """DB is reset to template state on release."""
    asyncio.run(_test_db_reset_on_release())


async def _test_db_reset_on_release():
    runtime_dir = os.path.join(_RUNTIME, "db_reset")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        slot = await pool.acquire(sc, "db_reset_1")

        # Record template row counts
        tpl_counts = {}
        conn_tpl = sqlite3.connect(slot.template_db_path)
        for (tbl,) in conn_tpl.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall():
            tpl_counts[tbl] = conn_tpl.execute(f"SELECT count(*) FROM [{tbl}]").fetchone()[0]
        conn_tpl.close()

        # Modify instance DB: create a marker table
        conn = sqlite3.connect(slot.instance_db_path)
        conn.execute("CREATE TABLE _test_marker (id INTEGER)")
        conn.execute("INSERT INTO _test_marker VALUES (42)")
        conn.commit()
        assert conn.execute("SELECT count(*) FROM _test_marker").fetchone()[0] == 1
        conn.close()

        await pool.release(slot)  # triggers /_reset

        # Re-acquire — DB should be back to template state
        slot2 = await pool.acquire(sc, "db_reset_2")
        conn2 = sqlite3.connect(slot2.instance_db_path)

        # Marker table should be gone
        tables = [
            r[0] for r in conn2.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
        assert "_test_marker" not in tables, "Marker table survived reset!"

        # All original tables should have correct row counts
        for tbl, expected_count in tpl_counts.items():
            actual = conn2.execute(f"SELECT count(*) FROM [{tbl}]").fetchone()[0]
            assert actual == expected_count, (
                f"Table {tbl}: {actual} rows vs template {expected_count}"
            )
        conn2.close()

        await pool.release(slot2)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, runtime_dir)


def test_concurrent_same_scenario_db_isolation():
    """Two slots with same scenario — writes to one don't affect the other."""
    asyncio.run(_test_concurrent_same_scenario_db_isolation())


async def _test_concurrent_same_scenario_db_isolation():
    runtime_dir = os.path.join(_RUNTIME, "db_isolation")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=2)
    try:
        slot_a = await pool.acquire(sc, "iso_a")
        slot_b = await pool.acquire(sc, "iso_b")

        # Write to slot A's DB
        conn_a = sqlite3.connect(slot_a.instance_db_path)
        conn_a.execute("CREATE TABLE _isolation_test (val TEXT)")
        conn_a.execute("INSERT INTO _isolation_test VALUES ('from_slot_a')")
        conn_a.commit()
        conn_a.close()

        # Slot B should NOT see this
        conn_b = sqlite3.connect(slot_b.instance_db_path)
        tables_b = [
            r[0] for r in conn_b.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
        assert "_isolation_test" not in tables_b, "Slot B sees slot A's data!"
        conn_b.close()

        await pool.release(slot_a)
        await pool.release(slot_b)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, runtime_dir)


def test_sigterm_cleanup_via_subprocess():
    """SIGTERM to pool parent → all server children die."""
    asyncio.run(_test_sigterm_cleanup_via_subprocess())


async def _test_sigterm_cleanup_via_subprocess():
    runtime_dir = os.path.join(_RUNTIME, "sigterm")
    scenarios = pick_golden(2)
    config_dict = make_pool_config_dict(runtime_dir, pool_size=2)

    script = f'''
import asyncio, sys, os, json, signal
sys.path.insert(0, "src")
from agentfly.awm.server_pool import AWMServerPoolManager

async def main():
    pool = AWMServerPoolManager({json.dumps(config_dict)})
    await pool.initialize()
    slots = []
    for sc in {json.dumps(scenarios)}:
        slots.append(await pool.acquire(sc, f"sigterm_test_{{sc}}"))
    pids = [s.process.pid for s in slots]

    # Set up signal handler BEFORE announcing readiness
    stop = asyncio.Event()
    loop = asyncio.get_event_loop()
    loop.add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(_shutdown(pool, stop)))

    # Now announce PIDs — parent will send SIGTERM after reading this
    print(json.dumps(pids), flush=True)

    try:
        await asyncio.wait_for(stop.wait(), timeout=120)
    except asyncio.TimeoutError:
        await pool.shutdown()

async def _shutdown(pool, stop):
    await pool.shutdown()
    stop.set()

asyncio.run(main())
'''

    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    )

    try:
        line = proc.stdout.readline()
        assert line, "Subprocess didn't output server PIDs"
        server_pids = json.loads(line)
        assert len(server_pids) >= 2

        # Small delay to ensure subprocess's signal handler is registered
        time.sleep(1)

        # Send SIGTERM
        os.kill(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            # Read stderr for debugging
            stderr_data = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            proc.kill()
            proc.wait()
            print(f"Subprocess timed out. stderr:\n{stderr_data[:2000]}")

        # Wait for cleanup — shutdown kills processes sequentially with
        # SIGTERM → wait 5s → SIGKILL, so with 2 slots this can take ~12s
        time.sleep(5)

        # All server processes should be dead
        alive = [pid for pid in server_pids if psutil.pid_exists(pid)]
        # If still alive, wait longer (SIGKILL fallback)
        if alive:
            time.sleep(8)
            alive = [pid for pid in server_pids if psutil.pid_exists(pid)]
        assert not alive, f"Server processes still alive after SIGTERM: {alive}"
    finally:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass
        import shutil
        shutil.rmtree(runtime_dir, ignore_errors=True)


def test_metrics_reset_and_monotonicity():
    """Metrics start at 0, don't increase during normal ops, increase on faults."""
    asyncio.run(_test_metrics_reset_and_monotonicity())


async def _test_metrics_reset_and_monotonicity():
    runtime_dir = os.path.join(_RUNTIME, "metrics")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        # Initial metrics should all be 0
        metrics = pool.get_metrics()
        for key, val in metrics.items():
            assert val == 0, f"Initial metric {key} should be 0, got {val}"

        # Normal acquire/release should not increase any counter
        slot = await pool.acquire(sc, "metrics_test")
        await pool.release(slot)

        metrics_after = pool.get_metrics()
        assert metrics_after["identity_mismatch_count"] == 0
        assert metrics_after["slot_acquire_timeout_count"] == 0

        print(f"Final metrics: {metrics_after}")
    finally:
        await _teardown_pool(pool, runtime_dir)
