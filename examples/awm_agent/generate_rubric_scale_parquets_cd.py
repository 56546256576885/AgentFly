#!/usr/bin/env python3
"""
在不改动现有 A/B 数据集的前提下，基于当前已落盘的 B 数据集继续扩展生成
嵌套的 C / D 数据集，用于观察数据规模扩展效果。

嵌套关系:
- A: 现有 32 unique tasks x 8 repeats = 256 rows
- B: 现有 64 unique tasks x 4 repeats = 256 rows
- C: 现有 B 的 64 tasks + 64 个新 tasks = 128 unique tasks x 2 repeats = 256 rows
- D: 现有 C 的 128 tasks + 128 个新 tasks = 256 unique tasks x 1 repeat = 256 rows

说明:
- 现有 A/B 被视为“已使用”的固定基线，不会被本脚本重写。
- 追加的新 tasks 从当前 rubric_scale 的可用 task 池中按稳定顺序选取，
  且显式排除现有 B 中已经使用过的任务。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

import generate_rubric_scale_parquets as base


OUTPUT_BASE = Path("/home/jovyan1/AgentFly/examples/awm_agent/datasets")
A_PARQUET = OUTPUT_BASE / "exp_a_32tasks" / "awm_rubric_a_32tasks.parquet"
B_PARQUET = OUTPUT_BASE / "exp_b_64tasks" / "awm_rubric_b_64tasks.parquet"
C_OUTPUT = OUTPUT_BASE / "exp_c_128tasks"
D_OUTPUT = OUTPUT_BASE / "exp_d_256tasks"


def _task_key(task: dict) -> tuple[str, int]:
    return str(task["scenario"]), int(task["task_index"])


def load_unique_keys_from_parquet(parquet_path: Path) -> list[tuple[str, int]]:
    """Load unique (scenario, task_idx) keys from an existing parquet in row order."""
    if not parquet_path.exists():
        raise FileNotFoundError(f"Missing parquet: {parquet_path}")

    df = pd.read_parquet(parquet_path, columns=["extra_info"])
    keys: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for extra in df["extra_info"]:
        key = (str(extra["scenario"]), int(extra["task_idx"]))
        if key in seen:
            continue
        seen.add(key)
        keys.append(key)
    return keys


def write_nested_readme(
    output_dir: Path,
    *,
    exp_name: str,
    num_tasks: int,
    repeats: int,
    task_list: list[dict],
    total_rows: int,
    relation_note: str,
    new_task_count: int,
    unused_available_count: int,
) -> None:
    readme = f"""# {exp_name}

## 概述
- **独立 task 数**: {num_tasks}
- **每 task 重复次数**: {repeats}
- **总行数**: {total_rows}
- **数据来源**: /home/jovyan1/rubric_env/outputs/rubric_scale/
- **构造方式**: 基于现有 A/B 扩展，保持嵌套关系

## 嵌套关系
- {relation_note}
- 本次新增 task 数: {new_task_count}
- 当前可用但未纳入本实验的剩余 task 数: {unused_available_count}

## 训练参数匹配
- train_batch_size=64, 每 epoch {total_rows}÷64={total_rows // 64} 步
- total_training_steps=60, total_epochs=100 → 实际跑 60 步后停止

## Task 列表
| # | Scenario | Task Index | Rubric 数 | Adjudication Modes |
|---|----------|------------|-----------|-------------------|
"""
    for i, task in enumerate(task_list, 1):
        modes = sorted(set(r["adjudication_mode"] for r in task["rubrics"]))
        readme += (
            f"| {i} | {task['scenario']} | {task['task_index']} | "
            f"{len(task['rubrics'])} | {', '.join(modes)} |\n"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    readme_path = output_dir / "README.md"
    readme_path.write_text(readme, encoding="utf-8")
    print(f"  -> {readme_path}")


def main() -> None:
    print("Loading current A/B seeds...")
    a_keys = load_unique_keys_from_parquet(A_PARQUET)
    b_keys = load_unique_keys_from_parquet(B_PARQUET)

    if len(a_keys) != 32:
        raise RuntimeError(f"Expected 32 unique tasks in A, got {len(a_keys)}")
    if len(b_keys) != 64:
        raise RuntimeError(f"Expected 64 unique tasks in B, got {len(b_keys)}")
    if not set(a_keys).issubset(set(b_keys)):
        raise RuntimeError("Current A is not a subset of current B; aborting.")

    print("Loading rubric_scale pool...")
    all_tasks = base.load_rubric_scale_tasks()
    task_index = {_task_key(task): task for task in all_tasks}

    missing_b = [key for key in b_keys if key not in task_index]
    if missing_b:
        raise RuntimeError(f"Some existing B tasks are missing from rubric_scale: {missing_b}")

    tasks_b = [task_index[key] for key in b_keys]
    used_b = set(b_keys)

    remaining_after_b = [task for task in all_tasks if _task_key(task) not in used_b]
    if len(remaining_after_b) < 192:
        raise RuntimeError(
            f"Need at least 192 new tasks beyond B to build C/D, only found {len(remaining_after_b)}"
        )

    tasks_c = tasks_b + remaining_after_b[:64]
    used_c = {_task_key(task) for task in tasks_c}
    remaining_after_c = [task for task in all_tasks if _task_key(task) not in used_c]
    tasks_d = tasks_c + remaining_after_c[:128]

    if len(tasks_c) != 128:
        raise RuntimeError(f"Expected 128 tasks for C, got {len(tasks_c)}")
    if len(tasks_d) != 256:
        raise RuntimeError(f"Expected 256 tasks for D, got {len(tasks_d)}")

    print("=== Experiment C (128 tasks; contains current B) ===")
    base.generate_parquet(tasks_c, repeats=2, output_path=C_OUTPUT / "awm_rubric_c_128tasks.parquet")
    write_nested_readme(
        C_OUTPUT,
        exp_name="Experiment C - 128 Tasks",
        num_tasks=128,
        repeats=2,
        task_list=tasks_c,
        total_rows=256,
        relation_note="C = existing B (64 tasks) + 64 new tasks",
        new_task_count=64,
        unused_available_count=len(all_tasks) - len(tasks_c),
    )

    print("\n=== Experiment D (256 tasks; contains current C) ===")
    base.generate_parquet(tasks_d, repeats=1, output_path=D_OUTPUT / "awm_rubric_d_256tasks.parquet")
    write_nested_readme(
        D_OUTPUT,
        exp_name="Experiment D - 256 Tasks",
        num_tasks=256,
        repeats=1,
        task_list=tasks_d,
        total_rows=256,
        relation_note="D = current C (128 tasks) + 128 new tasks",
        new_task_count=128,
        unused_available_count=len(all_tasks) - len(tasks_d),
    )

    c_only = tasks_c[64:]
    d_only = tasks_d[128:]
    print("\n=== Summary ===")
    print("A/B kept unchanged.")
    print(f"C total tasks: {len(tasks_c)} (B seed 64 + new {len(c_only)})")
    print(f"D total tasks: {len(tasks_d)} (C seed 128 + new {len(d_only)})")
    print(f"Unused available tasks after D: {len(all_tasks) - len(tasks_d)}")
    print("First 10 newly added C scenarios:", [task["scenario"] for task in c_only[:10]])
    print("First 10 newly added D scenarios:", [task["scenario"] for task in d_only[:10]])


if __name__ == "__main__":
    main()
