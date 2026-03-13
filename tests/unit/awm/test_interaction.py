from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("verl")

from agentfly.awm.interaction import AWMInteraction


def _make_pool_interaction(tmp_path: Path):
    interaction = AWMInteraction({"snapshot_dir": str(tmp_path)})
    interaction._debug_logger.close()
    interaction._debug_logger = MagicMock()
    interaction._pool = MagicMock()
    interaction._pool._debug_logger = interaction._debug_logger
    interaction._pool.register_instance = MagicMock()
    interaction._pool.unregister_instance = MagicMock()
    interaction._pool.update_instance = MagicMock()
    return interaction


def test_no_tool_call_triggers_format_penalty(tmp_path: Path):
    db = tmp_path / "runtime.db"
    db.write_bytes(b"sqlite")

    interaction = AWMInteraction(
        {
            "base_url": "http://127.0.0.1:8001",
            "final_db_path": str(db),
            "snapshot_dir": str(tmp_path / "snapshots"),
            "format_penalty": -1.0,
        }
    )

    instance_id, _ = asyncio.run(
        interaction.start_interaction(
            scenario="demo", task_idx=0, task="demo task", verifier_code=""
        )
    )
    should_terminate, _, reward, metrics = asyncio.run(
        interaction.generate_response(
            instance_id,
            messages=[{"role": "assistant", "content": "I think done"}],
            no_tool_call=True,
        )
    )

    assert should_terminate is True
    assert reward == -1.0
    assert metrics["reason"] == "format_violation"


def test_final_answer_allows_normal_termination(tmp_path: Path):
    interaction = AWMInteraction({"snapshot_dir": str(tmp_path)})
    instance_id, _ = asyncio.run(
        interaction.start_interaction(
            scenario="demo", task_idx=0, task="demo task", verifier_code=""
        )
    )
    interaction._instance_dict[instance_id]["tool_call_history"] = [
        {"name": "list_tools", "success": True},
        {"name": "call_tool", "success": True},
    ]

    should_terminate, _, reward, metrics = asyncio.run(
        interaction.generate_response(
            instance_id,
            messages=[{"role": "assistant", "content": "done"}],
            no_tool_call=True,
        )
    )

    assert should_terminate is True
    assert reward is None
    assert metrics["reason"] == "normal_termination"
    assert metrics["final_answer"] == "done"


def test_finalize_interaction_preserves_instance_on_release_failure(tmp_path: Path):
    interaction = _make_pool_interaction(tmp_path)
    slot = MagicMock(slot_index=3, port=8123, template_db_path="/tmp/template.db")
    interaction._instance_dict["req"] = {
        "scenario": "demo",
        "task_idx": 1,
        "server_slot": slot,
        "release_attempts": 0,
    }
    interaction._pool.release = AsyncMock(side_effect=RuntimeError("release failed"))

    with pytest.raises(RuntimeError, match="release failed"):
        asyncio.run(interaction.finalize_interaction("req"))

    assert "req" in interaction._instance_dict
    assert interaction._instance_dict["req"]["server_slot"] is slot
    interaction._pool.unregister_instance.assert_not_called()


def test_finalize_interaction_removes_instance_after_successful_release(tmp_path: Path):
    interaction = _make_pool_interaction(tmp_path)
    slot = MagicMock(slot_index=2, port=9000, template_db_path="/tmp/template.db")
    interaction._instance_dict["req"] = {
        "scenario": "demo",
        "task_idx": 2,
        "server_slot": slot,
        "release_attempts": 0,
    }
    interaction._pool.release = AsyncMock(return_value=None)

    asyncio.run(interaction.finalize_interaction("req"))

    assert "req" not in interaction._instance_dict
    interaction._pool.unregister_instance.assert_called_once_with("req")


def test_on_terminate_clears_slot_after_successful_release(tmp_path: Path):
    interaction = _make_pool_interaction(tmp_path)
    slot = MagicMock(slot_index=4, port=7000, template_db_path="/tmp/template.db")
    interaction._pool.release = AsyncMock(return_value=None)
    interaction._instance_dict["req"] = {
        "scenario": "demo",
        "task_idx": 5,
        "server_slot": slot,
        "release_attempts": 0,
    }

    asyncio.run(interaction._on_terminate("req"))

    interaction._pool.release.assert_awaited_once()
    assert interaction._instance_dict["req"]["server_slot"] is None
