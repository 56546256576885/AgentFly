#!/bin/bash
# Quick launcher: starts AWM training in a detached tmux session.
# Run from the repo root: bash examples/awm_agent/train.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
tmux new-session -d -s awm \
  "cd ${REPO_ROOT} && CONFIG_NAME=awm_train bash ${SCRIPT_DIR}/run_awm_grpo.sh"
