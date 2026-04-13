#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

# Usage:
#   bash run_rubric_direct_14b.sh
#   bash run_rubric_direct_14b.sh trainer.total_training_steps=2  # smoke test
#
# Qwen3-14B from scratch, 6 GPUs training + 2 GPUs local judge
# vs 8B: lr 7e-7->5e-7, bs 48->24, prompt_length 7680->12288, kl_coef 0.01, clip 0.2

CONFIG_NAME="awm_rubric_direct_14b"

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

# Cleanup on exit
cleanup() { kill "${JUDGE_PID:-}" 2>/dev/null || true; }
trap cleanup EXIT

# Step 1: Start local judge on GPU 6,7 (Qwen3.5-35B-A3B, tp=2)
echo "=== Starting local judge (GPU 6,7, Qwen3.5-35B-A3B) ==="
CUDA_VISIBLE_DEVICES=6,7 \
  bash -c "cd "${SGLANG_PROJ_DIR:-/data/rubrics/qwen3_5}" && NCCL_SOCKET_IFNAME=lo pixi run python -m sglang.launch_server \
    --model-path ${SGLANG_MODEL_PATH:-/data/rubrics/models/Qwen3.5-35B-A3B} \
    --host 0.0.0.0 \
    --port 30080 \
    --nccl-port 25000 \
    --tensor-parallel-size 2 \
    --dtype bfloat16 \
    --mem-fraction-static 0.85 \
    --trust-remote-code" &
JUDGE_PID=$!

for i in $(seq 1 120); do
  sleep 5
  if curl -sf http://127.0.0.1:30080/v1/models >/dev/null 2>&1; then
    echo "Judge ready after $((i*5))s"
    break
  fi
  if ! kill -0 "${JUDGE_PID}" 2>/dev/null; then
    echo "ERROR: Judge process died"
    exit 1
  fi
  echo "Waiting for judge... ${i}"
done

if ! curl -sf http://127.0.0.1:30080/v1/models >/dev/null 2>&1; then
  echo "ERROR: Judge not ready after 600s"
  kill "${JUDGE_PID}" 2>/dev/null || true
  exit 1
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
kill "${JUDGE_PID}" 2>/dev/null || true
echo "=== Training End: $(date) ==="
