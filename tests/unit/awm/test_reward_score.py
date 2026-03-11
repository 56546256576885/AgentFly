from __future__ import annotations

import json
from pathlib import Path

from agentfly.awm.reward_score import compute_score


def test_format_violation_returns_negative_reward():
    out = compute_score(
        data_source="awm_agent",
        solution_str="",
        ground_truth="",
        extra_info={"format_violation": True},
    )
    assert out["score"] == -1.0
    assert out["label"] == "format_violation"
    assert out["reward_format_violation"] == 1.0


def test_no_judge_fallback_returns_zero(tmp_path: Path):
    """Without judge endpoint, score should be 0 regardless of verifier output."""
    initial_db = tmp_path / "initial.db"
    final_db = tmp_path / "final.db"
    initial_db.write_bytes(b"x")
    final_db.write_bytes(b"y")

    # Verifier returns DB state diff (no 'result' field — by AWM paper design)
    verifier_code = (
        "def verify_task(initial_db_path, final_db_path):\n"
        "    return {'initial_state': 'x', 'final_state': 'y', 'diff': 'changed'}\n"
    )

    out = compute_score(
        data_source="awm_agent",
        solution_str="FINAL_ANSWER: done",
        ground_truth="task",
        extra_info={
            "verifier_code": verifier_code,
            "initial_db_path": str(initial_db),
            "final_db_path": str(final_db),
            "task": "demo",
        },
    )
    # Without judge, we can't determine task completion → score=0
    assert out["score"] == 0.0
    assert out["label"] == "no_judge_fallback"
    assert out["reward_fallback_used"] == 1.0
    assert out["verifier_error"] is False


def test_online_judge_completed(monkeypatch):
    """Judge classifies as Completed → score=1.0."""
    verifier_code = (
        "def verify_task(initial_db_path, final_db_path):\n"
        "    return {'initial_state': 'empty', 'final_state': 'has_data'}\n"
    )

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps({
                        "classification": "Completed",
                        "reasoning": "Task completed successfully",
                    })}}
                ]
            }

    def _mock_post(*args, **kwargs):
        return _Resp()

    monkeypatch.setattr("agentfly.awm.reward_score.requests.post", _mock_post)

    out = compute_score(
        data_source="awm_agent",
        solution_str="FINAL_ANSWER: done",
        ground_truth="task",
        extra_info={
            "verifier_code": verifier_code,
            "task": "demo",
            "verifier_reasoning": "Check DB state",
            "verifier_success_criteria": "Data inserted",
            "verifier_failure_criteria": "No data",
        },
        judge_endpoint="http://judge/v1",
        judge_model="judge-model",
        judge_api_key="EMPTY",
    )
    assert out["score"] == 1.0
    assert out["label"] == "completed"
    assert out["judge_classification"] == "Completed"


def test_online_judge_partial(monkeypatch):
    """Judge classifies as Partially Completed → score=0.1."""
    verifier_code = (
        "def verify_task(initial_db_path, final_db_path):\n"
        "    return {'diff': 'partial changes'}\n"
    )

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps({
                        "classification": "Partially Completed",
                        "reasoning": "Only some steps done",
                    })}}
                ]
            }

    def _mock_post(*args, **kwargs):
        return _Resp()

    monkeypatch.setattr("agentfly.awm.reward_score.requests.post", _mock_post)

    out = compute_score(
        data_source="awm_agent",
        solution_str="FINAL_ANSWER: done",
        ground_truth="task",
        extra_info={
            "verifier_code": verifier_code,
            "task": "demo",
        },
        judge_endpoint="http://judge/v1",
        judge_model="judge-model",
    )
    assert out["score"] == 0.1
    assert out["label"] == "partially_completed"


def test_verifier_error_still_calls_judge(monkeypatch):
    """Even if verifier code fails, judge should still be called."""

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps({
                        "classification": "Agent Error",
                        "reasoning": "Verifier failed, agent likely wrong",
                    })}}
                ]
            }

    def _mock_post(*args, **kwargs):
        return _Resp()

    monkeypatch.setattr("agentfly.awm.reward_score.requests.post", _mock_post)

    out = compute_score(
        data_source="awm_agent",
        solution_str="FINAL_ANSWER: done",
        ground_truth="task",
        extra_info={
            "verifier_code": "invalid python code !!!",
            "task": "demo",
        },
        judge_endpoint="http://judge/v1",
        judge_model="judge-model",
    )
    assert out["score"] == 0.0
    assert out["label"] == "agent_error"
    assert out["verifier_error"] is True
