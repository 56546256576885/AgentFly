"""Analyze smoke test rollout trajectories."""
import json
import os
import re
from collections import defaultdict, Counter
from pathlib import Path

TRAJ_DIR = Path(os.getenv("TRAJ_DIR", "experiments/smoke_20260306_215154/rollout_trajectories/20260306_220030"))

def load_all_trajectories():
    records = []
    for f in sorted(TRAJ_DIR.glob("*.jsonl")):
        step = int(f.stem)
        with open(f) as fh:
            for line in fh:
                rec = json.loads(line)
                rec["_step"] = step
                records.append(rec)
    return records

def analyze(records):
    total = len(records)
    print(f"=== Total rollout samples: {total} ===\n")

    # Per-step counts
    step_counts = Counter(r["_step"] for r in records)
    for step in sorted(step_counts):
        print(f"  Step {step}: {step_counts[step]} samples")
    print()

    # ---- format_violation ----
    fv_count = sum(1 for r in records if r.get("format_violation", False))
    print(f"=== format_violation ===")
    print(f"  Violated: {fv_count}/{total} ({fv_count/total*100:.1f}%)")
    # Per-step
    for step in sorted(step_counts):
        step_recs = [r for r in records if r["_step"] == step]
        step_fv = sum(1 for r in step_recs if r.get("format_violation", False))
        print(f"  Step {step}: {step_fv}/{len(step_recs)} ({step_fv/len(step_recs)*100:.1f}%)")
    print()

    # ---- verifier_is_complete ----
    vic_count = sum(1 for r in records if r.get("verifier_is_complete", False))
    print(f"=== verifier_is_complete ===")
    print(f"  Complete: {vic_count}/{total} ({vic_count/total*100:.1f}%)")
    for step in sorted(step_counts):
        step_recs = [r for r in records if r["_step"] == step]
        step_vic = sum(1 for r in step_recs if r.get("verifier_is_complete", False))
        print(f"  Step {step}: {step_vic}/{len(step_recs)} ({step_vic/len(step_recs)*100:.1f}%)")
    print()

    # ---- FINAL_ANSWER usage ----
    fa_count = 0
    for r in records:
        response = r.get("response", "") or ""
        if "FINAL_ANSWER:" in response:
            fa_count += 1
    print(f"=== FINAL_ANSWER usage ===")
    print(f"  Used FINAL_ANSWER: {fa_count}/{total} ({fa_count/total*100:.1f}%)")
    for step in sorted(step_counts):
        step_recs = [r for r in records if r["_step"] == step]
        step_fa = sum(1 for r in step_recs if "FINAL_ANSWER:" in (r.get("response", "") or ""))
        print(f"  Step {step}: {step_fa}/{len(step_recs)} ({step_fa/len(step_recs)*100:.1f}%)")
    print()

    # ---- Reward distribution ----
    rewards = [r.get("reward", 0) for r in records]
    print(f"=== Reward distribution ===")
    print(f"  Mean: {sum(rewards)/len(rewards):.4f}")
    print(f"  Min:  {min(rewards):.4f}")
    print(f"  Max:  {max(rewards):.4f}")
    pos_count = sum(1 for r in rewards if r > 0)
    print(f"  Positive: {pos_count}/{total} ({pos_count/total*100:.1f}%)")
    for step in sorted(step_counts):
        step_recs = [r for r in records if r["_step"] == step]
        step_rewards = [r.get("reward", 0) for r in step_recs]
        step_pos = sum(1 for r in step_rewards if r > 0)
        print(f"  Step {step}: mean={sum(step_rewards)/len(step_rewards):.4f}, pos={step_pos}/{len(step_recs)}")
    print()

    # ---- Environment consistency: check scenario <-> tools ----
    # Group by scenario, check if list_tools returns consistent tool sets
    scenario_tools = defaultdict(list)
    for r in records:
        scenario = r.get("scenario_id", r.get("scenario", "unknown"))
        # Extract tool names from response if available
        tools_used = r.get("tools_available", [])
        if tools_used:
            scenario_tools[scenario].append(frozenset(tools_used))

    if scenario_tools:
        print(f"=== Environment consistency ===")
        inconsistent = 0
        for scenario, tool_sets in sorted(scenario_tools.items()):
            unique_sets = set(tool_sets)
            if len(unique_sets) > 1:
                inconsistent += 1
                print(f"  INCONSISTENT: {scenario} has {len(unique_sets)} different tool sets")
        if inconsistent == 0:
            print(f"  All {len(scenario_tools)} scenarios have consistent tool sets")
        print()

    # ---- Sample some trajectories ----
    print(f"=== Sample trajectories (first 3 from step 5) ===")
    step5 = [r for r in records if r["_step"] == 5][:3]
    for i, r in enumerate(step5):
        scenario = r.get("scenario_id", r.get("scenario", "?"))
        fv = r.get("format_violation", False)
        vic = r.get("verifier_is_complete", False)
        reward = r.get("reward", 0)
        resp = (r.get("response", "") or "")[:200]
        print(f"\n  [{i+1}] scenario={scenario} fv={fv} complete={vic} reward={reward:.4f}")
        print(f"      response (first 200 chars): {resp}")

    # ---- Available keys in records ----
    print(f"\n=== Available keys in trajectory records ===")
    all_keys = set()
    for r in records[:10]:
        all_keys.update(r.keys())
    print(f"  {sorted(all_keys)}")

if __name__ == "__main__":
    records = load_all_trajectories()
    analyze(records)
