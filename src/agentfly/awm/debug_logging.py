from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any


DEBUG_LOG_ROOT = os.getenv("AGENTFLY_AWM_DEBUG_LOG_ROOT", "/home/jovyan1/AgentFly/awm_debug_logs")


def _sanitize_component(component: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in component)


class AWMDebugRunLogger:
    """File-only logger for AWM diagnostics."""

    def __init__(self, run_id: str, root_dir: str = DEBUG_LOG_ROOT):
        ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        self.run_id = run_id or "no_run_id"
        self.root_dir = root_dir
        self.run_dir = os.path.join(root_dir, f"{ts}_{self.run_id}")
        self._component_loggers: dict[str, logging.Logger] = {}
        self._lock = threading.Lock()

        os.makedirs(self.run_dir, exist_ok=True)

        self.summary_path = os.path.join(self.run_dir, "summary.jsonl")
        self._summary_fp = open(self.summary_path, "a", encoding="utf-8")

    def get_component_logger(self, component: str) -> logging.Logger:
        component = _sanitize_component(component)
        with self._lock:
            logger = self._component_loggers.get(component)
            if logger is not None:
                return logger

            logger = logging.getLogger(f"agentfly.awm.debug.{self.run_id}.{component}")
            logger.setLevel(logging.INFO)
            logger.propagate = False

            if not logger.handlers:
                file_handler = logging.FileHandler(
                    os.path.join(self.run_dir, f"{component}.log"),
                    encoding="utf-8",
                )
                file_handler.setFormatter(
                    logging.Formatter("%(asctime)s %(levelname)s %(message)s")
                )
                logger.addHandler(file_handler)

            self._component_loggers[component] = logger
            return logger

    def event(self, component: str, event: str, level: int = logging.INFO, **fields: Any) -> None:
        record = {
            "ts": time.time(),
            "run_id": self.run_id,
            "component": component,
            "event": event,
            **fields,
        }
        component_logger = self.get_component_logger(component)
        component_logger.log(level, "%s %s", event, json.dumps(fields, sort_keys=True, default=str))
        with self._lock:
            self._summary_fp.write(json.dumps(record, sort_keys=True, default=str) + "\n")
            self._summary_fp.flush()

    def close(self) -> None:
        with self._lock:
            try:
                self._summary_fp.close()
            except Exception:
                pass
            for logger in self._component_loggers.values():
                for handler in list(logger.handlers):
                    try:
                        handler.close()
                    except Exception:
                        pass
                    logger.removeHandler(handler)
            self._component_loggers.clear()
