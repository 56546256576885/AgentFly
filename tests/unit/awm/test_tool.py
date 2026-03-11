from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("verl")

from agentfly.awm.tool import AWMApiTool
from verl.tools.schemas import OpenAIFunctionToolSchema


def _schema() -> OpenAIFunctionToolSchema:
    return OpenAIFunctionToolSchema.model_validate(
        {
            "type": "function",
            "function": {
                "name": "awm_api_call",
                "description": "call api",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "endpoint": {"type": "string", "description": "path"},
                        "method": {"type": "string", "description": "verb"},
                    },
                    "required": ["endpoint", "method"],
                },
            },
        }
    )


def test_tool_exec_sets_runtime_fields(monkeypatch):
    class _Resp:
        status_code = 200
        text = "ok"

        def json(self):
            return {"ok": True}

    monkeypatch.setattr("agentfly.awm.tool.requests.request", lambda **kwargs: _Resp())

    tool = AWMApiTool({"base_url": "http://127.0.0.1:8001", "timeout": 10}, _schema())

    interaction_ref = {
        "scenario": "demo",
        "task_idx": 0,
        "task": "do something",
        "verifier_code": "def verify_task_completion(*args, **kwargs): return {'result': 'complete'}",
        "initial_db_path": "/tmp/init.db",
        "final_db_path": "/tmp/final.db",
        "final_answer": "done",
    }

    instance_id, _ = asyncio.run(tool.create(interaction_instance=interaction_ref))
    agent_data = SimpleNamespace(extra_fields={})
    tool_resp, tool_reward, metrics = asyncio.run(
        tool.execute(
            instance_id,
            parameters={"endpoint": "/api/ping", "method": "GET"},
            agent_data=agent_data,
        )
    )

    assert json.loads(tool_resp.text)["ok"] is True
    assert tool_reward is None
    assert metrics["error"] is False
    assert agent_data.extra_fields["scenario"] == "demo"
    assert agent_data.extra_fields["final_answer"] == "done"
