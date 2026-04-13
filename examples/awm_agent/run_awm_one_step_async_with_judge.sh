#!/usr/bin/env bash
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source /home/jovyan1/AgentFly/examples/awm_agent/setup_sglang_env.sh

CONFIG_PATH="${CONFIG_PATH:-/home/jovyan1/AgentFly/examples/awm_agent/config}"
CONFIG_NAME="${CONFIG_NAME:-awm_train}"
CONFIG_FILE="${CONFIG_PATH}/${CONFIG_NAME}.yaml"

if [[ ! -f "${CONFIG_FILE}" ]]; then
  echo "Config file not found: ${CONFIG_FILE}" >&2
  exit 1
fi

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
EXPERIMENT_BASE="${EXPERIMENT_BASE:-/home/jovyan1/AgentFly/experiments}"
RUN_DIR="${EXPERIMENT_BASE}/one_step_async_${TIMESTAMP}"
mkdir -p "${RUN_DIR}/rollout_trajectories"

LOG_FILE="${RUN_DIR}/console.log"
JUDGE_LOG_FILE="${RUN_DIR}/judge.log"
exec > >(tee -a "${LOG_FILE}") 2>&1

export SWANLAB_MODE="${SWANLAB_MODE:-cloud}"
export SWANLAB_LOG_DIR="${RUN_DIR}/swanlog"

mkdir -p /tmp/awm_runtime/{slots,snapshots,server_code}

JUDGE_PORT="${JUDGE_PORT:-30081}"
JUDGE_HOST="${JUDGE_HOST:-127.0.0.1}"
JUDGE_ENDPOINT="http://${JUDGE_HOST}:${JUDGE_PORT}/v1"

# RL training split (default: 4 trainer GPUs + 2 rollout GPUs)
ONE_STEP_TRAINER_NNODES="${ONE_STEP_TRAINER_NNODES:-1}"
ONE_STEP_TRAINER_GPUS="${ONE_STEP_TRAINER_GPUS:-4}"
ONE_STEP_ROLLOUT_NNODES="${ONE_STEP_ROLLOUT_NNODES:-1}"
ONE_STEP_ROLLOUT_GPUS="${ONE_STEP_ROLLOUT_GPUS:-2}"

# Judge split (default: dedicate 2 GPUs)
JUDGE_CUDA_VISIBLE_DEVICES="${JUDGE_CUDA_VISIBLE_DEVICES:-6,7}"
JUDGE_TP_SIZE="${JUDGE_TP_SIZE:-2}"
# Training split (default: dedicate first 2 GPUs)
TRAIN_CUDA_VISIBLE_DEVICES="${TRAIN_CUDA_VISIBLE_DEVICES:-0,1}"

if ss -ltn | awk '{print $4}' | grep -E -q "(^|:)${JUDGE_PORT}$"; then
  echo "Judge port ${JUDGE_PORT} is already in use. Please set JUDGE_PORT to another value." >&2
  exit 1
fi

echo "=== Start Time: $(date) ==="
echo "=== Run Dir: ${RUN_DIR} ==="
echo "=== Config: ${CONFIG_NAME} (${CONFIG_FILE}) ==="
echo "=== Entry Module: verl.experimental.one_step_off_policy.main_ppo ==="
echo "=== Judge Endpoint: ${JUDGE_ENDPOINT} ==="
echo "=== RL Split: trainer ${ONE_STEP_TRAINER_NNODES}x${ONE_STEP_TRAINER_GPUS}, rollout ${ONE_STEP_ROLLOUT_NNODES}x${ONE_STEP_ROLLOUT_GPUS} ==="
echo "=== Train GPUs: ${TRAIN_CUDA_VISIBLE_DEVICES} ==="
echo "=== Judge GPUs: ${JUDGE_CUDA_VISIBLE_DEVICES} (tp=${JUDGE_TP_SIZE}) ==="

JUDGE_PID=""
cleanup() {
  local rc=$?
  if [[ -n "${JUDGE_PID}" ]] && kill -0 "${JUDGE_PID}" 2>/dev/null; then
    echo "Stopping judge process (pid=${JUDGE_PID})..."
    kill "${JUDGE_PID}" 2>/dev/null || true
    wait "${JUDGE_PID}" 2>/dev/null || true
  fi
  echo "=== End Time: $(date) | Exit code: ${rc} ==="
}
trap cleanup EXIT INT TERM

echo "Starting judge service..."
JUDGE_PORT="${JUDGE_PORT}" \
JUDGE_HOST="0.0.0.0" \
JUDGE_TP_SIZE="${JUDGE_TP_SIZE}" \
CUDA_VISIBLE_DEVICES="${JUDGE_CUDA_VISIBLE_DEVICES}" \
  /home/jovyan1/AgentFly/examples/awm_agent/serve_judge_vllm.sh >"${JUDGE_LOG_FILE}" 2>&1 &
JUDGE_PID=$!

echo "Waiting for judge to become ready..."
for _ in $(seq 1 120); do
  if curl -sf "${JUDGE_ENDPOINT}/models" >/dev/null 2>&1; then
    echo "Judge is ready."
    break
  fi
  sleep 2
done

if ! curl -sf "${JUDGE_ENDPOINT}/models" >/dev/null 2>&1; then
  echo "Judge failed to start. See log: ${JUDGE_LOG_FILE}" >&2
  exit 1
fi

CUDA_VISIBLE_DEVICES="${TRAIN_CUDA_VISIBLE_DEVICES}" \
"${PYTHON_BIN}" -m verl.experimental.one_step_off_policy.main_ppo \
  --config-path="${CONFIG_PATH}" \
  --config-name="${CONFIG_NAME}" \
  trainer.experiment_name="${EXPERIMENT_NAME:-awm-one-step-async}" \
  trainer.rollout_data_dir="${RUN_DIR}/rollout_trajectories" \
  actor_rollout_ref.hybrid_engine=False \
  actor_rollout_ref.rollout.free_cache_engine=False \
  actor_rollout_ref.rollout.calculate_log_probs=True \
  trainer.nnodes="${ONE_STEP_TRAINER_NNODES}" \
  trainer.n_gpus_per_node="${ONE_STEP_TRAINER_GPUS}" \
  ++rollout.nnodes="${ONE_STEP_ROLLOUT_NNODES}" \
  ++rollout.n_gpus_per_node="${ONE_STEP_ROLLOUT_GPUS}" \
  custom_reward_function.reward_kwargs.judge_endpoint="${JUDGE_ENDPOINT}" \
  "$@"
