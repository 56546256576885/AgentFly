#!/usr/bin/env python3
"""
生成实验 A (32 tasks) 和实验 B (64 tasks) 的训练 parquet 文件。

数据来源: /home/jovyan1/rubric_env/outputs/rubric_scale/
- 共 66 个目录，其中 64 个有可用的 report.json + rubrics
- 2 个重名 scenario (communication_messaging_1, content_creation_and_management_1)，
  各有一个无 report 的版本 + 一个可用版本，去重后恰好 64 个独立 task

实验设计:
- A: 前 32 个 task，每个复制 8 份 = 256 行
- B: 全部 64 个 task，每个复制 4 份 = 256 行
- 两组数据互斥的新增 32 tasks 在 B 中，便于对比数据多样性的影响

输出:
- datasets/exp_a_32tasks/awm_rubric_a_32tasks.parquet  (256 行)
- datasets/exp_a_32tasks/README.md
- datasets/exp_b_64tasks/awm_rubric_b_64tasks.parquet  (256 行)
- datasets/exp_b_64tasks/README.md
"""

import json
import hashlib
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RUBRIC_SCALE_DIR = Path("/home/jovyan1/rubric_env/outputs/rubric_scale")
# 用现有 parquet 作为 schema 参考
REFERENCE_PARQUET = Path("/home/jovyan1/AgentFly/examples/awm_agent/datasets/awm_rubric_256tasks.parquet")
OUTPUT_BASE = Path("/home/jovyan1/AgentFly/examples/awm_agent/datasets")

# AWM 原生 verifier 数据 (用于 switch 兼容)
GEN_VERIFIER_DIR = Path("/home/jovyan1/AgentFly/data/awm/gen_verifier")

# 系统 prompt 模板 (和现有 parquet 保持一致)
SYSTEM_PROMPT = (
    "# MCP Tools\n\n"
    "You are at a MCP environment. You need to call MCP tools to assist with the user query. "
    "At each step, you can only call one function. You have already logged in, and your user id is 1 if required for the MCP tool.\n\n"
    "You are provided with TWO functions within <tools></tools> XML tags:\n"
    "<tools>\n"
    "1. list_tools\n"
    "    - Description: List all available MCP tools for the current environment to help you finish the user task.\n"
    "    - Arguments: None\n"
    "    - Output: A list of MCP environment-specific tools and their descriptions\n\n"
    "2. call_tool\n"
    "    - Description: Call a MCP environment-specific tool\n"
    "    - Arguments:\n"
    "        - tool_name: str, required, the tool name in the list_tools output\n"
    "        - arguments: str, required, the arguments for calling <tool_name>. "
    "You must pass a valid JSON string without any markdown fences or additional commentary. "
    "This JSON str will be parsed by the tool and executed. "
    "You can pass an empty JSON str if no arguments are required by <tool_name>.\n"
    "    - Output: The result of the <tool_name> tool call\n"
    "</tools>\n\n"
    "You should always call list_tools function first to get the available tools, and should only call it once. "
    "You should always directly output the answer or summary at the final step instead of calling any function.\n\n"
    "For each function call, return a json object with function name and arguments within "
    "<tool_call></tool_call> XML tags:\n"
    '<tool_call>\n{"name": <function-name>, "arguments": <args-json-object>}\n</tool_call>\n\n'
    "Example Function Call #1:\n"
    '<tool_call>\n{"name": "list_tools", "arguments": null}\n</tool_call>\n\n'
    "Example Function Call #2:\n"
    '<tool_call>\n{"name": "call_tool", "arguments": {"tool_name": "get_weather", "arguments": '
    '"{\\\\"city\\\\": \\\\"Beijing\\\\"}"}}\n</tool_call>'
)


def load_gen_verifier(scenario: str, task_idx: int) -> dict | None:
    """尝试加载 AWM 原生 verifier (用于 switch 兼容)"""
    jsonl_path = GEN_VERIFIER_DIR / f"{scenario}.jsonl"
    if not jsonl_path.exists():
        return None
    with open(jsonl_path) as f:
        for line in f:
            obj = json.loads(line)
            if obj.get("task_idx") == task_idx:
                return obj
    return None


