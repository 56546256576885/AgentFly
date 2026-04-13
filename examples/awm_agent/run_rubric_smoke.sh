#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"

# Explicitly set CUDA toolkit paths (required by sglang)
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

echo "[env] CUDA_HOME=${CUDA_HOME}"
echo "[env] CUDACXX=${CUDACXX}"
echo "[env] NINJA_BIN=${NINJA_BIN}"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/rubric_smoke_${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

export VERL_LOGGING_LEVEL=INFO
mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

echo "=== Rubric Smoke Test Start: $(date) ==="
echo "=== Run Dir: ${RUN_DIR} ==="

# Cleanup on exit to prevent stale GPU processes
cleanup() { kill "${JUDGE_PID:-}" 2>/dev/null || true; }
trap cleanup EXIT

# Step 1: Start judge on GPU 6,7 (Qwen3-8B, tp=2)
echo "=== Starting judge server (GPU 6,7, Qwen3-8B) ==="
CUDA_VISIBLE_DEVICES=6,7 \
"${PYTHON_BIN}" -m sglang.launch_server \
  --model-path /data/rubrics/models/Qwen3-8B \
  --host 0.0.0.0 \
  --port 30080 \
  --tensor-parallel-size 2 \
  --dtype bfloat16 \
  --mem-fraction-static 0.85 &
JUDGE_PID=$!

for i in $(seq 1 60); do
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
  echo "ERROR: Judge not ready after 300s"
  kill "${JUDGE_PID}" 2>/dev/null || true
  exit 1
fi

# Step 2: Training on GPU 0-5 (6 GPUs)
echo "=== Starting rubric smoke training (GPU 0-5) ==="
CUDA_VISIBLE_DEVICES=0,1,2,3,4,5 \
"${PYTHON_BIN}" -m verl.trainer.main_ppo \
  --config-path="${SCRIPT_DIR}/config" \
  --config-name=awm_rubric_smoke \
  trainer.experiment_name="awm-rubric-smoke-${TIMESTAMP}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  "$@"

echo "=== Training complete, stopping judge ==="
kill "${JUDGE_PID}" 2>/dev/null || true
echo "=== Rubric Smoke Test End: $(date) ==="
