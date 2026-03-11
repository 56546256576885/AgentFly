#!/usr/bin/env python3
"""Prepare AWM parquet dataset for AgentFly/verl training.

Supports:
- Multi-scenario dataset generation (--scenarios or --all)
- Batch SQLite DB generation from gen_db.jsonl + gen_sample.jsonl
- Compact prompts (no embedded API spec; agent discovers tools via list_tools)

Usage:
    # Single scenario
    python prepare_awm_dataset.py --scenario e_commerce_33

    # Multiple scenarios
    python prepare_awm_dataset.py --scenarios e_commerce_33,content_platform_1

    # All 1000 scenarios
    python prepare_awm_dataset.py --all

    # Generate DBs only
    python prepare_awm_dataset.py --gen-dbs --all
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd
from textwrap import dedent


def _load_jsonl(path: Path) -> list[dict]:
    items = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            items.append(json.loads(line))
    return items


def _load_jsonl_indexed(path: Path, key: str = "scenario") -> dict[str, list[dict]]:
    """Load JSONL and index by a key field."""
    index: dict[str, list[dict]] = {}
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            k = _normalize(item.get(key, ""))
            index.setdefault(k, []).append(item)
    return index


def _normalize(s: str) -> str:
    s = s.lower()
    s = re.sub(r'[^a-z0-9_]', '_', s)
    s = re.sub(r'_+', '_', s).strip('_').strip()
    return s


# ---------------------------------------------------------------------------
# DB generation
# ---------------------------------------------------------------------------

def generate_db(scenario: str, db_schema: dict, sample_data: dict, db_path: Path) -> bool:
    """Create a SQLite database from schema DDL and sample INSERT statements."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()

        # Execute DDL
        for table in db_schema.get("tables", []):
            ddl = table.get("ddl", "").strip()
            if ddl:
                cursor.execute(ddl)
            for idx in table.get("indexes", []):
                if isinstance(idx, str) and idx.strip():
                    try:
                        cursor.execute(idx.strip())
                    except sqlite3.OperationalError:
                        pass  # index may already exist

        # Execute INSERT statements
        for table_data in sample_data.get("tables", []):
            for stmt in table_data.get("insert_statements", []):
                stmt = stmt.strip()
                if stmt:
                    try:
                        cursor.execute(stmt)
                    except sqlite3.Error as e:
                        print(f"  Warning: INSERT failed for {scenario}: {e}", file=sys.stderr)

        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"  Error creating DB for {scenario}: {e}", file=sys.stderr)
        return False


def generate_all_dbs(data_dir: Path, scenarios: list[str] | None = None) -> int:
    """Generate SQLite DBs for all (or selected) scenarios."""
    db_items = _load_jsonl(data_dir / "gen_db.jsonl")
    sample_items = _load_jsonl(data_dir / "gen_sample.jsonl")

    db_map = {_normalize(x.get("scenario", "")): x for x in db_items}
    sample_map = {_normalize(x.get("scenario", "")): x for x in sample_items}

    db_dir = data_dir / "databases"
    db_dir.mkdir(parents=True, exist_ok=True)

    all_scenarios = sorted(db_map.keys())
    if scenarios:
        all_scenarios = [s for s in all_scenarios if _normalize(s) in {_normalize(x) for x in scenarios}]

    count = 0
    for sc in all_scenarios:
        db_path = db_dir / f"{sc}.db"
        if db_path.exists():
            count += 1
            continue

        db_info = db_map.get(sc)
        sample_info = sample_map.get(sc)
        if not db_info or not sample_info:
            print(f"  Skipping {sc}: missing schema or sample data", file=sys.stderr)
            continue

        ok = generate_db(
            scenario=sc,
            db_schema=db_info.get("db_schema", {}),
            sample_data=sample_info.get("sample_data", {}),
            db_path=db_path,
        )
        if ok:
            count += 1
            if count % 100 == 0:
                print(f"  Generated {count} DBs...")

    print(f"Total DBs available: {count}/{len(all_scenarios)}")
    return count


# ---------------------------------------------------------------------------
# Parquet generation
# ---------------------------------------------------------------------------

