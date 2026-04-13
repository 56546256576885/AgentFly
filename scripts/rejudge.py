#!/usr/bin/env python3
"""Offline re-judge: replay saved trajectories against different LLM judges.

API credentials are read from environment variables (no files, no traces):
    export JUDGE_API_KEY="sk-xxx"
    export JUDGE_BASE_URL="https://your-provider/v1"

Each judge's full input/output is saved to a per-judge subdirectory under --log-dir.

Usage:
    export JUDGE_API_KEY="sk-xxx"
    export JUDGE_BASE_URL="https://your-provider/v1"

    pixi run python rejudge.py \
        --trajectory-dir ../experiments/20260314_010508/rollout_trajectories \
        --judges '[{"name":"gpt-4o","model":"gpt-4o"},{"name":"qwen3-8b","model":"qwen3-8b"}]' \
        --output ../results/rejudge_comparison.jsonl \
        --log-dir ../results/rejudge_logs \
        --sample 50 --concurrency 8
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

from openai import AsyncOpenAI

# ---------------------------------------------------------------------------
# Reuse the exact judge prompt & parser from the training reward code
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agentfly.awm.reward_score import (
    _CLASSIFICATION_SCORE,
    _JUDGE_SYSTEM_PROMPT,
    _parse_judge_classification,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Build the user message exactly as _judge_with_llm does
# ---------------------------------------------------------------------------
def _build_user_message(traj: dict) -> str:
    extra_info = traj.get("extra_info") or {}
    task_json = {
        "task": traj.get("task", ""),
        "agent_trajectory": traj.get("output", ""),
    }
    verification_json = {
        "verification_code": traj.get("verifier_code", ""),
        "reasoning": str(extra_info.get("verifier_reasoning", "")),
        "success_criteria": str(extra_info.get("verifier_success_criteria", "")),
        "failure_criteria": str(extra_info.get("verifier_failure_criteria", "")),
        "code_execution_result": traj.get("verifier_result", {}),
    }
    return (
        f"## task_json\n{json.dumps(task_json, ensure_ascii=False)}\n\n"
        f"## verification_json\n{json.dumps(verification_json, ensure_ascii=False)}"
    )


# ---------------------------------------------------------------------------
# Load trajectories
# ---------------------------------------------------------------------------
def load_trajectories(traj_dir: str, sample: int, seed: int = 42) -> list[dict]:
    traj_dir = Path(traj_dir)
    files = sorted(traj_dir.rglob("*.jsonl"))
    if not files:
        raise FileNotFoundError(f"No .jsonl files under {traj_dir}")

    all_trajs: list[dict] = []
    for f in files:
        with open(f) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    all_trajs.append(json.loads(line))

    logger.info("Loaded %d trajectories from %d files", len(all_trajs), len(files))

    if sample and 0 < sample < len(all_trajs):
        rng = random.Random(seed)
        all_trajs = rng.sample(all_trajs, sample)
        logger.info("Sampled %d trajectories", sample)

    return all_trajs


# ---------------------------------------------------------------------------
# Call one judge & log full input/output
# ---------------------------------------------------------------------------
async def call_judge(
    client: AsyncOpenAI,
    model: str,
    user_msg: str,
    *,
    uid: str,
    judge_name: str,
    log_dir: Path | None,
    max_retries: int = 3,
) -> tuple[float, str, str]:
    """Returns (score, classification, raw_response)."""
    messages = [
        {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    last_exc = None
    content = ""
    for attempt in range(max_retries):
        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=0.0,
                max_tokens=512,
            )
            content = resp.choices[0].message.content or ""
            score, classification = _parse_judge_classification(content)

            # Save full input/output log
            if log_dir is not None:
                _save_log(log_dir, judge_name, uid, messages, content, score, classification)

            return score, classification, content
        except Exception as e:
            last_exc = e
            if attempt < max_retries - 1:
                await asyncio.sleep(min(2 ** attempt * 2, 15))

    # Log the failure too
    if log_dir is not None:
        _save_log(log_dir, judge_name, uid, messages, f"ERROR: {last_exc}", 0.0, "judge_error")

    return 0.0, "judge_error", str(last_exc)


def _save_log(
    log_dir: Path,
    judge_name: str,
    uid: str,
    messages: list[dict],
    response: str,
    score: float,
    classification: str,
):
    """Save one judge call's full input & output as a JSON file."""
    judge_dir = log_dir / judge_name
    judge_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "uid": uid,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "input_messages": messages,
        "output_raw": response,
        "parsed_score": score,
        "parsed_classification": classification,
    }
    out_file = judge_dir / f"{uid}.json"
    with open(out_file, "w") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Main async pipeline
