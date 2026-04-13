#!/usr/bin/env bash
set -euo pipefail

# Usage:
#   export ADJUDICATOR_API_KEY="sk-xxx"  # optional fallback source
#   export JUDGE_API_KEY="${ADJUDICATOR_API_KEY}"
#   bash run_awm_train.sh --config awm_train_e_native

CONFIG_NAME="awm_train_e_native"
EXTRA_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) CONFIG_NAME="$2"; shift 2 ;;
    *) EXTRA_ARGS+=("$1"); shift ;;
  esac
done

# Native AWM needs judge only. For convenience, allow JUDGE_API_KEY to
# default from ADJUDICATOR_API_KEY so the launch flow stays aligned with rubric.
: "${JUDGE_API_KEY:=${ADJUDICATOR_API_KEY:-}}"
: "${JUDGE_API_KEY:?Set JUDGE_API_KEY before running}"
export JUDGE_API_KEY

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
export CONFIG_NAME
export EXPERIMENT_NAME="${CONFIG_NAME}-${TIMESTAMP}"

# Use the same known-good CUDA toolkit env as rubric training.
# The nvidia wheel wrapper in agentfly-locked hardcodes /home/jovyan,
# which breaks flashinfer JIT on this machine.
export SGLANG_CUDA_HOME="/home/jovyan1/verl/.pixi/envs/default"
export SGLANG_CUDACXX="${SGLANG_CUDA_HOME}/bin/nvcc"
export SGLANG_NINJA_BIN="${SGLANG_CUDA_HOME}/bin/ninja"

cd "${SCRIPT_DIR}"
bash "${SCRIPT_DIR}/run_awm_grpo.sh" \
  custom_reward_function.reward_kwargs.judge_api_key="${JUDGE_API_KEY}" \
  "${EXTRA_ARGS[@]}"
