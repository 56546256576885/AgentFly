"""P1: High-concurrency stress — detect race conditions, deadlocks, slot leaks.

Can also run as standalone script: python test_stress.py --concurrency 24 --rounds 50
"""
from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
import time
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(__file__))

import pytest

from _helpers import (
    EXPECTED_TOOLS,
    RUNTIME_DIR_BASE,
    WorkerResult,
    _create_pool,
    _get_tools_for_slot,
    _teardown_pool,
    pick_golden,
    pick_random_scenarios,
)
from agentfly.awm.server_pool import _mcp_tools_list

_RUNTIME = os.path.join(RUNTIME_DIR_BASE, "stress")


# ---------------------------------------------------------------------------
# Worker coroutine
# ---------------------------------------------------------------------------


async def _worker(
    worker_id: int,
    rounds: int,
    pool,
    scenarios: list[str],
    expected_tools: dict[str, list[str]],
    tools_check_interval: int = 5,
) -> WorkerResult:
    result = WorkerResult(worker_id=worker_id)
    for r in range(rounds):
        sc = random.choice(scenarios)
        try:
            slot = None
            # Retry on "No available slots" — with backoff
            for attempt in range(5):
                try:
                    slot = await asyncio.wait_for(
                        pool.acquire(sc, f"w{worker_id}_r{r}"),
                        timeout=90,
                    )
                    break
                except RuntimeError as e:
                    if "No available slots" in str(e) and attempt < 4:
                        await asyncio.sleep(0.5 + random.random())
                        continue
                    raise

            if slot is None:
                result.errors += 1
                result.error_details.append(f"r{r}: could not acquire after retries")
                continue
            try:
                # Check identity every round
                identity = await pool._get_identity(slot)
                if identity["scenario_id"] != sc:
                    result.mismatch += 1
                    result.error_details.append(
                        f"r{r}: identity {identity['scenario_id']} != {sc}"
                    )

                # Check tools at interval
                if r % tools_check_interval == 0 and sc in expected_tools:
                    actual = await _get_tools_for_slot(slot)
                    if actual != expected_tools[sc]:
                        result.mismatch += 1
                        result.error_details.append(
                            f"r{r}: tools mismatch for {sc}"
                        )

                result.total += 1
            finally:
                await pool.release(slot)
        except Exception as e:
            result.errors += 1
            result.error_details.append(f"r{r}: {type(e).__name__}: {e}")

        # Progress logging
        if (r + 1) % 10 == 0:
            print(
                f"  Worker {worker_id}: {r+1}/{rounds} done "
                f"(mismatch={result.mismatch}, errors={result.errors})"
            )

    return result


def _check_results(results: list[WorkerResult], pool):
    """Common assertions for stress test results."""
    total_mismatch = sum(r.mismatch for r in results)
    total_errors = sum(r.errors for r in results)
    total_rounds = sum(r.total for r in results)

    print(f"\nStress results: {total_rounds} successful rounds, "
          f"{total_mismatch} mismatches, {total_errors} errors")
    print(f"Pool metrics: {pool.get_metrics()}")

    if total_errors > 0:
        error_details = [d for r in results for d in r.error_details if "Error" in d or "error" in d]
        print(f"Error details (first 10): {error_details[:10]}")

    assert total_mismatch == 0, (
        f"Identity/tool mismatches: {[d for r in results for d in r.error_details if 'mismatch' in d]}"
    )
    assert total_errors == 0, (
        f"Errors: {[d for r in results for d in r.error_details]}"
    )
    assert pool._metrics["identity_mismatch_count"] == 0

    # Slot leak check
    free_count = pool._unassigned.qsize()
    for q in pool._scenario_free.values():
        free_count += q.qsize()
    in_use = sum(1 for s in pool._all_slots if s.in_use)
    assert free_count + in_use == pool._pool_size, (
        f"Slot leak: free={free_count} + in_use={in_use} != pool_size={pool._pool_size}"
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_concurrent_stress_gate():
    """Gate test: 16 concurrent × 20 rounds — must pass before GPU training."""
    asyncio.run(_test_concurrent_stress(concurrency=16, rounds=20, pool_size=16))


async def _test_concurrent_stress(concurrency: int, rounds: int, pool_size: int):
    runtime_dir = os.path.join(_RUNTIME, f"stress_{concurrency}x{rounds}")
    scenarios = pick_golden()
    pool = await _create_pool(runtime_dir, pool_size=pool_size)
    try:
        print(f"\nStress test: {concurrency} workers × {rounds} rounds, "
              f"pool_size={pool_size}, scenarios={len(scenarios)}")
        t0 = time.time()

        tasks = [
            _worker(i, rounds, pool, scenarios, EXPECTED_TOOLS)
            for i in range(concurrency)
        ]
        results = await asyncio.gather(*tasks)

        elapsed = time.time() - t0
        print(f"Elapsed: {elapsed:.1f}s")
        _check_results(results, pool)
    finally:
        await _teardown_pool(pool, runtime_dir)


def test_concurrent_stress_soak():
    """Soak test: 24 concurrent × 50 rounds — run before GPU training."""
    asyncio.run(_test_concurrent_stress(concurrency=24, rounds=50, pool_size=24))


def test_rapid_sequential_100():
    """Same scenario, 100 rapid sequential acquire/release cycles."""
    asyncio.run(_test_rapid_sequential_100())


async def _test_rapid_sequential_100():
    runtime_dir = os.path.join(_RUNTIME, "rapid_100")
    sc = pick_golden(1)[0]
    pool = await _create_pool(runtime_dir, pool_size=1)
    try:
        print(f"\nRapid sequential: 100 cycles for {sc}")
        t0 = time.time()

        for i in range(100):
            slot = await pool.acquire(sc, f"rapid_{i}")
            # Check tools every 10th iteration
            if i % 10 == 0:
                actual = await _get_tools_for_slot(slot)
                assert actual == EXPECTED_TOOLS[sc], f"Cycle {i}: tool mismatch"
            await pool.release(slot)

            if (i + 1) % 25 == 0:
                print(f"  {i+1}/100 done")

        elapsed = time.time() - t0
        print(f"Elapsed: {elapsed:.1f}s ({elapsed/100*1000:.0f}ms/cycle)")
        assert pool._metrics["identity_mismatch_count"] == 0
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, runtime_dir)