def load_rubric_scale_tasks() -> list[dict]:
    """加载 rubric_scale 下所有可用 task，去重，按 scenario 名排序"""
    tasks = []
    seen_scenarios = set()

    for d in sorted(RUBRIC_SCALE_DIR.iterdir()):
        if not d.is_dir():
            continue
        report_path = d / "report.json"
        if not report_path.exists():
            continue

        with open(report_path) as f:
            report = json.load(f)

        rubrics = report.get("rubrics", [])
        if not rubrics:
            continue

        scenario = report.get("scenario", "")
        task_index = report.get("task_index", 0)

        # 去重: 同一 scenario 只取第一个
        scenario_key = f"{scenario}_task_{task_index}"
        if scenario_key in seen_scenarios:
            continue
        seen_scenarios.add(scenario_key)

        # 计算 report hash
        report_bytes = report_path.read_bytes()
        report_hash = f"sha256:{hashlib.sha256(report_bytes).hexdigest()}"

        # 构建 rubric 列表 (和现有 parquet 格式一致)
        rubric_list = []
        for rb in rubrics:
            rubric_list.append({
                "adjudication_mode": rb.get("adjudication_mode", ""),
                "description": rb.get("description", ""),
                "rubric_id": rb.get("rubric_id", ""),
                "rubric_type": rb.get("rubric_type", ""),
                "verifier_code": rb.get("verifier_code", ""),
                "verifier_function": rb.get("verifier_function", ""),
            })

        task_text = report.get("task", "")

        # 尝试加载 AWM 原生 verifier
        gen_v = load_gen_verifier(scenario, task_index)

        tasks.append({
            "scenario": scenario,
            "task": task_text,
            "task_index": task_index,
            "rubrics": rubric_list,
            "report_path": str(report_path),
            "report_hash": report_hash,
            "rubric_ids": [r["rubric_id"] for r in rubric_list],
            "dir_name": d.name,
            "gen_verifier": gen_v,
        })

    # 按 scenario 名排序保证稳定性
    tasks.sort(key=lambda t: t["scenario"])
    return tasks


def task_to_row(task: dict) -> dict:
    """将单个 task 转为 parquet 行格式"""
    scenario = task["scenario"]
    task_text = task["task"]
    task_idx = task["task_index"]

    # prompt
    prompt = [
        {"content": SYSTEM_PROMPT, "role": "system"},
        {"content": f"Scenario: {scenario}\nTask[{task_idx}]: {task_text}", "role": "user"},
    ]

    # extra_info
    extra_info = {
        "rubric_env_rubrics": np.array(task["rubrics"], dtype=object),
        "rubric_env_source": {
            "report_hash": task["report_hash"],
            "report_path": task["report_path"],
            "rubric_count": len(task["rubrics"]),
            "rubric_ids": np.array(task["rubric_ids"], dtype=object),
            "run_id": task["dir_name"].split("_")[0] if "_" in task["dir_name"] else task["dir_name"],
            "scenario": scenario,
            "task_index": task_idx,
        },
        "scenario": scenario,
        "task": task_text,
        "task_idx": task_idx,
    }

    # 如果有 AWM 原生 verifier，也加上 (switch 兼容)
    gen_v = task.get("gen_verifier")
    if gen_v:
        extra_info["verifier_code"] = gen_v.get("verifier_code", "")
        extra_info["verifier_failure_criteria"] = gen_v.get("verifier_failure_criteria", "")
        extra_info["verifier_reasoning"] = gen_v.get("verifier_reasoning", "")
        extra_info["verifier_success_criteria"] = gen_v.get("verifier_success_criteria", "")

    # interaction_kwargs
    interaction_kwargs = {
        "name": "awm_interaction",
        "scenario": scenario,
        "task": task_text,
        "task_idx": task_idx,
    }
    if gen_v:
        interaction_kwargs["verifier_code"] = gen_v.get("verifier_code", "")

    return {
        "prompt": prompt,
        "data_source": "awm_agent",
        "ability": "tool_use",
        "reward_model": {
            "ground_truth": task_text,
            "style": "rule",
        },
        "extra_info": extra_info,
        "interaction_kwargs": interaction_kwargs,
    }


