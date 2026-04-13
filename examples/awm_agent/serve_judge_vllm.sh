#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONNOUSERSITE=1
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source "${SCRIPT_DIR}/setup_sglang_env.sh"

# Example: dedicate 2 GPUs for the judge service.
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-6,7}"

JUDGE_MODEL_PATH="${JUDGE_MODEL_PATH:-${JUDGE_MODEL_PATH:-/data/rubrics/models/qwen3_30b_a3b}}"
JUDGE_HOST="${JUDGE_HOST:-0.0.0.0}"
JUDGE_PORT="${JUDGE_PORT:-30080}"
JUDGE_TP_SIZE="${JUDGE_TP_SIZE:-2}"
JUDGE_DTYPE="${JUDGE_DTYPE:-bfloat16}"
JUDGE_MEM_FRACTION="${JUDGE_MEM_FRACTION:-0.9}"

"${PYTHON_BIN}" -m sglang.launch_server \
  --model-path "${JUDGE_MODEL_PATH}" \
  --host "${JUDGE_HOST}" \
  --port "${JUDGE_PORT}" \
  --tensor-parallel-size "${JUDGE_TP_SIZE}" \
  --dtype "${JUDGE_DTYPE}" \
  --mem-fraction-static "${JUDGE_MEM_FRACTION}"
