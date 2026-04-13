#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -euo pipefail

VERL_HOME="${VERL_HOME:-}"
cd "${VERL_HOME}"
export PYTHONPATH="${SCRIPT_DIR}/../../src:${PYTHONPATH:-}"
PYTHON_BIN="${PYTHON_BIN:-}"

"${PYTHON_BIN}" "${SCRIPT_DIR}/prepare_awm_dataset.py" "$@"
