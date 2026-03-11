#!/usr/bin/env bash
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source /home/jovyan/AgentFly/examples/awm_agent/setup_sglang_env.sh

# ── Experiment directory: one folder per run ──
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

# Optional SwanLab settings (set SWANLAB_API_KEY in shell or command line).
export SWANLAB_MODE="${SWANLAB_MODE:-cloud}"
export SWANLAB_LOG_DIR="${RUN_DIR}/swanlog"

# Ensure AWM runtime directories exist (server pool manages processes automatically)
mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

echo "=== Start Time: $(date) ==="
echo "=== Run Dir: ${RUN_DIR} ==="
echo "=== VERL_HOME: ${VERL_HOME} ==="
CONFIG_NAME="${CONFIG_NAME:-awm_grpo}"
echo "=== Config: ${CONFIG_NAME} ==="
echo "=== Note: AWM servers are managed by ServerPoolManager (no manual start needed) ==="

"${PYTHON_BIN}" -m verl.trainer.main_ppo \
  --config-path=/home/jovyan/AgentFly/examples/awm_agent/config \
  --config-name="${CONFIG_NAME}" \
  trainer.experiment_name="${EXPERIMENT_NAME:-awm-grpo}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  "$@"

echo "=== End Time: $(date) ==="
