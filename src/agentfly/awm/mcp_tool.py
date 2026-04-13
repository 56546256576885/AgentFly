"""AWM MCP Tool.

Provides ``list_tools`` and ``call_tool`` meta-tools that talk to per-slot
MCP servers via JSON-RPC (Streamable HTTP Transport).

Implements paper Appendix B.2 step-level format validation:
- Rule 2: tool name must be in available_tool_names (no hallucination)
- Rule 3: arguments must be valid JSON
- Rule 6: MCP server error → env_error (early terminate, reward=0)

Replaces the old ``AWMApiTool`` which used direct REST calls.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional
from uuid import uuid4

from verl.tools.base_tool import BaseTool
from verl.tools.schemas import OpenAIFunctionToolSchema, ToolResponse
from verl.utils.rollout_trace import rollout_trace_op

from .server_pool import _mcp_call_tool, _mcp_tools_list

logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("VERL_LOGGING_LEVEL", "WARN"))


class AWMMCPTool(BaseTool):
    """MCP-based meta-tool for AWM environments.

    Supports two tool names:
    - ``list_tools``: Returns a compact summary of available API tools.
    - ``call_tool``: Calls a named MCP tool with arguments.
    """

    _RECOVERABLE_PATTERNS = [
        # JSON Schema validation (MCP input validation)
        "is a required property",
        "is not of type",
        "is not valid under any of the given schemas",
        "does not match",
        "is too short",
        "is too long",
        "is less than the minimum",
        "is greater than the maximum",
        "additional properties are not allowed",
        # DB constraint errors (from global exception handler)
        "integrityerror",
        "unique constraint failed",
        "not null constraint failed",
        "foreign key constraint failed",
        "check constraint failed",
    ]

    def __init__(self, config: dict, tool_schema: OpenAIFunctionToolSchema):
        super().__init__(config, tool_schema)
        self._instance_dict: dict[str, dict[str, Any]] = {}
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

        slot = interaction_ref.get("server_slot")
        scenario = interaction_ref.get("scenario", "")

        metrics: dict[str, Any] = {"tool_name": self.name}

        # Expose runtime verifier inputs to custom reward function via agent_data.
        agent_data = kwargs.get("agent_data")
        if agent_data is not None:
            for key in [
                "scenario", "task_idx", "task", "verifier_code",
                "initial_db_path", "final_db_path", "final_answer",
                "initial_db_artifact",
            ]:
                if key in interaction_ref:
                    agent_data.extra_fields[key] = interaction_ref[key]
            agent_data.extra_fields["validation_error_count"] = interaction_ref.get("total_validation_errors", 0)

        if self.name == "list_tools":
            return await self._handle_list_tools(interaction_ref, slot, scenario, metrics)
        elif self.name == "call_tool":
            return await self._handle_call_tool(interaction_ref, slot, parameters, metrics)
        else:
            return ToolResponse(text=f"Unknown tool name: {self.name}"), None, metrics

    def _record_tool_call(self, interaction_ref: dict, entry: dict) -> None:
        """Append a tool call record to the interaction's tool_call_history."""
        history = interaction_ref.get("tool_call_history")
        if history is not None:
            history.append(entry)

    async def _handle_list_tools(
        self,
        interaction_ref: dict,
        slot: Any,
        scenario: str,
        metrics: dict,
    ) -> tuple[ToolResponse, float | None, dict]:
        """Return cached compact tool list for the scenario."""
        # Try to get cached tools text from the pool manager
        pool = interaction_ref.get("pool_manager")
        if pool is not None:
            tools_text = pool.get_tools_text(scenario)
            if tools_text:
                metrics["source"] = "cache"
                metrics["tools_text_len"] = len(tools_text)
                # Cache available tool names for rule 2 validation
                available = interaction_ref.get("available_tool_names")
                if available is not None and not available:
                    # Parse tool names from cached tools text
                    self._extract_tool_names(tools_text, interaction_ref)
                self._record_tool_call(interaction_ref, {"name": "list_tools", "success": True})
                return ToolResponse(text=tools_text), None, metrics

        # Fallback: query MCP server directly
        if slot is None:
            self._record_tool_call(interaction_ref, {"name": "list_tools", "success": False})
            return ToolResponse(text="Error: no server slot available"), None, metrics

        try:
            session_id = slot.mcp_session_id or ""
            tools = await _mcp_tools_list(slot.base_url, session_id, timeout=self.timeout)
            from .server_pool import _compact_render_tools
            tools_text = _compact_render_tools(tools)
            metrics["source"] = "live"
            metrics["tools_count"] = len(tools)
            metrics["tools_text_len"] = len(tools_text)
            # Cache available tool names for rule 2 validation
            available = interaction_ref.get("available_tool_names")
            if available is not None:
                for t in tools:
                    if isinstance(t, dict) and t.get("name"):
                        name = t["name"]
                        # Add with mcp_tool_ prefix to match rendered format
                        mcp_name = f"mcp_tool_{name}" if not name.startswith("mcp_tool_") else name
                        available.add(mcp_name)
            self._record_tool_call(interaction_ref, {"name": "list_tools", "success": True})
            return ToolResponse(text=tools_text), None, metrics
        except Exception as e:
            logger.warning(f"list_tools failed: {e}")
            self._record_tool_call(interaction_ref, {"name": "list_tools", "success": False})
            return ToolResponse(text=f"Error listing tools: {e}"), None, metrics

    def _extract_tool_names(self, tools_text: str, interaction_ref: dict) -> None:
        """Extract tool names from paper-format tools text into available_tool_names."""
        available = interaction_ref.get("available_tool_names")
        if available is None:
            return
        # Paper format: "N. mcp_tool_name" lines
        for line in tools_text.split("\n"):
            line = line.strip()
            match = re.match(r'^\d+\.\s+(\S+)', line)
            if match:
                name = match.group(1)
                available.add(name)

    async def _handle_call_tool(
        self,
        interaction_ref: dict,
        slot: Any,
        parameters: dict[str, Any],
        metrics: dict,
    ) -> tuple[ToolResponse, float | None, dict]:
        """Call an MCP tool on the slot's server."""
        tool_name = str(parameters.get("tool_name", "")).strip()
        arguments = parameters.get("arguments", {})

        # Rule 3: arguments must be valid JSON
        if not isinstance(arguments, dict):
            try:
                arguments = json.loads(str(arguments))
            except Exception:
                # Rule 3 violation: invalid JSON arguments → format_error, force terminate
                self._record_tool_call(interaction_ref, {
                    "name": "call_tool",
                    "called_tool": tool_name,
                    "success": False,
                    "violation": "invalid_json_arguments",
                })
                metrics["called_tool"] = tool_name
                metrics["force_terminate"] = True
                metrics["violation"] = "invalid_json_arguments"
                return (
                    ToolResponse(text="Error: arguments must be a valid JSON object."),
                    None,
                    metrics,
                )

        metrics["called_tool"] = tool_name

        if not tool_name:
            self._record_tool_call(interaction_ref, {
                "name": "call_tool", "called_tool": "", "success": False,
            })
            return ToolResponse(text="Error: tool_name is required"), None, metrics

        # Rule 2: tool name must be in available_tool_names (no hallucination)
        available = interaction_ref.get("available_tool_names")
        if available and tool_name not in available:
            self._record_tool_call(interaction_ref, {
                "name": "call_tool",
                "called_tool": tool_name,
                "success": False,
                "violation": "hallucinated_tool",
            })
            metrics["force_terminate"] = True
            metrics["violation"] = "hallucinated_tool"
            return (
                ToolResponse(text=f"Error: tool '{tool_name}' is not a valid tool. "
                             f"Available tools: {sorted(available)}"),
                None,
                metrics,
            )

        if slot is None:
            self._record_tool_call(interaction_ref, {
                "name": "call_tool", "called_tool": tool_name, "success": False,
            })
            return ToolResponse(text="Error: no server slot available"), None, metrics

        try:
            session_id = slot.mcp_session_id or ""
            # Strip mcp_tool_ prefix before calling MCP server (per paper agent.py:145-146)
            mcp_tool_name = tool_name
            if mcp_tool_name.startswith("mcp_tool_"):
                mcp_tool_name = mcp_tool_name[len("mcp_tool_"):]
            result = await _mcp_call_tool(
                base_url=slot.base_url,
                session_id=session_id,
                tool_name=mcp_tool_name,
                arguments=arguments,
                timeout=self.timeout,
            )
            # Format result
            if isinstance(result, dict):
                content = result.get("content", [])
                if isinstance(content, list) and content:
                    # Extract text from MCP content blocks
                    texts = []
                    for block in content:
                        if isinstance(block, dict) and block.get("text"):
                            texts.append(block["text"])
                    if texts:
                        response_text = "\n".join(texts)
                    else:
                        response_text = json.dumps(result, ensure_ascii=False)
                else:
                    response_text = json.dumps(result, ensure_ascii=False)

                is_error = result.get("isError", False)
                metrics["is_error"] = is_error

                if is_error:
                    if self._is_recoverable_error(response_text):
                        # Input validation / DB constraint = agent's fault, don't truncate
                        self._record_tool_call(interaction_ref, {
                            "name": "call_tool",
                            "called_tool": tool_name,
                            "success": False,
                            "is_validation_error": True,
                        })
                        metrics["is_validation_error"] = True

                        consecutive = interaction_ref.get("consecutive_validation_errors", 0) + 1
                        total = interaction_ref.get("total_validation_errors", 0) + 1
                        interaction_ref["consecutive_validation_errors"] = consecutive
                        interaction_ref["total_validation_errors"] = total

                        # Consecutive 5 or total 10 → force_terminate
                        if consecutive >= 5 or total >= 10:
                            metrics["force_terminate"] = True
                            metrics["is_server_error"] = True
                            self._record_tool_call(interaction_ref, {
                                "name": "call_tool", "called_tool": tool_name,
                                "success": False, "is_server_error": True,
                            })

                        return ToolResponse(text=response_text), None, metrics
                    else:
                        # True server error → preserve original logic
                        self._record_tool_call(interaction_ref, {
                            "name": "call_tool",
                            "called_tool": tool_name,
                            "success": False,
                            "is_server_error": True,
                        })
                        metrics["force_terminate"] = True
                        metrics["is_server_error"] = True
                        return ToolResponse(text=response_text), None, metrics
            else:
                response_text = str(result)

            self._record_tool_call(interaction_ref, {
                "name": "call_tool", "called_tool": tool_name, "success": True,
            })
            interaction_ref["consecutive_validation_errors"] = 0
            return ToolResponse(text=response_text), None, metrics
        except Exception as e:
            logger.warning(f"call_tool '{tool_name}' failed: {e}")
            self._record_tool_call(interaction_ref, {
                "name": "call_tool", "called_tool": tool_name, "success": False,
            })
            return ToolResponse(text=f"Error calling tool '{tool_name}': {e}"), None, metrics

    def _is_recoverable_error(self, error_text: str) -> bool:
        """Detect recoverable errors (agent mistakes, not server crashes)."""
        text_lower = error_text.lower()
        return any(p in text_lower for p in self._RECOVERABLE_PATTERNS)

    async def release(self, instance_id: str, **kwargs) -> None:
        self._instance_dict.pop(instance_id, None)
