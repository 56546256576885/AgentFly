#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source "${SCRIPT_DIR}/setup_sglang_env.sh"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/smoke_${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

export SWANLAB_MODE="${SWANLAB_MODE:-cloud}"
export SWANLAB_LOG_DIR="${RUN_DIR}/swanlog"
export VERL_LOGGING_LEVEL=INFO

mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

echo "=== Smoke Test Start: $(date) ==="
echo "=== Run Dir: ${RUN_DIR} ==="

"${PYTHON_BIN}" -m verl.trainer.main_ppo \
  --config-path="${SCRIPT_DIR}/config" \
  --config-name=awm_smoke \
  trainer.experiment_name="awm-10sc-smoke-${TIMESTAMP}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  "$@"

echo "=== Smoke Test End: $(date) ==="
