#!/usr/bin/env bash
set -uo pipefail

# Usage:
#   export ADJUDICATOR_API_KEY="sk-xxx"
#   export JUDGE_API_KEY="${ADJUDICATOR_API_KEY}"
#   bash run_rubric_train_cd.sh
#
# Behavior:
# - Runs experiment C first, then experiment D.
# - If C fails, the script still proceeds to D.
# - Final exit code is 0 only when both C and D succeed.

: "${ADJUDICATOR_API_KEY:?Set ADJUDICATOR_API_KEY before running}"
: "${JUDGE_API_KEY:=${ADJUDICATOR_API_KEY}}"
export ADJUDICATOR_API_KEY JUDGE_API_KEY

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_ONE="${SCRIPT_DIR}/run_rubric_train.sh"

if [[ ! -f "${RUN_ONE}" ]]; then
  echo "Missing dependency: ${RUN_ONE}" >&2
  exit 1
fi

start_ts="$(date '+%Y-%m-%d %H:%M:%S')"
echo "=== Sequential rubric training start: ${start_ts} ==="
echo "=== Order: C -> D ==="

status_c=0
status_d=0

echo
echo "=== Launching experiment C ==="
bash "${RUN_ONE}" --config awm_rubric_train_c "$@"
status_c=$?
echo "=== Experiment C exit code: ${status_c} ==="

echo
echo "=== Launching experiment D ==="
bash "${RUN_ONE}" --config awm_rubric_train_d "$@"
status_d=$?
echo "=== Experiment D exit code: ${status_d} ==="

echo
echo "=== Sequential rubric training summary ==="
echo "C exit code: ${status_c}"
echo "D exit code: ${status_d}"
echo "Finished at: $(date '+%Y-%m-%d %H:%M:%S')"

if [[ ${status_c} -eq 0 && ${status_d} -eq 0 ]]; then
  exit 0
fi

exit 1
