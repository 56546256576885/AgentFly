#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
export PYTHONNOUSERSITE=1
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source "${SCRIPT_DIR}/setup_sglang_env.sh"

CONFIG_PATH="${CONFIG_PATH:-"${SCRIPT_DIR}/config"}"
CONFIG_NAME="${CONFIG_NAME:-awm_train}"
CONFIG_FILE="${CONFIG_PATH}/${CONFIG_NAME}.yaml"

if [[ ! -f "${CONFIG_FILE}" ]]; then
  echo "Config file not found: ${CONFIG_FILE}" >&2
  exit 1
fi

get_cfg_value() {
  local key="$1"
  local default_value="$2"
  "${PYTHON_BIN}" - "${CONFIG_FILE}" "${key}" "${default_value}" <<'PY'
import sys
from omegaconf import OmegaConf

cfg_path, key, default = sys.argv[1], sys.argv[2], sys.argv[3]
cfg = OmegaConf.load(cfg_path)
value = OmegaConf.select(cfg, key, default=default)
if value is None:
    value = default
print(value)
PY
}

# ── Experiment directory: one folder per run ──
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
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
echo "=== Config: ${CONFIG_NAME} ==="
echo "=== Note: AWM servers are managed by ServerPoolManager (no manual start needed) ==="

TRAINING_MODE="$(get_cfg_value "trainer.training_mode" "sync")"
MODULE="verl.trainer.main_ppo"
MODE_OVERRIDES=()

if [[ "${TRAINING_MODE}" == "one_step_async" ]]; then
  MODULE="verl.experimental.one_step_off_policy.main_ppo"
  ONE_STEP_TRAINER_NNODES="$(get_cfg_value "one_step_async.trainer.nnodes" "1")"
  ONE_STEP_TRAINER_GPUS="$(get_cfg_value "one_step_async.trainer.n_gpus_per_node" "2")"
  ONE_STEP_ROLLOUT_NNODES="$(get_cfg_value "one_step_async.rollout.nnodes" "1")"
  ONE_STEP_ROLLOUT_GPUS="$(get_cfg_value "one_step_async.rollout.n_gpus_per_node" "2")"

  MODE_OVERRIDES+=(
    "actor_rollout_ref.hybrid_engine=False"
    "actor_rollout_ref.rollout.free_cache_engine=False"
    "actor_rollout_ref.rollout.calculate_log_probs=True"
    "trainer.nnodes=${ONE_STEP_TRAINER_NNODES}"
    "trainer.n_gpus_per_node=${ONE_STEP_TRAINER_GPUS}"
    "++rollout.nnodes=${ONE_STEP_ROLLOUT_NNODES}"
    "++rollout.n_gpus_per_node=${ONE_STEP_ROLLOUT_GPUS}"
  )
elif [[ "${TRAINING_MODE}" != "sync" ]]; then
  echo "Unsupported trainer.training_mode='${TRAINING_MODE}', expected 'sync' or 'one_step_async'" >&2
  exit 1
fi

echo "=== Training Mode: ${TRAINING_MODE} ==="
echo "=== Entry Module: ${MODULE} ==="
echo "=== Resume Mode: $(get_cfg_value "trainer.resume_mode" "disable") ==="
echo "=== Resume Path: $(get_cfg_value "trainer.resume_from_path" "null") ==="
echo "=== Total Training Steps: $(get_cfg_value "trainer.total_training_steps" "0") ==="

"${PYTHON_BIN}" -m "${MODULE}" \
  --config-path="${CONFIG_PATH}" \
  --config-name="${CONFIG_NAME}" \
  trainer.experiment_name="${EXPERIMENT_NAME:-awm-grpo}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  "${MODE_OVERRIDES[@]}" \
  "$@"

echo "=== End Time: $(date) ==="
