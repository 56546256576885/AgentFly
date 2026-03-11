#!/usr/bin/env bash
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan/AgentFly/verl}"
cd "${VERL_HOME}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
source /home/jovyan/AgentFly/examples/awm_agent/setup_sglang_env.sh

# Example: dedicate 2 GPUs for the judge service.
export CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-6,7}

"${PYTHON_BIN}" -m sglang.launch_server \
  --model-path /home/jovyan/models/qwen3_30b_a3b \
  --host 0.0.0.0 \
  --port 30080 \
  --tensor-parallel-size 2 \
  --dtype bfloat16 \
  --mem-fraction-static 0.9