def generate_parquet(
    data_dir: Path,
    scenarios: list[str],
    output: Path,
    max_tasks: int = 10,
) -> int:
    """Generate training parquet from tasks + verifiers for given scenarios."""
    tasks_items = _load_jsonl(data_dir / "gen_tasks.jsonl")
    verifier_items = _load_jsonl(data_dir / "gen_verifier.jsonl")

    tasks_map = {_normalize(x.get("scenario", "")): x for x in tasks_items}

    # Index verifiers by (scenario, task_idx)
    verifier_map: dict[tuple[str, int], dict] = {}
    for v in verifier_items:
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

    system_prompt = dedent("""\
        # MCP Tools

        You are at a MCP environment. You need to call MCP tools to assist with the user query. At each step, you can only call one function. You have already logged in, and your user id is 1 if required for the MCP tool.

        You are provided with TWO functions within <tools></tools> XML tags:
        <tools>
        1. list_tools
            - Description: List all available MCP tools for the current environment to help you finish the user task.
            - Arguments: None
            - Output: A list of MCP environment-specific tools and their descriptions

        2. call_tool
            - Description: Call a MCP environment-specific tool
            - Arguments:
                - tool_name: str, required, the tool name in the list_tools output
                - arguments: str, required, the arguments for calling <tool_name>. You must pass a valid JSON string without any markdown fences or additional commentary. This JSON str will be parsed by the tool and executed. You can pass an empty JSON str if no arguments are required by <tool_name>.
            - Output: The result of the <tool_name> tool call
        </tools>

        You should always call list_tools function first to get the available tools, and should only call it once. You should always directly output the answer or summary at the final step instead of calling any function.

        For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
        <tool_call>
        {"name": <function-name>, "arguments": <args-json-object>}
        </tool_call>

        Example Function Call #1:
        <tool_call>
        {"name": "list_tools", "arguments": null}
        </tool_call>

        Example Function Call #2:
        <tool_call>
        {"name": "call_tool", "arguments": {"tool_name": "get_weather", "arguments": "{\\"city\\": \\"Beijing\\"}"}}
        </tool_call>""")

    db_dir = data_dir / "databases"
    rows = []
    skipped_scenarios = []

    for scenario in scenarios:
        sc = _normalize(scenario)
        task_item = tasks_map.get(sc)
        if task_item is None:
            skipped_scenarios.append(sc)
            continue

        # Check DB exists
        db_path = db_dir / f"{sc}.db"
        if not db_path.exists():
            skipped_scenarios.append(sc)
            print(f"  Warning: DB not found for {sc}, skipping", file=sys.stderr)
            continue

        tasks = task_item.get("tasks", [])[:max_tasks]
        for idx, task in enumerate(tasks):
            verifier_info = verifier_map.get((sc, idx))
            if not verifier_info:
                continue

            verifier_code = verifier_info["code"]
            user_prompt = (
                f"Scenario: {sc}\n"
                f"Task[{idx}]: {task}"
            )

            rows.append({
                "prompt": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "data_source": "awm_agent",
                "ability": "tool_use",
                "reward_model": {"style": "rule", "ground_truth": task},
                "extra_info": {
                    "scenario": sc,
                    "task_idx": idx,
                    "task": task,
                    "verifier_code": verifier_code,
                    "verifier_reasoning": verifier_info["reasoning"],
                    "verifier_success_criteria": verifier_info["success_criteria"],
                    "verifier_failure_criteria": verifier_info["failure_criteria"],
                },
                "interaction_kwargs": {
                    "name": "awm_interaction",
                    "scenario": sc,
                    "task_idx": idx,
                    "task": task,
                    "verifier_code": verifier_code,
                },
            })

    if skipped_scenarios:
        print(f"Skipped {len(skipped_scenarios)} scenarios: {skipped_scenarios[:5]}{'...' if len(skipped_scenarios) > 5 else ''}")

    if not rows:
        raise RuntimeError("No rows generated. Check scenario/tasks/verifier mapping.")

    output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(output, index=False)
    print(f"Saved {len(rows)} samples ({len(scenarios) - len(skipped_scenarios)} scenarios) to {output}")
    return len(rows)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Prepare AWM parquet dataset for AgentFly/verl training")
    parser.add_argument("--data_dir", type=Path, default=Path("/home/jovyan/data/AgentWorldModel-1K"))
    parser.add_argument("--scenario", type=str, default=None, help="Single scenario name")
    parser.add_argument("--scenarios", type=str, default=None, help="Comma-separated scenario names")
    parser.add_argument("--all", action="store_true", help="Use all available scenarios")
    parser.add_argument("--output", type=Path, default=None, help="Output parquet path")
    parser.add_argument("--out_dir", type=Path, default=None, help="Output directory for parquet")
    parser.add_argument("--max_tasks", type=int, default=10, help="Max tasks per scenario")
    parser.add_argument("--gen-dbs", action="store_true", help="Generate SQLite DBs from schema+sample data")
    args = parser.parse_args()

    # Determine scenario list
    if args.all:
        tasks_items = _load_jsonl(args.data_dir / "gen_tasks.jsonl")
        scenario_list = sorted({_normalize(x.get("scenario", "")) for x in tasks_items})
    elif args.scenarios:
        scenario_list = [_normalize(s.strip()) for s in args.scenarios.split(",") if s.strip()]
    elif args.scenario:
        scenario_list = [_normalize(args.scenario)]
    else:
        scenario_list = [_normalize("e_commerce_33")]

    # Generate DBs if requested or if they don't exist
    if args.gen_dbs:
        print(f"Generating DBs for {len(scenario_list)} scenarios...")
        generate_all_dbs(args.data_dir, scenario_list)
        if args.gen_dbs and not args.output and not args.out_dir:
            return  # DB-only mode

    # Determine output path
    if args.output is None:
        if args.out_dir is not None:
            out_dir = args.out_dir
        else:
            out_dir = Path("/home/jovyan/AgentFly/examples/awm_agent/datasets")

        if len(scenario_list) == 1:
            args.output = out_dir / f"{scenario_list[0]}.parquet"
        else:
            args.output = out_dir / f"awm_{len(scenario_list)}scenarios.parquet"

    generate_parquet(
        data_dir=args.data_dir,
        scenarios=scenario_list,
        output=args.output,
        max_tasks=args.max_tasks,
    )


if __name__ == "__main__":
    main()
