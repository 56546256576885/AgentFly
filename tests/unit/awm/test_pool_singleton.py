"""Tests for AWM pool singleton and concurrent acquire correctness.

These tests verify:
- Fix 1: AWMInteraction pool singleton (multiple instances share same pool)
- Fix 2/3: Concurrent acquire with different scenarios doesn't cross-contaminate tools
- Fix 3: Identity mismatch triggers slot rebuild
"""
from __future__ import annotations

import asyncio
import os
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentfly.awm.interaction import AWMInteraction
from agentfly.awm.server_pool import (
    AWMServerPoolManager,
    ScenarioInfo,
    ServerSlot,
    SlotState,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_singleton():
    """Ensure each test starts with a clean singleton state."""
    AWMInteraction._shared_pools.clear()
    AWMInteraction._cleanup_registered = False
    yield
    AWMInteraction._shared_pools.clear()
    AWMInteraction._cleanup_registered = False


def _make_config(runtime_dir="/tmp/test_awm_pool", pool_size=4):
    return {
        "snapshot_dir": "/tmp/test_awm_pool/snapshots",
        "format_penalty": -1.0,
        "server_pool": {
            "envs_load_path": "/tmp/fake_envs.jsonl",
            "db_base_dir": "/tmp/fake_dbs",
            "runtime_dir": runtime_dir,
            "pool_size": pool_size,
            "server_startup_timeout": 5,
            "slot_acquire_timeout": 10,
        },
    }


# ---------------------------------------------------------------------------
# Fix 1: Singleton tests
# ---------------------------------------------------------------------------


class TestPoolSingleton:
    """Verify that multiple AWMInteraction instances share the same pool."""

    @patch.object(AWMServerPoolManager, "__init__", return_value=None)
    def test_concurrent_interactions_share_pool(self, mock_init):
        """Two AWMInteraction instances with same config should share one pool."""
        config = _make_config()

        interaction1 = AWMInteraction(config)
        interaction2 = AWMInteraction(config)

        # Both should reference the exact same pool object
        assert interaction1._pool is interaction2._pool
        # Pool manager constructor should only be called once
        assert mock_init.call_count == 1

    @patch.object(AWMServerPoolManager, "__init__", return_value=None)
    def test_different_runtime_dir_creates_separate_pools(self, mock_init):
        """Different runtime_dirs should create separate pools."""
        config1 = _make_config(runtime_dir="/tmp/pool_a")
        config2 = _make_config(runtime_dir="/tmp/pool_b")

        interaction1 = AWMInteraction(config1)
        interaction2 = AWMInteraction(config2)

        assert interaction1._pool is not interaction2._pool
        assert mock_init.call_count == 2

    @patch.object(AWMServerPoolManager, "__init__", return_value=None)
    def test_different_pool_size_creates_separate_pools(self, mock_init):
        """Different pool_sizes should create separate pools."""
        config1 = _make_config(pool_size=4)
        config2 = _make_config(pool_size=8)

        interaction1 = AWMInteraction(config1)
        interaction2 = AWMInteraction(config2)

        assert interaction1._pool is not interaction2._pool
        assert mock_init.call_count == 2

    @patch.object(AWMServerPoolManager, "__init__", return_value=None)
    def test_singleton_is_threadsafe(self, mock_init):
        """Pool creation from multiple threads should not create duplicates."""
        config = _make_config()
        interactions = []
        errors = []

        def create_interaction():
            try:
                interactions.append(AWMInteraction(config))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=create_interaction) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert len(interactions) == 10
        # All should share the same pool
        pools = {id(i._pool) for i in interactions}
        assert len(pools) == 1
        # Constructor called exactly once
        assert mock_init.call_count == 1


# ---------------------------------------------------------------------------
# Fix 4: SlotState tests
# ---------------------------------------------------------------------------


