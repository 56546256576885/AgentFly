#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

# Usage:
#   export ADJUDICATOR_API_KEY="sk-xxx"
#   export JUDGE_API_KEY="sk-xxx"
#   bash run_rubric_train.sh --config awm_rubric_train_a
#   bash run_rubric_train.sh --config awm_rubric_smoke

CONFIG_NAME="awm_rubric_train_a"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) CONFIG_NAME="$2"; shift 2 ;;
    *) break ;;
  esac
done

# API keys (must be exported before running)
: "${ADJUDICATOR_API_KEY:?Set ADJUDICATOR_API_KEY before running}"
: "${JUDGE_API_KEY:=${ADJUDICATOR_API_KEY}}"
export ADJUDICATOR_API_KEY JUDGE_API_KEY

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"

# CUDA toolkit paths (required by sglang)
CUDA_ENV="/home/jovyan1/verl/.pixi/envs/default"
export CUDA_HOME="${CUDA_ENV}"
export CUDACXX="${CUDA_ENV}/bin/nvcc"
export NINJA_BIN="${CUDA_ENV}/bin/ninja"
export NINJA="${NINJA_BIN}"
export CMAKE_MAKE_PROGRAM="${NINJA_BIN}"
export PATH="${CUDA_ENV}/bin:${PATH}"

# nvidia pip wheel libs
NVIDIA_SITE="/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/lib/python3.12/site-packages/nvidia"
if [[ -d "${NVIDIA_SITE}" ]]; then
  EXTRA_LD=""
  for lib_dir in "${NVIDIA_SITE}"/*/lib; do
    [[ -d "${lib_dir}" ]] && EXTRA_LD="${EXTRA_LD}:${lib_dir}"
  done
  export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}${EXTRA_LD}"
fi

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/${CONFIG_NAME}_${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

export VERL_LOGGING_LEVEL=INFO
export SWANLAB_MODE="${SWANLAB_MODE:-cloud}"
export SWANLAB_LOG_DIR="${RUN_DIR}/swanlog"
export SWANLAB_API_KEY="${SWANLAB_API_KEY:-pE4FhAyzG8GiOfyTCLbAe}"
export SWANLAB_PROJECT="${SWANLAB_PROJECT:-agentworld}"
mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

echo "=== Training Start: $(date) ==="
echo "=== Config: ${CONFIG_NAME} ==="
echo "=== Run Dir: ${RUN_DIR} ==="

"${PYTHON_BIN}" -m verl.trainer.main_ppo \
  --config-path="${SCRIPT_DIR}/config" \
  --config-name="${CONFIG_NAME}" \
  trainer.experiment_name="${CONFIG_NAME}-${TIMESTAMP}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  custom_reward_function.reward_kwargs.adjudicator_api_key="${ADJUDICATOR_API_KEY}" \
  custom_reward_function.reward_kwargs.judge_api_key="${JUDGE_API_KEY}" \
  "$@"

echo "=== Training End: $(date) ==="