def test_orphan_reclaim_under_repeated_owner_loss():
    """Repeatedly orphan live slots and ensure reclaim returns capacity."""
    asyncio.run(_test_orphan_reclaim_under_repeated_owner_loss())


async def _test_orphan_reclaim_under_repeated_owner_loss():
    runtime_dir = os.path.join(_RUNTIME, "orphan_reclaim")
    scenarios = pick_golden(2)
    pool = await _create_pool(runtime_dir, pool_size=2)
    try:
        for i in range(20):
            sc = scenarios[i % len(scenarios)]
            instance_id = f"orphan_{i}"
            pool.register_instance(instance_id, scenario=sc)
            slot = await pool.acquire(sc, instance_id)

            # Simulate losing the interaction owner without calling release.
            pool.unregister_instance(instance_id)
            await pool.reclaim_orphaned_slots()

            free_count = pool._unassigned.qsize() + sum(q.qsize() for q in pool._scenario_free.values())
            in_use = sum(1 for s in pool._all_slots if s.in_use)
            assert free_count + in_use == pool._pool_size
            assert in_use == 0, f"expected no leaked slots after reclaim iteration {i}"

        assert pool._unassigned.qsize() >= 1
    finally:
        await _teardown_pool(pool, runtime_dir)


# ---------------------------------------------------------------------------
# Standalone script mode
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AWM Pool Stress Test")
    parser.add_argument("--concurrency", type=int, default=24)
    parser.add_argument("--rounds", type=int, default=50)
    parser.add_argument("--pool-size", type=int, default=12)
    parser.add_argument("--scenarios", type=int, default=0,
                        help="Number of random scenarios to add (0 = golden only)")
    args = parser.parse_args()

    # Need to import conftest properly when run as script
    import logging
    logging.basicConfig(level=logging.WARNING)

    async def main():
        scenarios = pick_golden()
        if args.scenarios > 0:
            extra = pick_random_scenarios(args.scenarios)
            # Warm up extra scenarios
            warmup_dir = os.path.join(_RUNTIME, "script_warmup")
            pool = await _create_pool(warmup_dir, pool_size=2)
            try:
                for sc in extra:
                    try:
                        slot = await asyncio.wait_for(
                            pool.acquire(sc, f"warmup_{sc}"), timeout=60
                        )
                        tools = await _get_tools_for_slot(slot)
                        EXPECTED_TOOLS[sc] = tools
                        await pool.release(slot)
                        scenarios.append(sc)
                    except Exception as e:
                        print(f"Skip {sc}: {e}")
            finally:
                await _teardown_pool(pool, warmup_dir)

        runtime_dir = os.path.join(_RUNTIME, f"script_{args.concurrency}x{args.rounds}")
        pool = await _create_pool(runtime_dir, pool_size=args.pool_size)
        try:
            print(f"\nStress test: {args.concurrency} workers × {args.rounds} rounds, "
                  f"pool_size={args.pool_size}, scenarios={len(scenarios)}")
            t0 = time.time()

            tasks = [
                _worker(i, args.rounds, pool, scenarios, EXPECTED_TOOLS)
                for i in range(args.concurrency)
            ]
            results = await asyncio.gather(*tasks)

            elapsed = time.time() - t0
            print(f"\nElapsed: {elapsed:.1f}s")
            _check_results(results, pool)
            print("\nSTRESS TEST PASSED")
        finally:
            await _teardown_pool(pool, runtime_dir)

    asyncio.run(main())