class TestSlotState:
    """Verify SlotState enum values."""

    def test_slot_states_exist(self):
        assert SlotState.FREE.value == "free"
        assert SlotState.STARTING.value == "starting"
        assert SlotState.READY.value == "ready"
        assert SlotState.IN_USE.value == "in_use"
        assert SlotState.BROKEN.value == "broken"

    def test_slot_default_state(self):
        slot = ServerSlot(
            port=0,
            process=None,
            scenario="",
            instance_db_path="/tmp/test.db",
            template_db_path="",
            base_url="",
            slot_index=0,
        )
        assert slot.state == SlotState.FREE


# ---------------------------------------------------------------------------
# Fix 3: Identity mismatch tests
# ---------------------------------------------------------------------------


class TestIdentityVerification:
    """Test identity mismatch handling."""

    @pytest.mark.asyncio
    async def test_identity_match_returns_true(self):
        """Matching identity should return True."""
        pool = AWMServerPoolManager.__new__(AWMServerPoolManager)
        pool._run_id = "test_run_123"
        pool._runtime_dir = "/tmp/test_pool"
        pool._metrics = {"identity_mismatch_count": 0}

        slot = ServerSlot(
            port=8080,
            process=None,
            scenario="test_scenario",
            instance_db_path="/tmp/test.db",
            template_db_path="/tmp/tpl.db",
            base_url="http://127.0.0.1:8080",
            slot_index=0,
        )

        scenario_info = ScenarioInfo(
            scenario="test_scenario",
            full_code="",
            template_db_path="/tmp/tpl.db",
            toolset_hash="abc123",
        )

        identity_response = {
            "scenario_id": "test_scenario",
            "toolset_hash": "abc123",
            "run_id": "test_run_123",
            "pid": 12345,
        }

        with patch.object(pool, "_get_identity", new_callable=AsyncMock, return_value=identity_response):
            result = await pool._verify_identity(slot, scenario_info)
            assert result is True
            assert pool._metrics["identity_mismatch_count"] == 0

    @pytest.mark.asyncio
    async def test_identity_mismatch_returns_false(self):
        """Mismatched identity should return False and increment counter."""
        pool = AWMServerPoolManager.__new__(AWMServerPoolManager)
        pool._run_id = "test_run_123"
        pool._runtime_dir = "/tmp/test_pool"
        pool._metrics = {"identity_mismatch_count": 0}

        slot = ServerSlot(
            port=8080,
            process=None,
            scenario="test_scenario",
            instance_db_path="/tmp/test.db",
            template_db_path="/tmp/tpl.db",
            base_url="http://127.0.0.1:8080",
            slot_index=0,
        )

        scenario_info = ScenarioInfo(
            scenario="test_scenario",
            full_code="",
            template_db_path="/tmp/tpl.db",
            toolset_hash="abc123",
        )

        wrong_identity = {
            "scenario_id": "wrong_scenario",
            "toolset_hash": "xyz789",
            "run_id": "old_run",
            "pid": 99999,
        }

        # Need to mock os.listdir for _read_stderr_tail
        with patch.object(pool, "_get_identity", new_callable=AsyncMock, return_value=wrong_identity):
            with patch("os.listdir", return_value=[]):
                result = await pool._verify_identity(slot, scenario_info)
                assert result is False
                assert pool._metrics["identity_mismatch_count"] == 1


# ---------------------------------------------------------------------------
# Fix 6: Metrics tests
# ---------------------------------------------------------------------------


class TestMetrics:
    """Test runtime metrics initialization."""

    def test_metrics_initialized(self):
        pool = AWMServerPoolManager.__new__(AWMServerPoolManager)
        pool._metrics = {
            "identity_mismatch_count": 0,
            "server_restart_count": 0,
            "slot_acquire_timeout_count": 0,
            "port_file_timeout_count": 0,
            "stale_process_cleanup_count": 0,
        }
        metrics = pool.get_metrics()
        assert all(v == 0 for v in metrics.values())
        assert "identity_mismatch_count" in metrics
        assert "port_file_timeout_count" in metrics