def generate_parquet(tasks: list[dict], repeats: int, output_path: Path):
    """生成 parquet: 每个 task 重复 repeats 次"""
    rows = []
    for task in tasks:
        row = task_to_row(task)
        for _ in range(repeats):
            rows.append(row)

    df = pd.DataFrame(rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(output_path, index=False)
    print(f"  -> {output_path} ({len(df)} rows, {len(tasks)} unique tasks x {repeats} repeats)")


def write_readme(output_dir: Path, exp_name: str, num_tasks: int, repeats: int,
                 task_list: list[dict], total_rows: int):
    """写清晰的 README"""
    readme = f"""# {exp_name}

## 概述
- **独立 task 数**: {num_tasks}
- **每 task 重复次数**: {repeats}
- **总行数**: {total_rows}
- **数据来源**: /home/jovyan1/rubric_env/outputs/rubric_scale/
- **生成时间**: 使用 generate_rubric_scale_parquets.py 生成

## 训练参数匹配
- train_batch_size=64, 每 epoch {total_rows}÷64={total_rows//64} 步
- total_training_steps=60, total_epochs=100 → 实际跑 60 步后停止

## Task 列表
| # | Scenario | Rubric 数 | Adjudication Modes |
|---|----------|-----------|-------------------|
"""
    for i, t in enumerate(task_list, 1):
        modes = set(r["adjudication_mode"] for r in t["rubrics"])
        modes_str = ", ".join(sorted(modes))
        readme += f"| {i} | {t['scenario']} | {len(t['rubrics'])} | {modes_str} |\n"

    readme_path = output_dir / "README.md"
    readme_path.write_text(readme)
    print(f"  -> {readme_path}")


def main():
    print("Loading rubric_scale tasks...")
    all_tasks = load_rubric_scale_tasks()
    print(f"Found {len(all_tasks)} unique tasks (after dedup)\n")

    if len(all_tasks) < 64:
        print(f"WARNING: Only {len(all_tasks)} tasks available, need 64!")
        sys.exit(1)

    tasks_a = all_tasks[:32]  # 前 32 个
    tasks_b = all_tasks[:64]  # 全部 64 个 (A 是 B 的子集)

    # 实验 A: 32 tasks x 8 repeats = 256 rows
    print("=== Experiment A (32 tasks) ===")
    out_a = OUTPUT_BASE / "exp_a_32tasks"
    generate_parquet(tasks_a, repeats=8, output_path=out_a / "awm_rubric_a_32tasks.parquet")
    write_readme(out_a, "Experiment A - 32 Tasks", 32, 8, tasks_a, 256)

    # 实验 B: 64 tasks x 4 repeats = 256 rows
    print("\n=== Experiment B (64 tasks) ===")
    out_b = OUTPUT_BASE / "exp_b_64tasks"
    generate_parquet(tasks_b, repeats=4, output_path=out_b / "awm_rubric_b_64tasks.parquet")
    write_readme(out_b, "Experiment B - 64 Tasks", 64, 4, tasks_b, 256)

    # 打印 A 独有 vs B 新增的 tasks
    a_scenarios = set(t["scenario"] for t in tasks_a)
    b_only = [t for t in tasks_b if t["scenario"] not in a_scenarios]
    print(f"\n=== 对比 ===")
    print(f"A: {len(tasks_a)} tasks (前 32 个)")
    print(f"B: {len(tasks_b)} tasks (全部 64 个, 包含 A 的 32 个 + 新增 {len(b_only)} 个)")
    print(f"B 相比 A 新增的 scenarios: {[t['scenario'] for t in b_only]}")


if __name__ == "__main__":
    main()
