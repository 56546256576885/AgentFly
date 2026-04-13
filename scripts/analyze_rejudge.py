#!/usr/bin/env python3
"""Analyze re-judge results: compare reward distributions across different LLM judges.

Usage:
    pixi run python analyze_rejudge.py ../results/rejudge_comparison.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import cohen_kappa_score, confusion_matrix


def load_results(path: str) -> pd.DataFrame:
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return pd.DataFrame(rows)


def detect_judges(df: pd.DataFrame) -> list[str]:
    """Find judge names from columns like '{name}_score'."""
    judges = []
    for col in df.columns:
        if col.endswith("_score") and col != "original_score":
            judges.append(col.removesuffix("_score"))
    return sorted(judges)


def print_summary(df: pd.DataFrame, judges: list[str]):
    print("\n" + "=" * 70)
    print("SUMMARY STATISTICS")
    print("=" * 70)

    header = f"{'Model':<20} {'Mean':>8} {'Median':>8} {'Std':>8} {'N':>6}"
    print(header)
    print("-" * len(header))

    # Original
    s = df["original_score"]
    print(f"{'original':<20} {s.mean():>8.3f} {s.median():>8.3f} {s.std():>8.3f} {len(s):>6d}")

    for j in judges:
        s = df[f"{j}_score"]
        print(f"{j:<20} {s.mean():>8.3f} {s.median():>8.3f} {s.std():>8.3f} {len(s):>6d}")


def print_classification_distribution(df: pd.DataFrame, judges: list[str]):
    print("\n" + "=" * 70)
    print("CLASSIFICATION DISTRIBUTION")
    print("=" * 70)

    all_models = [("original", "original_classification")] + [
        (j, f"{j}_classification") for j in judges
    ]

    for name, col in all_models:
        counts = Counter(df[col])
        total = sum(counts.values())
        print(f"\n  {name}:")
        for cls in ["Completed", "Partially Completed", "Agent Error", "Environment Error", "judge_error"]:
            n = counts.get(cls, 0)
            pct = n / total * 100 if total else 0
            bar = "#" * int(pct / 2)
            print(f"    {cls:<25} {n:>5} ({pct:>5.1f}%) {bar}")


def print_agreement(df: pd.DataFrame, judges: list[str]):
    print("\n" + "=" * 70)
    print("INTER-JUDGE AGREEMENT (Cohen's Kappa)")
    print("=" * 70)

    all_names = ["original"] + judges
    all_cols = ["original_classification"] + [f"{j}_classification" for j in judges]

    # Header
    print(f"{'':>20}", end="")
    for n in all_names:
        print(f"{n:>15}", end="")
    print()

    for i, (n1, c1) in enumerate(zip(all_names, all_cols)):
        print(f"{n1:>20}", end="")
        for j, (n2, c2) in enumerate(zip(all_names, all_cols)):
            if i == j:
                print(f"{'—':>15}", end="")
            else:
                try:
                    kappa = cohen_kappa_score(df[c1], df[c2])
                    print(f"{kappa:>15.3f}", end="")
                except Exception:
                    print(f"{'N/A':>15}", end="")
        print()


def print_disagreements(df: pd.DataFrame, judges: list[str], top_n: int = 10):
    print("\n" + "=" * 70)
    print(f"TOP {top_n} DISAGREEMENT EXAMPLES")
    print("=" * 70)

    all_cls_cols = ["original_classification"] + [f"{j}_classification" for j in judges]

    # Find rows where not all classifications agree
    def n_unique(row):
        vals = [row[c] for c in all_cls_cols]
        return len(set(vals))

    df["_n_disagree"] = df.apply(n_unique, axis=1)
    disagreed = df[df["_n_disagree"] > 1].head(top_n)

    if disagreed.empty:
        print("  All judges agree on every sample!")
        return

    for _, row in disagreed.iterrows():
        print(f"\n  uid={row['uid']}  scenario={row['scenario']}")
        print(f"    original: {row['original_classification']} (score={row['original_score']:.2f})")
        for j in judges:
            print(f"    {j}: {row[f'{j}_classification']} (score={row[f'{j}_score']:.2f})")

    df.drop(columns=["_n_disagree"], inplace=True)


def plot_distributions(df: pd.DataFrame, judges: list[str], output_dir: str):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_names = ["original"] + judges
    all_score_cols = ["original_score"] + [f"{j}_score" for j in judges]
    all_cls_cols = ["original_classification"] + [f"{j}_classification" for j in judges]
    colors = plt.cm.Set2(np.linspace(0, 1, len(all_names)))

    # --- 1. Score histogram ---
    fig, ax = plt.subplots(figsize=(10, 5))
    bins = np.linspace(-0.1, 1.1, 25)
    for name, col, color in zip(all_names, all_score_cols, colors):
        ax.hist(df[col], bins=bins, alpha=0.5, label=name, color=color, edgecolor="white")
    ax.set_xlabel("Reward Score")
    ax.set_ylabel("Count")
    ax.set_title("Reward Score Distribution by Judge Model")
    ax.legend()
    fig.tight_layout()
    path = output_dir / "score_distribution.png"
    fig.savefig(path, dpi=150)
    print(f"\n  Saved: {path}")
    plt.close(fig)

    # --- 2. Classification bar chart ---
    categories = ["Completed", "Partially Completed", "Agent Error", "Environment Error"]
    fig, ax = plt.subplots(figsize=(10, 5))
    x = np.arange(len(categories))
    width = 0.8 / len(all_names)

    for i, (name, col) in enumerate(zip(all_names, all_cls_cols)):
        counts = Counter(df[col])
        vals = [counts.get(c, 0) for c in categories]
        ax.bar(x + i * width, vals, width, label=name, color=colors[i])

    ax.set_xticks(x + width * (len(all_names) - 1) / 2)
    ax.set_xticklabels(categories, rotation=15)
    ax.set_ylabel("Count")
    ax.set_title("Classification Distribution by Judge Model")
    ax.legend()
    fig.tight_layout()
    path = output_dir / "classification_distribution.png"
    fig.savefig(path, dpi=150)
    print(f"  Saved: {path}")
    plt.close(fig)

    # --- 3. Confusion matrices ---
    for j in judges:
        fig, ax = plt.subplots(figsize=(6, 5))
        labels = sorted(set(df["original_classification"]) | set(df[f"{j}_classification"]))
        cm = confusion_matrix(df["original_classification"], df[f"{j}_classification"], labels=labels)
        im = ax.imshow(cm, cmap="Blues")
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
        ax.set_yticks(range(len(labels)))
        ax.set_yticklabels(labels, fontsize=8)
        ax.set_xlabel(j)
        ax.set_ylabel("original")
        ax.set_title(f"Confusion: original vs {j}")
        for ii in range(len(labels)):
            for jj in range(len(labels)):
                ax.text(jj, ii, str(cm[ii, jj]), ha="center", va="center", fontsize=9)
        fig.colorbar(im, ax=ax)
        fig.tight_layout()
        path = output_dir / f"confusion_original_vs_{j}.png"
        fig.savefig(path, dpi=150)
        print(f"  Saved: {path}")
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description="Analyze re-judge comparison results")
    parser.add_argument("input", help="Path to rejudge_comparison.jsonl")
    parser.add_argument("--output-dir", default=None, help="Dir for PNG plots (default: same as input)")
    parser.add_argument("--top-n", type=int, default=10, help="Number of disagreement examples to show")
    args = parser.parse_args()

    output_dir = args.output_dir or str(Path(args.input).parent / "plots")

    df = load_results(args.input)
    judges = detect_judges(df)

    if not judges:
        print("ERROR: No judge columns found. Expected columns like '{name}_score'.")
        sys.exit(1)

    print(f"Loaded {len(df)} results, judges: {judges}")

    print_summary(df, judges)
    print_classification_distribution(df, judges)
    print_agreement(df, judges)
    print_disagreements(df, judges, args.top_n)
    plot_distributions(df, judges, output_dir)

    print(f"\nAll plots saved to: {output_dir}")


if __name__ == "__main__":
    main()
