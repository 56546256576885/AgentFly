#!/usr/bin/env python3
"""Generate AWM parquet for direct OpenAI tool injection training.

Reads clean_rubrics.jsonl and embeds per-scenario tool schemas + routing maps
into the parquet. System prompt does NOT contain tool descriptions — tools are
injected by the tokenizer via the `tools` parameter.

Usage:
    python prepare_awm_direct_dataset.py \
        --rubrics /home/jovyan1/data/awm_openai_rubrics/clean_rubrics.jsonl \
        --output datasets/awm_direct_rubrics.parquet
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from textwrap import dedent

import pandas as pd


SYSTEM_PROMPT = dedent("""\
    You are a helpful assistant that completes tasks by calling the available tools. \
At each step, you can either make a tool call or send a text message. \
You have already logged in, and your user id is 1 if required.

When you have completed the task, output a brief summary of what you did.""")

AWM_DATA_DIR = Path("/home/jovyan1/data/AgentWorldModel-1K")
OPENAI_DIR = Path("/home/jovyan1/data/awm_openai")


def _load_tasks_map(data_dir: Path) -> dict[str, dict]:
    import re
    def _normalize(s: str) -> str:
        s = s.lower()
        s = re.sub(r'[^a-z0-9_]', '_', s)
        s = re.sub(r'_+', '_', s).strip('_').strip()
        return s

    tasks_map = {}
    with (data_dir / "gen_tasks.jsonl").open() as f:
        for line in f:
            if not line.strip():
                continue
            item = json.loads(line)
            sc = _normalize(item.get("scenario", ""))
            tasks_map[sc] = item
    return tasks_map


def _load_verifier_map(data_dir: Path) -> dict[tuple[str, int], dict]:
    import re
    def _normalize(s: str) -> str:
        s = s.lower()
        s = re.sub(r'[^a-z0-9_]', '_', s)
        s = re.sub(r'_+', '_', s).strip('_').strip()
        return s

    verifier_map: dict[tuple[str, int], dict] = {}
    verifier_path = data_dir / "gen_verifier.jsonl"
    if not verifier_path.exists():
        return verifier_map
    with verifier_path.open() as f:
        for line in f:
            if not line.strip():
                continue
            v = json.loads(line)
            sc = _normalize(v.get("scenario", ""))
            idx = int(v.get("task_idx", -1))
            verification = v.get("verification", {})
            code = verification.get("code", "")
            if code:
                raw_resp = verification.get("raw_response", {})
                if isinstance(raw_resp, str):
                    try:
                        raw_resp = json.loads(raw_resp)
                    except Exception:
                        raw_resp = {}
                verifier_map[(sc, idx)] = {
                    "code": code,
                    "reasoning": raw_resp.get("reasoning", ""),
                    "success_criteria": raw_resp.get("success_criteria", ""),
                    "failure_criteria": raw_resp.get("failure_criteria", ""),
                }
    return verifier_map


def generate_parquet(
    rubrics_path: Path,
    output: Path,
    data_dir: Path = AWM_DATA_DIR,
    openai_dir: Path = OPENAI_DIR,
) -> int:
    tasks_map = _load_tasks_map(data_dir)
    verifier_map = _load_verifier_map(data_dir)

    rows = []
    errors = []
    skipped = 0

    with rubrics_path.open() as f:
        for line_num, line in enumerate(f, 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            scenario = entry["scenario"]
            task = entry["task"]
            task_index = int(entry["task_index"])
            rubrics = entry["rubrics"]

            # Load tool schemas
            tools_path = openai_dir / f"{scenario}_tools.json"
            routing_path = openai_dir / f"{scenario}_routing.json"
            if not tools_path.exists() or not routing_path.exists():
                skipped += 1
                continue

            tool_schemas = json.loads(tools_path.read_text())
            routing_map = json.loads(routing_path.read_text())

            # Check DB exists
            db_path = data_dir / "databases" / f"{scenario}.db"
            if not db_path.exists():
                skipped += 1
                continue

            # Load AWM native verifier for compatibility
            verifier_info = verifier_map.get((scenario, task_index), {})
            verifier_code = verifier_info.get("code", "")

            user_prompt = f"Scenario: {scenario}\nTask[{task_index}]: {task}"

            rows.append({
                "prompt": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "data_source": "awm_agent",
                "ability": "tool_use",
                "reward_model": {"style": "rule", "ground_truth": task},
                "extra_info": {
                    "scenario": scenario,
                    "task_idx": task_index,
                    "task": task,
                    "rubric_env_rubrics": rubrics,
                    "rubric_env_source": {
                        "scenario": scenario,
                        "task_index": task_index,
                        "rubric_count": len(rubrics),
                    },
                    "verifier_code": verifier_code,
                    "verifier_reasoning": verifier_info.get("reasoning", ""),
                    "verifier_success_criteria": verifier_info.get("success_criteria", ""),
                    "verifier_failure_criteria": verifier_info.get("failure_criteria", ""),
                },
                "tools_kwargs": {
                    "_scenario_tool_schemas": json.dumps(tool_schemas),
                    "_scenario_routing_map": json.dumps(routing_map),
                },
                "interaction_kwargs": {
                    "name": "awm_direct_interaction",
                    "scenario": scenario,
                    "task_idx": task_index,
                    "task": task,
                    "verifier_code": verifier_code,
                    "routing_map": json.dumps(routing_map),
                },
            })

    if skipped:
        print(f"Skipped {skipped} entries (missing tools/routing/db)", file=sys.stderr)

    if not rows:
        raise RuntimeError("No rows generated.")

    output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(output, index=False)
    print(f"Saved {len(rows)} samples to {output}")
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description="Generate AWM direct-mode training parquet")
    parser.add_argument("--rubrics", type=Path,
                        default=Path("/home/jovyan1/data/awm_openai_rubrics/clean_rubrics.jsonl"))
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=AWM_DATA_DIR)
    parser.add_argument("--openai-dir", type=Path, default=OPENAI_DIR)
    args = parser.parse_args()

    output = args.output
    if output is None:
        output = Path("/home/jovyan1/AgentFly/examples/awm_agent/datasets/awm_direct_rubrics.parquet")

    generate_parquet(
        rubrics_path=args.rubrics,
        output=output,
        data_dir=args.data_dir,
        openai_dir=args.openai_dir,
    )


if __name__ == "__main__":
    main()
