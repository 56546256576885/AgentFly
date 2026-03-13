from __future__ import annotations

import json
from pathlib import Path

from agentfly.awm.debug_logging import AWMDebugRunLogger


def test_debug_logger_writes_component_and_summary_logs(tmp_path: Path):
    logger = AWMDebugRunLogger("run123", root_dir=str(tmp_path))
    try:
        logger.event("pool", "POOL_ACQUIRE_BEGIN", slot_index=1, scenario="demo")
        logger.event("interaction", "INTERACTION_START_SUCCESS", instance_id="req-1")

        pool_log = Path(logger.run_dir) / "pool.log"
        interaction_log = Path(logger.run_dir) / "interaction.log"
        summary_log = Path(logger.run_dir) / "summary.jsonl"

        assert pool_log.exists()
        assert interaction_log.exists()
        assert summary_log.exists()

        summary_lines = summary_log.read_text(encoding="utf-8").strip().splitlines()
        assert len(summary_lines) == 2
        first = json.loads(summary_lines[0])
        second = json.loads(summary_lines[1])
        assert first["event"] == "POOL_ACQUIRE_BEGIN"
        assert second["event"] == "INTERACTION_START_SUCCESS"
    finally:
        logger.close()
