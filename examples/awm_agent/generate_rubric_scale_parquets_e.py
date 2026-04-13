#!/usr/bin/env python3
"""
在不改动现有 A/B/C/D 数据集的前提下，基于当前已落盘的 D 数据集继续扩展生成
嵌套的 E 数据集，用于观察数据规模扩展效果。

嵌套关系:
- A: 现有 32 unique tasks x 8 repeats = 256 rows
- B: 现有 64 unique tasks x 4 repeats = 256 rows
- C: 现有 128 unique tasks x 2 repeats = 256 rows
- D: 现有 256 unique tasks x 1 repeat = 256 rows
- E: 现有 D 的 256 tasks + 256 个新 tasks = 512 unique tasks x 1 repeat = 512 rows

说明:
- 现有 A/B/C/D 被视为“已使用”的固定基线，不会被本脚本重写。
- E 从当前 D 的 parquet 读取种子 task，确保严格包含当前 D。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

import generate_rubric_scale_parquets as base
from generate_rubric_scale_parquets_cd import _task_key, load_unique_keys_from_parquet, write_nested_readme


OUTPUT_BASE = Path("/home/jovyan1/AgentFly/examples/awm_agent/datasets")
D_PARQUET = OUTPUT_BASE / "exp_d_256tasks" / "awm_rubric_d_256tasks.parquet"
E_OUTPUT = OUTPUT_BASE / "exp_e_512tasks"


def main() -> None:
    print("Loading current D seed...")
    d_keys = load_unique_keys_from_parquet(D_PARQUET)

    if len(d_keys) != 256:
        raise RuntimeError(f"Expected 256 unique tasks in D, got {len(d_keys)}")

    print("Loading rubric_scale pool...")
    all_tasks = base.load_rubric_scale_tasks()
    task_index = {_task_key(task): task for task in all_tasks}

    missing_d = [key for key in d_keys if key not in task_index]
    if missing_d:
        raise RuntimeError(f"Some existing D tasks are missing from rubric_scale: {missing_d}")

    tasks_d = [task_index[key] for key in d_keys]
    used_d = set(d_keys)

    remaining_after_d = [task for task in all_tasks if _task_key(task) not in used_d]
    if len(remaining_after_d) < 256:
        raise RuntimeError(
            f"Need at least 256 new tasks beyond D to build E, only found {len(remaining_after_d)}"
        )

    tasks_e = tasks_d + remaining_after_d[:256]
    if len(tasks_e) != 512:
        raise RuntimeError(f"Expected 512 tasks for E, got {len(tasks_e)}")

    print("=== Experiment E (512 tasks; contains current D) ===")
    base.generate_parquet(tasks_e, repeats=1, output_path=E_OUTPUT / "awm_rubric_e_512tasks.parquet")
    write_nested_readme(
        E_OUTPUT,
        exp_name="Experiment E - 512 Tasks",
        num_tasks=512,
        repeats=1,
        task_list=tasks_e,
        total_rows=512,
        relation_note="E = current D (256 tasks) + 256 new tasks",
        new_task_count=256,
        unused_available_count=len(all_tasks) - len(tasks_e),
    )

    e_only = tasks_e[256:]
    print("\n=== Summary ===")
    print(f"E total tasks: {len(tasks_e)} (D seed 256 + new {len(e_only)})")
    print(f"Unused available tasks after E: {len(all_tasks) - len(tasks_e)}")
    print("First 10 newly added E scenarios:", [task["scenario"] for task in e_only[:10]])


if __name__ == "__main__":
    main()
