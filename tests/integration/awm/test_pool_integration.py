"""P1: Core regression — tool isolation, identity, ephemeral port.

Directly reproduces the original 46% agent_error bug and proves the fix works.
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest

from _helpers import (
    EXPECTED_TOOLS,
    RUNTIME_DIR_BASE,
    _create_pool,
    _get_tools_for_slot,
    _teardown_pool,
    pick_golden,
)
from agentfly.awm.server_pool import _mcp_tools_list


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_RUNTIME = os.path.join(RUNTIME_DIR_BASE, "pool_integration")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_sequential_different_scenarios():
    """Sequential acquire of 2 different scenarios — each gets correct tools."""
    asyncio.run(_test_sequential_different_scenarios())


async def _test_sequential_different_scenarios():
    scenarios = pick_golden(2)
    pool = await _create_pool(_RUNTIME, pool_size=2)
    try:
        for sc in scenarios:
            slot = await pool.acquire(sc, f"seq_{sc}")
            try:
                actual = await _get_tools_for_slot(slot)
                expected = EXPECTED_TOOLS[sc]
                assert actual == expected, (
                    f"Tool mismatch for {sc}: got {actual}, expected {expected}"
                )
            finally:
                await pool.release(slot)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_concurrent_multi_scenario_tool_isolation():
    """CRITICAL: concurrent acquire of 4 different scenarios — each gets correct tools."""
    asyncio.run(_test_concurrent_multi_scenario_tool_isolation())


async def _test_concurrent_multi_scenario_tool_isolation():
    scenarios = pick_golden(4)
    pool = await _create_pool(_RUNTIME, pool_size=4)
    try:
        async def _acquire_and_verify(sc):
            slot = await pool.acquire(sc, f"iso_{sc}")
            try:
                identity = await pool._get_identity(slot)
                actual = await _get_tools_for_slot(slot)
                return sc, identity, actual
            finally:
                await pool.release(slot)

        results = await asyncio.gather(
            *[_acquire_and_verify(sc) for sc in scenarios]
        )

        for sc, identity, actual in results:
            assert identity["scenario_id"] == sc, (
                f"Identity scenario mismatch: {identity['scenario_id']} != {sc}"
            )
            assert identity["run_id"] == pool._run_id
            expected = EXPECTED_TOOLS[sc]
            assert actual == expected, (
                f"Tool mismatch for {sc}: got {actual}, expected {expected}"
            )

        assert pool._metrics["identity_mismatch_count"] == 0
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_identity_endpoint_correctness():
    """/_identity returns correct scenario_id, toolset_hash, run_id."""
    asyncio.run(_test_identity_endpoint_correctness())


async def _test_identity_endpoint_correctness():
    scenarios = pick_golden(2)
    pool = await _create_pool(_RUNTIME, pool_size=2, run_id="test_identity_run")
    try:
        for sc in scenarios:
            slot = await pool.acquire(sc, f"ident_{sc}")
            try:
                identity = await pool._get_identity(slot)
                info = pool._get_scenario_info(sc)
                assert identity["scenario_id"] == sc
                assert identity["toolset_hash"] == info.toolset_hash
                assert identity["run_id"] == "test_identity_run"
            finally:
                await pool.release(slot)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_ephemeral_port_no_conflicts():
    """Concurrent 4 slots all get different ephemeral ports."""
    asyncio.run(_test_ephemeral_port_no_conflicts())


async def _test_ephemeral_port_no_conflicts():
    scenarios = pick_golden(4)
    pool = await _create_pool(_RUNTIME, pool_size=4)
    slots = []
    try:
        for sc in scenarios:
            slot = await pool.acquire(sc, f"port_{sc}")
            slots.append(slot)

        ports = [s.port for s in slots]
        assert len(set(ports)) == len(ports), f"Port collision: {ports}"
        for p in ports:
            assert p > 1024, f"Port {p} is too low"

        print(f"Ports: {ports}")
    finally:
        for slot in slots:
            try:
                await pool.release(slot)
            except Exception:
                pass
        await _teardown_pool(pool, _RUNTIME)


def test_slot_reuse_same_scenario():
    """Release then re-acquire same scenario — semantically correct."""
    asyncio.run(_test_slot_reuse_same_scenario())


async def _test_slot_reuse_same_scenario():
    sc = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=1)
    try:
        # First acquire
        slot1 = await pool.acquire(sc, "reuse_1")
        tools1 = await _get_tools_for_slot(slot1)
        identity1 = await pool._get_identity(slot1)
        await pool.release(slot1)

        # Second acquire — same scenario
        slot2 = await pool.acquire(sc, "reuse_2")
        tools2 = await _get_tools_for_slot(slot2)
        identity2 = await pool._get_identity(slot2)

        # Semantic correctness
        assert tools2 == EXPECTED_TOOLS[sc]
        assert identity2["scenario_id"] == sc
        # DB should have been reset
        assert slot2.reset_count >= 1

        await pool.release(slot2)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_concurrent_same_scenario_multiple_instances():
    """Same scenario acquired 2-3 times concurrently — each correct and DB independent."""
    asyncio.run(_test_concurrent_same_scenario_multiple_instances())


async def _test_concurrent_same_scenario_multiple_instances():
    sc = pick_golden(1)[0]
    pool = await _create_pool(_RUNTIME, pool_size=3)
    try:
        # Acquire 3 slots for same scenario
        slots = []
        for i in range(3):
            slot = await pool.acquire(sc, f"multi_{i}")
            slots.append(slot)

        # Each should have correct identity
        db_paths = set()
        for slot in slots:
            identity = await pool._get_identity(slot)
            assert identity["scenario_id"] == sc
            actual = await _get_tools_for_slot(slot)
            assert actual == EXPECTED_TOOLS[sc]
            db_paths.add(slot.instance_db_path)

        # Instance DB paths should all be different
        assert len(db_paths) == 3, f"DB paths not unique: {db_paths}"

        for slot in slots:
            await pool.release(slot)
        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)


def test_preflight_actually_checks_tools():
    """_preflight_check runs list_tools and caches tool_names."""
    asyncio.run(_test_preflight_actually_checks_tools())


async def _test_preflight_actually_checks_tools():
    pool = await _create_pool(_RUNTIME, pool_size=2)
    try:
        # Run preflight with 2 scenarios (serial to avoid needing more slots)
        await pool._preflight_check(num_scenarios=2, concurrent=False)

        # Check that at least 2 scenarios have cached tools
        cached_count = sum(
            1 for info in pool._scenario_registry.values()
            if info.tool_names
        )
        assert cached_count >= 2, f"Expected >=2 scenarios with cached tools, got {cached_count}"

        # Each cached scenario should have non-empty tool_names matching EXPECTED_TOOLS
        for sc, info in pool._scenario_registry.items():
            if info.tool_names and sc in EXPECTED_TOOLS:
                assert info.tool_names == EXPECTED_TOOLS[sc], (
                    f"Cached tools mismatch for {sc}"
                )

        print(f"Metrics: {pool.get_metrics()}")
    finally:
        await _teardown_pool(pool, _RUNTIME)
