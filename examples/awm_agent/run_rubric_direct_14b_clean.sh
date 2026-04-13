#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

# Usage:
#   bash run_rubric_direct_14b_clean.sh
#   bash run_rubric_direct_14b_clean.sh trainer.total_training_steps=2  # smoke test
#
# Qwen3-14B on clean data (507 tasks), 6 GPUs training + 2 GPUs local judge

CONFIG_NAME="awm_rubric_direct_14b_clean"

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
TMUX_BIN="${TMUX_BIN:-/home/jovyan1/.pixi/envs/tmux/bin/tmux}"
TMUX_ENV=(env -u TERMINFO -u TERMINFO_DIRS TERM=xterm-256color)
SKIP_JUDGE_START="${SKIP_JUDGE_START:-0}"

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
JUDGE_LOG_FILE="${RUN_DIR}/judge.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

export VERL_LOGGING_LEVEL=INFO
export SWANLAB_MODE="${SWANLAB_MODE:-cloud}"
export SWANLAB_LOG_DIR="${RUN_DIR}/swanlog"
export SWANLAB_API_KEY="${SWANLAB_API_KEY:-pE4FhAyzG8GiOfyTCLbAe}"
export SWANLAB_PROJECT="${SWANLAB_PROJECT:-agentworld}"
export VLLM_USE_V1=1
mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

echo "=== Training Start: $(date) ==="
echo "=== Config: ${CONFIG_NAME} ==="
echo "=== Run Dir: ${RUN_DIR} ==="

# Cleanup on exit
cleanup() {
  if [[ -n "${JUDGE_TMUX_SESSION:-}" ]]; then
    "${TMUX_ENV[@]}" "${TMUX_BIN}" kill-session -t "${JUDGE_TMUX_SESSION}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# Step 1: Start local judge on GPU 6,7 (Qwen3.5-35B-A3B, tp=2)
if [[ "${SKIP_JUDGE_START}" == "1" ]]; then
  echo "=== Skipping local judge start; expecting external judge at http://127.0.0.1:30080/v1 ==="
else
  echo "=== Starting local judge (GPU 6,7, Qwen3.5-35B-A3B) ==="
  JUDGE_TMUX_SESSION="judge_${CONFIG_NAME}_${TIMESTAMP}"
  echo "=== Judge tmux session: ${JUDGE_TMUX_SESSION} ==="
  "${TMUX_ENV[@]}" "${TMUX_BIN}" new-session -d -s "${JUDGE_TMUX_SESSION}" \
    "cd "${SGLANG_PROJ_DIR:-/data/rubrics/qwen3_5}" && CUDA_VISIBLE_DEVICES=6,7 NCCL_SOCKET_IFNAME=lo pixi run python -m sglang.launch_server \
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

# Step 2: Training on GPU 0-5 (6 GPUs)
echo "=== Starting training (GPU 0-5, 6 GPUs) ==="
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
