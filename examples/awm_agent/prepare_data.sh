#!/usr/bin/env bash
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan/AgentFly/.pixi/envs/agentfly-locked/bin/python}"

"${PYTHON_BIN}" /home/jovyan/AgentFly/examples/awm_agent/prepare_awm_dataset.py "$@"
