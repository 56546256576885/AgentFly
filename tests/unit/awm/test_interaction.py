from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("verl")

from agentfly.awm.interaction import AWMInteraction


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

    should_terminate, _, reward, metrics = asyncio.run(
        interaction.generate_response(
            instance_id,
            messages=[{"role": "assistant", "content": "FINAL_ANSWER: done"}],
            no_tool_call=True,
        )
    )

    assert should_terminate is True
    assert reward is None
    assert metrics["reason"] == "normal_termination"
    assert metrics["final_answer"] == "done"
