"""AWM Direct Interaction — OpenAI function calling mode.

Replaces MCP-based AWMInteraction for direct tool injection training.
Tools are injected via the tokenizer's `tools` parameter (per-scenario),
not via list_tools/call_tool meta-tools.

Key differences from AWMInteraction:
- No list_tools/call_tool requirement
- Initial message doesn't mention MCP protocol
- Trajectory rules only check for at least one successful tool call
- tool_schemas and routing_map come from parquet (via interaction_kwargs)
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Optional
from uuid import uuid4

from verl.interactions.base import BaseInteraction

from .debug_logging import AWMDebugRunLogger
from .server_pool import AWMServerPoolManager

logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("VERL_LOGGING_LEVEL", "WARN"))


class AWMDirectInteraction(BaseInteraction):
    """Multi-turn interaction for AWM with direct OpenAI tool injection.

    Each rollout acquires an isolated server slot from the pool.
    Tool schemas are injected by the tokenizer (not discovered via list_tools).
    """

    # Shared pool (same pattern as AWMInteraction)
    _shared_pools: dict[tuple, AWMServerPoolManager] = {}
    _pool_lock = threading.Lock()
    _cleanup_registered = False

    @classmethod
    def _shutdown_all_pools(cls, *args):
        for pool in cls._shared_pools.values():
            for slot in pool._all_slots:
                if slot.process and slot.process.poll() is None:
                    try:
                        os.killpg(os.getpgid(slot.process.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        pass
        deadline = time.time() + 5
        for pool in cls._shared_pools.values():
            for slot in pool._all_slots:
                if slot.process and slot.process.poll() is None:
                    remaining = max(0, deadline - time.time())
                    try:
                        slot.process.wait(timeout=remaining)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(slot.process.pid), signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass
        cls._shared_pools.clear()

    @staticmethod
    def _detect_worker_index() -> int | None:
        for k in ("WORKER_ID", "RAY_WORKER_ID", "WORLD_RANK", "RANK", "LOCAL_RANK"):
            v = os.environ.get(k)
            if v is not None and v.isdigit():
                return int(v)
        try:
            import ray
            ctx = ray.get_runtime_context()
            name = getattr(ctx, "get_actor_name", lambda: None)()
            if name and "agent_loop_worker_" in name:
                suffix = name.split("agent_loop_worker_")[1]
                return int(suffix.split("_")[0])
        except Exception:
            pass
        return None

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._instance_dict: dict[str, dict[str, Any]] = {}
        self.snapshot_dir = config.get("snapshot_dir", "/tmp/awm_runtime/snapshots")
        self.format_penalty = float(config.get("format_penalty", -1.0))
        self.normal_continue_message = config.get(
            "normal_continue_message",
            "Continue solving the task via tool calls. "
            "When fully done, output the answer or summary as plain text.",
        )

        # Server pool — singleton per (runtime_dir, pool_size)
        pool_config = config.get("server_pool", {})
        if pool_config:
            pool_config = dict(pool_config)
            worker_index = self._detect_worker_index()
            if worker_index is not None:
                rd = pool_config.get("runtime_dir")
                if rd:
                    pool_config["runtime_dir"] = os.path.join(rd, f"worker_{worker_index}")

            pool_key = (
                pool_config.get("runtime_dir", ""),
                int(pool_config.get("pool_size", 24)),
            )

            with AWMDirectInteraction._pool_lock:
                if pool_key not in AWMDirectInteraction._shared_pools:
                    pool_config["run_id"] = uuid4().hex[:12]
                    AWMDirectInteraction._shared_pools[pool_key] = AWMServerPoolManager(pool_config)
                    if not AWMDirectInteraction._cleanup_registered:
                        atexit.register(AWMDirectInteraction._shutdown_all_pools)
                        try:
                            if threading.current_thread() is threading.main_thread():
                                signal.signal(signal.SIGTERM, AWMDirectInteraction._shutdown_all_pools)
                        except Exception:
                            pass
                        AWMDirectInteraction._cleanup_registered = True
                self._pool = AWMDirectInteraction._shared_pools[pool_key]
                self._debug_logger = getattr(
                    self._pool, "_debug_logger",
                    AWMDebugRunLogger(f"fallback_{uuid4().hex[:8]}"),
                )
        else:
            self._pool = None
            self._debug_logger = AWMDebugRunLogger(f"standalone_{uuid4().hex[:8]}")

        self.base_url = config.get("base_url", "http://127.0.0.1:8001")
        self.final_db_path = config.get("final_db_path")

    async def start_interaction(
        self, instance_id: Optional[str] = None, **kwargs
    ) -> tuple[str, str]:
        if instance_id is None:
            instance_id = str(uuid4())

        os.makedirs(self.snapshot_dir, exist_ok=True)
        scenario = kwargs.get("scenario", "unknown_scenario")
        task_idx = int(kwargs.get("task_idx", -1))
        task = kwargs.get("task", "")
        verifier_code = kwargs.get("verifier_code", "")
        # routing_map comes from parquet via interaction_kwargs (may be JSON string)
        routing_map = kwargs.get("routing_map", {})
        if isinstance(routing_map, str):
            routing_map = json.loads(routing_map)

        inst: dict[str, Any] = {
            "interaction_type": "awm_direct",
            "scenario": scenario,
            "task_idx": task_idx,
            "task": task,
            "verifier_code": verifier_code,
            "routing_map": routing_map,
            "final_answer": None,
            "turn_count": 0,
            "terminated": False,
            "tool_call_history": [],
            "release_attempts": 0,
        }

        if self._pool is not None:
            self._pool.register_instance(
                instance_id, scenario=scenario, task_idx=task_idx,
            )
            slot = await self._pool.acquire(scenario, instance_id)
            inst["server_slot"] = slot
            inst["pool_manager"] = self._pool
            inst["base_url"] = slot.base_url
            inst["template_db_path"] = slot.template_db_path
            inst["instance_db_path"] = slot.instance_db_path
            inst["initial_db_path"] = slot.template_db_path
            inst["final_db_path"] = None
            self._pool.update_instance(
                instance_id,
                slot_index=slot.slot_index,
                port=slot.port,
                owner_instance_id=instance_id,
            )
        else:
            inst["server_slot"] = None
            inst["base_url"] = self.base_url
            initial_db_path = None
            if self.final_db_path and os.path.exists(self.final_db_path):
                initial_db_path = os.path.join(
                    self.snapshot_dir, f"{scenario}_{task_idx}_{instance_id}.initial.db",
                )
                shutil.copy2(self.final_db_path, initial_db_path)
            inst["initial_db_path"] = initial_db_path
            inst["final_db_path"] = self.final_db_path

        self._instance_dict[instance_id] = inst

        # Direct mode: no mention of list_tools/call_tool
        initial_message = (
            f"Task[{task_idx}] in scenario `{scenario}`:\n{task}\n\n"
            "Use the available tools to complete the task. "
            "When complete, output the answer or summary as plain text."
        )
        return instance_id, initial_message

    def _check_trajectory_rules(self, inst: dict) -> str | None:
        """Check trajectory rules for direct mode.

        Only requires at least one successful tool call (no list_tools requirement).
        """
        history = inst.get("tool_call_history", [])
        successful = [h for h in history if h.get("success")]
        if not successful:
            return "no successful tool call was made"
        return None

    async def generate_response(
        self, instance_id: str, messages: list[dict[str, Any]], **kwargs
    ) -> tuple[bool, str, Optional[float], dict[str, Any]]:
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return True, "Missing interaction instance.", self.format_penalty, {"reason": "missing_instance"}

        inst["turn_count"] += 1

        _base_fields = {
            "scenario": inst["scenario"],
            "task_idx": inst["task_idx"],
            "task": inst["task"],
            "verifier_code": inst["verifier_code"],
            "initial_db_path": inst.get("initial_db_path"),
            "final_db_path": inst.get("final_db_path"),
            "initial_db_artifact": inst.get("initial_db_artifact"),
        }

        if kwargs.get("force_terminate", False):
            inst["terminated"] = True
            await self._on_terminate(instance_id)
            _base_fields["initial_db_path"] = inst.get("initial_db_path")
            _base_fields["final_db_path"] = inst.get("final_db_path")
            _base_fields["initial_db_artifact"] = inst.get("initial_db_artifact")

            history = inst.get("tool_call_history", [])
            last_entry = history[-1] if history else {}

            if last_entry.get("is_server_error"):
                return True, "Environment error.", 0.0, {
                    **_base_fields, "reason": "env_error",
                    "format_violation": False, "turn_count": inst["turn_count"],
                }
            elif last_entry.get("violation"):
                return True, f"Error: {last_entry['violation']}.", self.format_penalty, {
                    **_base_fields, "reason": "format_error",
                    "format_violation": True, "violation": last_entry["violation"],
                    "turn_count": inst["turn_count"],
                }
            else:
                return True, "Conversation terminated.", None, {
                    **_base_fields, "reason": "force_terminate",
                    "turn_count": inst["turn_count"],
                }

        assistant_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "assistant" and msg.get("content"):
                assistant_text = str(msg["content"])
                break

        no_tool_call = bool(kwargs.get("no_tool_call", False))
        if no_tool_call:
            text = assistant_text.strip()
            violation = self._check_trajectory_rules(inst)
            if violation:
                inst["terminated"] = True
                await self._on_terminate(instance_id)
                _base_fields["initial_db_path"] = inst.get("initial_db_path")
                _base_fields["final_db_path"] = inst.get("final_db_path")
                _base_fields["initial_db_artifact"] = inst.get("initial_db_artifact")
                return True, f"Format violation: {violation}.", self.format_penalty, {
                    **_base_fields, "reason": "format_violation",
                    "format_violation": True, "violation": violation,
                    "turn_count": inst["turn_count"],
                }

            inst["terminated"] = True
            inst["final_answer"] = text
            await self._on_terminate(instance_id)
            _base_fields["initial_db_path"] = inst.get("initial_db_path")
            _base_fields["final_db_path"] = inst.get("final_db_path")
            _base_fields["initial_db_artifact"] = inst.get("initial_db_artifact")
            return True, "Task submission received.", None, {
                **_base_fields, "reason": "normal_termination",
                "final_answer": inst["final_answer"],
                "turn_count": inst["turn_count"],
            }

        return False, self.normal_continue_message, None, {
            **_base_fields, "reason": "continue",
            "turn_count": inst["turn_count"],
        }

    async def _on_terminate(self, instance_id: str) -> None:
        """Snapshot DB artifact and release slot."""
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return

        slot = inst.get("server_slot")
        if slot is None or self._pool is None:
            return

        inst["release_attempts"] = int(inst.get("release_attempts", 0)) + 1

        artifact_path = os.path.join(
            self.snapshot_dir,
            f"{inst['scenario']}_{inst['task_idx']}_{instance_id}.final.db",
        )
        inst["final_db_path"] = artifact_path
        inst["initial_db_path"] = slot.template_db_path

        release_error = None
        try:
            await self._pool.release(slot, final_artifact_path=artifact_path)
        except Exception as e:
            release_error = e

        if release_error is None:
            inst["server_slot"] = None
            self._pool.update_instance(
                instance_id, slot_index=None, port=None,
                owner_instance_id=None, release_ok=True,
            )
            try:
                initial_artifact = os.path.join(
                    self.snapshot_dir,
                    f"{inst['scenario']}_{inst['task_idx']}_{instance_id}.initial.db",
                )
                shutil.copy2(slot.template_db_path, initial_artifact)
                inst["initial_db_artifact"] = initial_artifact
            except Exception:
                inst["initial_db_artifact"] = None
            return

        self._pool.update_instance(
            instance_id, release_ok=False, last_release_error=repr(release_error),
        )
        raise release_error

    async def finalize_interaction(self, instance_id: str, **kwargs) -> dict[str, Any] | None:
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return None

        if not inst.get("terminated"):
            try:
                await self._on_terminate(instance_id)
            except Exception as e:
                logger.warning(f"finalize_interaction: _on_terminate failed: {e}")

        result = {
            "final_db_path": inst.get("final_db_path"),
            "initial_db_path": inst.get("initial_db_path"),
            "initial_db_artifact": inst.get("initial_db_artifact"),
            "final_answer": inst.get("final_answer"),
        }
        self._instance_dict.pop(instance_id, None)
        return result