# ---------------------------------------------------------------------------
async def run(
    trajs: list[dict],
    judges: list[dict],
    concurrency: int,
    output_path: str,
    log_dir: Path | None,
    base_url: str,
    api_key: str,
):
    sem = asyncio.Semaphore(concurrency)

    # Build one AsyncOpenAI client per judge (shared base_url & api_key)
    clients: dict[str, tuple[AsyncOpenAI, str]] = {}
    for j in judges:
        name = j["name"]
        # Per-judge overrides are allowed but fall back to env vars
        endpoint = j.get("endpoint") or base_url
        key = j.get("api_key") or api_key
        client = AsyncOpenAI(
            base_url=endpoint,
            api_key=key,
            timeout=180.0,
        )
        clients[name] = (client, j["model"])

    async def process_one(traj: dict) -> dict:
        uid = traj.get("uid", "")
        user_msg = _build_user_message(traj)
        row = {
            "uid": uid,
            "scenario": traj.get("scenario", ""),
            "task_idx": traj.get("task_idx", ""),
            "original_score": traj.get("score", 0.0),
            "original_classification": traj.get("judge_classification", ""),
        }
        for name, (client, model) in clients.items():
            async with sem:
                score, cls, raw = await call_judge(
                    client, model, user_msg,
                    uid=uid, judge_name=name, log_dir=log_dir,
                )
            row[f"{name}_score"] = score
            row[f"{name}_classification"] = cls
            row[f"{name}_raw"] = raw
        return row

    # Run all trajectories with progress
    results = []
    tasks = [process_one(t) for t in trajs]
    total = len(tasks)
    done = 0
    for coro in asyncio.as_completed(tasks):
        result = await coro
        results.append(result)
        done += 1
        if done % 10 == 0 or done == total:
            print(f"\r  Progress: {done}/{total}", end="", flush=True)
    print()

    # Write output
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    logger.info("Wrote %d results to %s", len(results), output_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Offline re-judge trajectories with different LLMs")
    parser.add_argument("--trajectory-dir", required=True, help="Path to rollout_trajectories dir")
    parser.add_argument(
        "--judges",
        required=True,
        help='JSON file or inline JSON list: [{"name":"gpt-4o","model":"gpt-4o"}, ...]. '
             'endpoint/api_key default to env vars JUDGE_BASE_URL/JUDGE_API_KEY.',
    )
    parser.add_argument("--output", default="../results/rejudge_comparison.jsonl")
    parser.add_argument("--log-dir", default="../results/rejudge_logs",
                        help="Dir to save full input/output per judge call")
    parser.add_argument("--sample", type=int, default=0, help="0=all, N=random sample")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    # Read credentials from env (no trace in files or CLI history)
    base_url = os.environ.get("JUDGE_BASE_URL", "")
    api_key = os.environ.get("JUDGE_API_KEY", "")
    if not base_url or not api_key:
        print("ERROR: Set env vars first:\n  export JUDGE_BASE_URL='https://...'\n  export JUDGE_API_KEY='sk-...'")
        sys.exit(1)

    # Parse judges config
    judges_str = args.judges
    if os.path.isfile(judges_str):
        with open(judges_str) as f:
            judges = json.load(f)
    else:
        judges = json.loads(judges_str)

    trajs = load_trajectories(args.trajectory_dir, args.sample, args.seed)
    print(f"Loaded {len(trajs)} trajectories, {len(judges)} judges")
    for j in judges:
        endpoint = j.get("endpoint") or base_url
        print(f"  Judge: {j['name']} -> {endpoint} model={j['model']}")

    log_dir = Path(args.log_dir)
    asyncio.run(run(trajs, judges, args.concurrency, args.output, log_dir, base_url, api_key))
    print(f"Done! Results at {args.output}")
    print(f"Full I/O logs at {log_dir}/")


if __name__ == "__main__":
    main()
