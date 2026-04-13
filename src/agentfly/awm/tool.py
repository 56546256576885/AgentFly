from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional
from uuid import uuid4

import requests

from verl.tools.base_tool import BaseTool
from verl.tools.schemas import OpenAIFunctionToolSchema, ToolResponse
from verl.utils.rollout_trace import rollout_trace_op

logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("VERL_LOGGING_LEVEL", "WARN"))


class AWMApiTool(BaseTool):
    """Generic HTTP tool for AWM API environments."""

    def __init__(self, config: dict, tool_schema: OpenAIFunctionToolSchema):
        super().__init__(config, tool_schema)
        self._instance_dict: dict[str, dict[str, Any]] = {}
        self.default_base_url = config.get("base_url", "http://127.0.0.1:8001")
        self.timeout = float(config.get("timeout", 30))

    async def create(
        self, instance_id: Optional[str] = None, **kwargs
    ) -> tuple[str, ToolResponse]:
        if instance_id is None:
            instance_id = str(uuid4())

        self._instance_dict[instance_id] = {
            "interaction_ref": kwargs.get("interaction_instance", {}),
        }
        return instance_id, ToolResponse()

    @rollout_trace_op
    async def execute(
        self, instance_id: str, parameters: dict[str, Any], **kwargs
    ) -> tuple[ToolResponse, float | None, dict]:
        inst = self._instance_dict.get(instance_id, {})
        interaction_ref = inst.get("interaction_ref", {})

        base_url = interaction_ref.get("base_url", self.default_base_url).rstrip("/")
        endpoint = str(parameters.get("endpoint", "")).strip()
        method = str(parameters.get("method", "GET")).upper().strip()
        query = parameters.get("query") or {}
        body = parameters.get("body") or {}
        headers = parameters.get("headers") or {}

        if not endpoint.startswith("/"):
            endpoint = "/" + endpoint

        url = f"{base_url}{endpoint}"

        response_text = ""
        status_code = 0
        error = False
        error_msg = ""

        try:
            resp = requests.request(
                method=method,
                url=url,
                params=query if isinstance(query, dict) else None,
                json=body if isinstance(body, dict) and body else None,
                headers=headers if isinstance(headers, dict) else None,
                timeout=self.timeout,
            )
            status_code = int(resp.status_code)
            try:
                response_text = json.dumps(resp.json(), ensure_ascii=False)
            except Exception:
                response_text = resp.text
            if status_code >= 400:
                error = True
        except Exception as e:
            error = True
            error_msg = str(e)
            response_text = f"HTTP tool execution error: {e}"

        agent_data = kwargs.get("agent_data")
        if agent_data is not None:
            # Expose runtime verifier inputs to custom reward function.
            for key in [
                "scenario",
                "task_idx",
                "task",
                "verifier_code",
                "initial_db_path",
                "final_db_path",
                "final_answer",
                "initial_db_artifact",
            ]:
                if key in interaction_ref:
                    agent_data.extra_fields[key] = interaction_ref.get(key)

        metrics = {
            "tool_name": self.name,
            "method": method,
            "endpoint": endpoint,
            "status_code": status_code,
            "error": error,
            "error_msg": error_msg,
        }
        # Return None so normal trajectories defer final reward to custom outcome scorer.
        return ToolResponse(text=response_text), None, metrics

    async def release(self, instance_id: str, **kwargs) -> None:
        self._instance_dict.pop(instance_id, None)
