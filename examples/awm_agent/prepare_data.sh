#!/usr/bin/env bash
set -euo pipefail

VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"

"${PYTHON_BIN}" /home/jovyan1/AgentFly/examples/awm_agent/prepare_awm_dataset.py "$@"
