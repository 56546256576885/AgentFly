#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-/home/jovyan1/AgentFly/awm_debug_logs}"
KEEP_DIRS="${KEEP_DIRS:-50}"
SLEEP_SECONDS="${SLEEP_SECONDS:-600}"
EXCLUDE_NAME="${EXCLUDE_NAME:-tmux}"

mkdir -p "${ROOT_DIR}"

while true; do
  mapfile -t old_dirs < <(
    find "${ROOT_DIR}" -mindepth 1 -maxdepth 1 -type d ! -name "${EXCLUDE_NAME}" -printf '%T@ %p\n' \
      | sort -n \
      | head -n "-${KEEP_DIRS}" \
      | cut -d' ' -f2-
  )

  echo "[awm-log-cleaner] $(date '+%F %T') scanned ${ROOT_DIR}, deleting ${#old_dirs[@]} old directories"

  if ((${#old_dirs[@]} > 0)); then
    printf '%s\n' "${old_dirs[@]}"
    printf '%s\0' "${old_dirs[@]}" | xargs -0 -r rm -rf
  fi

  sleep "${SLEEP_SECONDS}"
done
