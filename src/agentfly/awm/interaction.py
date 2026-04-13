from __future__ import annotations

import atexit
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


class AWMInteraction(BaseInteraction):
    """Multi-turn interaction controller for AWM tasks with per-rollout isolation.

    Each rollout acquires an isolated server slot from the pool. On termination,
    the instance DB is copied as a final artifact (for the verifier), then the
    slot is reset and released back to the pool.

    Implements paper Appendix B.2 format validation:
    - Step-level rules (2/3/6) are enforced in mcp_tool.py via force_terminate
    - Trajectory-level rules (4/5) are checked here on termination

    DB path terminology:
    - ``template_db_path``: scenario's read-only initial DB
    - ``instance_db_path``: slot's working DB (agent writes here)
    - ``final_artifact_path``: snapshot copied on termination (verifier reads this)
    """

    # Class-level singleton pool storage (Fix 1)
    _shared_pools: dict[tuple, AWMServerPoolManager] = {}
    _pool_lock = threading.Lock()
    _cleanup_registered = False

    @classmethod
    def _shutdown_all_pools(cls, *args):
        """atexit + SIGTERM handler: clean up all subprocess."""
        for pool in cls._shared_pools.values():
            for slot in pool._all_slots:
                if slot.process and slot.process.poll() is None:
                    try:
                        os.killpg(os.getpgid(slot.process.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        pass
        # Wait + SIGKILL fallback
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
        """Detect worker index from env vars (preferred) or Ray actor name (fallback).

        Only used for runtime_dir isolation, NOT for port calculation.
        """
        # Priority: environment variables (most reliable and controllable)
        for k in ("WORKER_ID", "RAY_WORKER_ID", "WORLD_RANK", "RANK", "LOCAL_RANK"):
            v = os.environ.get(k)
            if v is not None and v.isdigit():
                logger.info("Detected worker_index=%s from env var %s", v, k)
                return int(v)
        # Fallback: parse Ray actor name
        try:
            import ray
            ctx = ray.get_runtime_context()
            name = getattr(ctx, "get_actor_name", lambda: None)()
            if name and "agent_loop_worker_" in name:
                suffix = name.split("agent_loop_worker_")[1]
                idx_str = suffix.split("_")[0]
                logger.info("Detected worker_index=%s from Ray actor name '%s'", idx_str, name)
                return int(idx_str)
        except Exception:
            pass
        logger.info("Could not detect worker_index; using default runtime_dir")
        return None

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._instance_dict: dict[str, dict[str, Any]] = {}
        self.snapshot_dir = config.get("snapshot_dir", "/tmp/awm_runtime/snapshots")
        self.format_penalty = float(config.get("format_penalty", -1.0))
        self.normal_continue_message = config.get(
            "normal_continue_message",
            "Continue solving the task via tool calls. "
            "When fully done, directly output the answer or summary.",
        )

        # Server pool — singleton per (runtime_dir, pool_size) composite key
        pool_config = config.get("server_pool", {})
        if pool_config:
            pool_config = dict(pool_config)  # copy to avoid mutating original config
            # worker_index only used for runtime_dir isolation, NOT port calculation
            worker_index = self._detect_worker_index()
            if worker_index is not None:
                rd = pool_config.get("runtime_dir")
                if rd:
                    pool_config["runtime_dir"] = os.path.join(rd, f"worker_{worker_index}")

            pool_key = (
                pool_config.get("runtime_dir", ""),
                int(pool_config.get("pool_size", 24)),
            )

            with AWMInteraction._pool_lock:
                if pool_key not in AWMInteraction._shared_pools:
                    pool_config["run_id"] = uuid4().hex[:12]
                    AWMInteraction._shared_pools[pool_key] = AWMServerPoolManager(pool_config)
                    logger.info(
                        "Created shared pool key=%s run_id=%s",
                        pool_key, pool_config["run_id"],
                    )
                    # Register cleanup handlers (once)
                    if not AWMInteraction._cleanup_registered:
                        atexit.register(AWMInteraction._shutdown_all_pools)
                        try:
                            if threading.current_thread() is threading.main_thread():
                                signal.signal(signal.SIGTERM, AWMInteraction._shutdown_all_pools)
                        except Exception:
                            logger.debug("Could not register SIGTERM handler (not main thread?)")
                        AWMInteraction._cleanup_registered = True
                else:
                    logger.info(
                        "Reusing existing shared pool key=%s", pool_key,
                    )
                self._pool = AWMInteraction._shared_pools[pool_key]
                self._debug_logger = getattr(
                    self._pool,
                    "_debug_logger",
                    AWMDebugRunLogger(f"fallback_{uuid4().hex[:8]}"),
                )
        else:
            self._pool = None
            self._debug_logger = AWMDebugRunLogger(f"standalone_{uuid4().hex[:8]}")
            logger.warning("No server_pool config provided; pool-based isolation disabled.")

        # Legacy fallback fields (kept for backward compat when pool is not used)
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

        inst: dict[str, Any] = {
            "interaction_type": "awm",
            "scenario": scenario,
            "task_idx": task_idx,
            "task": task,
            "verifier_code": verifier_code,
            "final_answer": None,
            "turn_count": 0,
            "terminated": False,
            # Tool call tracking for trajectory-level rules (paper B.2 rules 4/5)
            "tool_call_history": [],
            "available_tool_names": set(),
            "release_attempts": 0,
        }

        if self._pool is not None:
            self._pool.register_instance(
                instance_id,
                scenario=scenario,
                task_idx=task_idx,
            )
        self._debug_logger.event(
            "interaction",
            "INTERACTION_START_BEGIN",
            instance_id=instance_id,
            scenario=scenario,
            task_idx=task_idx,
        )

        if self._pool is not None:
            # --- Pool-based isolation ---
            slot = await self._pool.acquire(scenario, instance_id)
            inst["server_slot"] = slot
            inst["pool_manager"] = self._pool
            inst["base_url"] = slot.base_url
            inst["template_db_path"] = slot.template_db_path
            inst["instance_db_path"] = slot.instance_db_path
            inst["initial_db_path"] = slot.template_db_path  # verifier initial = template
            inst["final_db_path"] = None  # set on termination
            self._pool.update_instance(
                instance_id,
                slot_index=slot.slot_index,
                port=slot.port,
                owner_instance_id=instance_id,
            )
        else:
            # --- Legacy single-server mode ---
            inst["server_slot"] = None
            inst["base_url"] = self.base_url
            initial_db_path = None
            if self.final_db_path and os.path.exists(self.final_db_path):
                initial_db_path = os.path.join(
                    self.snapshot_dir, f"{scenario}_{task_idx}_{instance_id}.initial.db"
                )
                shutil.copy2(self.final_db_path, initial_db_path)
            inst["initial_db_path"] = initial_db_path
            inst["final_db_path"] = self.final_db_path

        self._instance_dict[instance_id] = inst
        self._debug_logger.event(
            "interaction",
            "INTERACTION_START_SUCCESS",
            instance_id=instance_id,
            scenario=scenario,
            task_idx=task_idx,
            slot_index=slot.slot_index if self._pool is not None else None,
            port=slot.port if self._pool is not None else None,
        )

        initial_message = (
            f"Task[{task_idx}] in scenario `{scenario}`:\n{task}\n\n"
            "Use tool calls to complete the task. "
            "First call `list_tools` to discover available API tools, "
            "then use `call_tool` to execute them. "
            "When complete, directly output the answer or summary as plain text."
        )
        return instance_id, initial_message

    def _check_trajectory_rules(self, inst: dict) -> str | None:
        """Check trajectory-level rules (paper B.2 rules 4 and 5).

        Returns a violation message if any rule is violated, or None if all pass.
        """
        history = inst.get("tool_call_history", [])
        names = [h["name"] for h in history]

        # Rule 4: list_tools must be called exactly once and be the first call
        lt_count = names.count("list_tools")
        if lt_count == 0:
            return "list_tools was never called"
        if lt_count > 1:
            return "list_tools was called more than once"
        if names[0] != "list_tools":
            return "list_tools must be the first tool call"

        # Rule 5: at least one successful tool call beyond list_tools
        other_success = [h for h in history if h["name"] != "list_tools" and h.get("success")]
        if not other_success:
            return "no successful tool call beyond list_tools"

        return None

    async def generate_response(
        self, instance_id: str, messages: list[dict[str, Any]], **kwargs
    ) -> tuple[bool, str, Optional[float], dict[str, Any]]:
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return True, "Missing interaction instance.", self.format_penalty, {"reason": "missing_instance"}

        inst["turn_count"] += 1

        # Base fields always present for reward computation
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

            # Determine force_terminate reason from latest tool_call_history
            history = inst.get("tool_call_history", [])
            last_entry = history[-1] if history else {}

            if last_entry.get("is_server_error"):
                # Rule 6: env_error -> reward=0
                return True, "Environment error from MCP server.", 0.0, {
                    **_base_fields,
                    "reason": "env_error",
                    "format_violation": False,
                    "turn_count": inst["turn_count"],
                }
            elif last_entry.get("violation"):
                # Rules 2/3: format_error -> reward=-1
                return True, f"Format error: {last_entry['violation']}.", self.format_penalty, {
                    **_base_fields,
                    "reason": "format_error",
                    "format_violation": True,
                    "violation": last_entry["violation"],
                    "turn_count": inst["turn_count"],
                }
            else:
                # Generic force terminate (e.g. max turns)
                return True, "Conversation terminated.", None, {
                    **_base_fields,
                    "reason": "force_terminate",
                    "turn_count": inst["turn_count"],
                }

        assistant_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "assistant" and msg.get("content"):
                assistant_text = str(msg["content"])
                break

        no_tool_call = bool(kwargs.get("no_tool_call", False))
        if no_tool_call:
            # Agent produced text without tool call -> treat as final answer attempt
            text = assistant_text.strip()

            # Check trajectory-level rules (4 and 5)
            violation = self._check_trajectory_rules(inst)
            if violation:
                # Trajectory rule violated -> format_violation, penalty=-1
                inst["terminated"] = True
                await self._on_terminate(instance_id)
                _base_fields["initial_db_path"] = inst.get("initial_db_path")
                _base_fields["final_db_path"] = inst.get("final_db_path")
                _base_fields["initial_db_artifact"] = inst.get("initial_db_artifact")
                return True, f"Format violation: {violation}.", self.format_penalty, {
                    **_base_fields,
                    "reason": "format_violation",
                    "format_violation": True,
                    "violation": violation,
                    "turn_count": inst["turn_count"],
                }

            # All trajectory rules passed -> normal termination
            # No FINAL_ANSWER: prefix required; entire text is the final answer
            inst["terminated"] = True
            inst["final_answer"] = text
            await self._on_terminate(instance_id)
            _base_fields["initial_db_path"] = inst.get("initial_db_path")
            _base_fields["final_db_path"] = inst.get("final_db_path")
            _base_fields["initial_db_artifact"] = inst.get("initial_db_artifact")
            return True, "Task submission received.", None, {
                **_base_fields,
                "reason": "normal_termination",
                "final_answer": inst["final_answer"],
                "turn_count": inst["turn_count"],
            }

        return False, self.normal_continue_message, None, {
            **_base_fields,
            "reason": "continue",
            "turn_count": inst["turn_count"],
        }

    async def _on_terminate(self, instance_id: str) -> None:
        """Handle termination: snapshot DB artifact and release slot."""
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return

        slot = inst.get("server_slot")
        if slot is None or self._pool is None:
            return

        inst["release_attempts"] = int(inst.get("release_attempts", 0)) + 1

        # Copy instance DB -> artifact for verifier
        artifact_path = os.path.join(
            self.snapshot_dir,
            f"{inst['scenario']}_{inst['task_idx']}_{instance_id}.final.db",
        )
        inst["final_db_path"] = artifact_path
        inst["initial_db_path"] = slot.template_db_path

        self._debug_logger.event(
            "interaction",
            "INTERACTION_TERMINATE_BEGIN",
            instance_id=instance_id,
            scenario=inst["scenario"],
            task_idx=inst["task_idx"],
            slot_index=slot.slot_index,
            port=slot.port,
            artifact_path=artifact_path,
            release_attempt=inst["release_attempts"],
        )

        release_error = None
        try:
            await self._pool.release(slot, final_artifact_path=artifact_path)
        except Exception as e:
            release_error = e

        if release_error is None:
            inst["server_slot"] = None  # prevent double release
            self._pool.update_instance(
                instance_id,
                slot_index=None,
                port=None,
                owner_instance_id=None,
                release_ok=True,
            )
            # Best-effort: copy initial_db to persistent directory
            try:
                initial_artifact = os.path.join(
                    self.snapshot_dir,
                    f"{inst['scenario']}_{inst['task_idx']}_{instance_id}.initial.db",
                )
                shutil.copy2(slot.template_db_path, initial_artifact)
                inst["initial_db_artifact"] = initial_artifact
            except Exception as e:
                logger.warning(f"Failed to copy initial DB artifact: {e}")
                inst["initial_db_artifact"] = None
            self._debug_logger.event(
                "interaction",
                "INTERACTION_TERMINATE_RESULT",
                instance_id=instance_id,
                scenario=inst["scenario"],
                task_idx=inst["task_idx"],
                slot_index=slot.slot_index,
                release_ok=True,
                artifact_path=artifact_path,
            )
            return

        self._pool.update_instance(
            instance_id,
            release_ok=False,
            last_release_error=repr(release_error),
        )
        self._debug_logger.event(
            "interaction",
            "INTERACTION_TERMINATE_RESULT",
            level=logging.ERROR,
            instance_id=instance_id,
            scenario=inst["scenario"],
            task_idx=inst["task_idx"],
            slot_index=slot.slot_index,
            release_ok=False,
            artifact_path=artifact_path,
            error=repr(release_error),
        )
        raise release_error

    async def finalize_interaction(self, instance_id: str, **kwargs) -> dict[str, Any] | None:
        """Best-effort cleanup for interaction lifecycle end.

        This is called by the agent loop even when termination did not pass
        through ``generate_response`` (e.g. global length/turn cutoffs).

        Returns a dict of artifact metadata (final_db_path, initial_db_path,
        initial_db_artifact, final_answer) collected before the instance is
        removed, or None if the instance was already finalized.
        """
        inst = self._instance_dict.get(instance_id)
        if inst is None:
            return None
        self._debug_logger.event(
            "interaction",
            "INTERACTION_FINALIZE_BEGIN",
            instance_id=instance_id,
            has_slot=inst.get("server_slot") is not None,
            scenario=inst.get("scenario"),
            task_idx=inst.get("task_idx"),
        )
        finalize_error = None
        release_ok = inst.get("server_slot") is None
        try:
            if inst.get("server_slot") is not None and self._pool is not None:
                await self._on_terminate(instance_id)
                release_ok = inst.get("server_slot") is None
        except Exception as e:
            finalize_error = e
        finally:
            # Collect artifact metadata before pop
            artifact_meta = {}
            for key in ("final_db_path", "initial_db_path", "initial_db_artifact", "final_answer"):
                if key in inst and inst[key] is not None:
                    artifact_meta[key] = inst[key]

            if release_ok:
                self._instance_dict.pop(instance_id, None)
                if self._pool is not None:
                    self._pool.unregister_instance(instance_id)
            else:
                self._debug_logger.event(
                    "interaction",
                    "INTERACTION_FINALIZE_PRESERVE_INSTANCE",
                    level=logging.WARNING,
                    instance_id=instance_id,
                    scenario=inst.get("scenario"),
                    task_idx=inst.get("task_idx"),
                    error=repr(finalize_error) if finalize_error else "slot_still_present",
                )
            self._debug_logger.event(
                "interaction",
                "INTERACTION_FINALIZE_RESULT",
                level=logging.ERROR if finalize_error else logging.INFO,
                instance_id=instance_id,
                scenario=inst.get("scenario"),
                task_idx=inst.get("task_idx"),
                release_ok=release_ok,
                instance_removed=release_ok,
                error=repr(finalize_error) if finalize_error else None,
            )
        if finalize_error is not None:
            raise finalize_error
        return artifact_meta or None
