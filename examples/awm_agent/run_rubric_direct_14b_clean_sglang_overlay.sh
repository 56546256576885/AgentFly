#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

# Usage:
#   bash run_rubric_direct_14b_clean_sglang_overlay.sh
#   bash run_rubric_direct_14b_clean_sglang_overlay.sh trainer.total_training_steps=2
#
# Clean-data 14B training with:
# - policy rollout on sglang + fa3
# - adjust/judge on sglang + fa3
# - rebuilt local sgl-kernel overlay sourced from AgentFly/package_overlay
# - training orchestration packages sourced from the existing agentfly-locked env

CONFIG_NAME="awm_rubric_direct_14b_clean_sglang_overlay"

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"

export PYTHONNOUSERSITE=1
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
TMUX_BIN="${TMUX_BIN:-/home/jovyan1/.pixi/envs/tmux/bin/tmux}"
TMUX_ENV=(env -u TERMINFO -u TERMINFO_DIRS TERM=xterm-256color)
SKIP_JUDGE_START="${SKIP_JUDGE_START:-0}"
OVERLAY_ROOT="${OVERLAY_ROOT:-/home/jovyan1/AgentFly/package_overlay/20260412_sglang_h20lean}"
TOOLCHAIN_ENV="${TOOLCHAIN_ENV:-/home/jovyan1/verl/.pixi/envs/default}"
export SGLANG_OVERLAY_ROOT="${OVERLAY_ROOT}"
export SGLANG_CUDA_HOME="${TOOLCHAIN_ENV}"
export SGLANG_CUDACXX="${TOOLCHAIN_ENV}/bin/nvcc"
export SGLANG_NINJA_BIN="${TOOLCHAIN_ENV}/bin/ninja"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
source "${SCRIPT_DIR}/setup_sglang_env.sh"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/${CONFIG_NAME}_${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
JUDGE_LOG_FILE="${RUN_DIR}/judge.log"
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
echo "=== Python: ${PYTHON_BIN} ==="
echo "=== SGLANG overlay: ${OVERLAY_ROOT} ==="

cleanup() {
  if [[ -n "${JUDGE_TMUX_SESSION:-}" ]]; then
    "${TMUX_ENV[@]}" "${TMUX_BIN}" kill-session -t "${JUDGE_TMUX_SESSION}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if [[ "${SKIP_JUDGE_START}" == "1" ]]; then
  echo "=== Skipping local judge start; expecting external judge at http://127.0.0.1:30080/v1 ==="
else
  echo "=== Starting local judge (GPU 6,7, Qwen3.5-35B-A3B, sglang+fa3) ==="
  JUDGE_TMUX_SESSION="judge_${CONFIG_NAME}_${TIMESTAMP}"
  echo "=== Judge tmux session: ${JUDGE_TMUX_SESSION} ==="
  "${TMUX_ENV[@]}" "${TMUX_BIN}" new-session -d -s "${JUDGE_TMUX_SESSION}" \
    "cd ${VERL_HOME} && CUDA_VISIBLE_DEVICES=6,7 NCCL_SOCKET_IFNAME=lo ${PYTHON_BIN} -m sglang.launch_server \
      --model-path ${SGLANG_MODEL_PATH:-/data/rubrics/models/Qwen3.5-35B-A3B} \
      --host 0.0.0.0 \
      --port 30080 \
      --nccl-port 25000 \
      --tensor-parallel-size 2 \
      --dtype bfloat16 \
      --mem-fraction-static 0.85 \
      --attention-backend fa3 \
      --trust-remote-code >> ${JUDGE_LOG_FILE} 2>&1"

  for i in $(seq 1 120); do
    sleep 5
    if curl -sf http://127.0.0.1:30080/v1/models >/dev/null 2>&1; then
      echo "Judge ready after $((i*5))s"
      break
    fi
    if ! "${TMUX_ENV[@]}" "${TMUX_BIN}" has-session -t "${JUDGE_TMUX_SESSION}" 2>/dev/null; then
      echo "ERROR: Judge process died"
      exit 1
    fi
    echo "Waiting for judge... ${i}"
  done

  if ! curl -sf http://127.0.0.1:30080/v1/models >/dev/null 2>&1; then
    echo "ERROR: Judge not ready after 600s"
    "${TMUX_ENV[@]}" "${TMUX_BIN}" kill-session -t "${JUDGE_TMUX_SESSION}" 2>/dev/null || true
    exit 1
  fi
fi

echo "=== Starting training (GPU 0-5, policy rollout on sglang+fa3) ==="
CUDA_VISIBLE_DEVICES=0,1,2,3,4,5 \
MASTER_PORT=29500 \
"${PYTHON_BIN}" -m verl.trainer.main_ppo \
  --config-path="${SCRIPT_DIR}/config" \
  --config-name="${CONFIG_NAME}" \
  trainer.experiment_name="${CONFIG_NAME}-${TIMESTAMP}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  "$@"

echo "=== Training complete, stopping judge ==="
if [[ "${SKIP_JUDGE_START}" != "1" ]]; then
  "${TMUX_ENV[@]}" "${TMUX_BIN}" kill-session -t "${JUDGE_TMUX_SESSION}" 2>/dev/null || true
fi
echo "=== Training End: $(date) ==="
