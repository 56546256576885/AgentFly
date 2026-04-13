#!/usr/bin/env bash
set -euo pipefail

# Company policy: always pin CUDA toolkit/Ninja paths when launching sglang.
PIXI_ENV="${PIXI_ENV:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/.pixi/envs/agentfly-locked}"
PY_VER=${PY_VER:-3.12}
NVIDIA_SITE="${PIXI_ENV}/lib/python${PY_VER}/site-packages/nvidia"
SGLANG_OVERLAY_ROOT_VALUE="${SGLANG_OVERLAY_ROOT:-}"
SGLANG_OVERLAY_SITE_VALUE="${SGLANG_OVERLAY_SITE:-}"

# sgl_kernel expects CUDA_HOME to contain lib/lib64; use cuda_runtime here.
SGLANG_CUDA_HOME_DEFAULT="${PIXI_ENV}/lib/python${PY_VER}/site-packages/nvidia/cuda_runtime"
SGLANG_NVCC_DEFAULT="${PIXI_ENV}/lib/python${PY_VER}/site-packages/nvidia/cuda_nvcc/bin/nvcc"
SGLANG_NINJA_BIN_DEFAULT="${PIXI_ENV}/bin/ninja"
SGLANG_NVCC_FALLBACK="${PIXI_ENV}/bin/nvcc"

CUDA_HOME_VALUE="${SGLANG_CUDA_HOME:-${CUDA_HOME:-${SGLANG_CUDA_HOME_DEFAULT}}}"
NINJA_BIN_VALUE="${SGLANG_NINJA_BIN:-${NINJA_BIN:-${SGLANG_NINJA_BIN_DEFAULT}}}"

export CUDA_HOME="${CUDA_HOME_VALUE}"
export NINJA_BIN="${NINJA_BIN_VALUE}"
export NINJA="${NINJA_BIN_VALUE}"
export CMAKE_MAKE_PROGRAM="${NINJA_BIN_VALUE}"

if [[ ! -d "${CUDA_HOME}" ]]; then
  echo "[sglang-env] CUDA_HOME does not exist: ${CUDA_HOME}" >&2
  return 1
fi

if [[ ! -x "${NINJA_BIN}" ]]; then
  echo "[sglang-env] ninja binary not executable: ${NINJA_BIN}" >&2
  return 1
fi

export PATH="$(dirname "${NINJA_BIN}"):${PATH}"

if [[ -d "${CUDA_HOME}/bin" ]]; then
  export PATH="${CUDA_HOME}/bin:${PATH}"
fi

if [[ -x "${SGLANG_NVCC_DEFAULT}" ]]; then
  RESOLVED_NVCC="${SGLANG_NVCC_DEFAULT}"
elif [[ -x "${SGLANG_NVCC_FALLBACK}" ]]; then
  RESOLVED_NVCC="${SGLANG_NVCC_FALLBACK}"
else
  RESOLVED_NVCC="${SGLANG_NVCC_DEFAULT}"
fi

export CUDACXX="${SGLANG_CUDACXX:-${CUDACXX:-${RESOLVED_NVCC}}}"
if [[ ! -x "${CUDACXX}" ]]; then
  echo "[sglang-env] nvcc not executable: ${CUDACXX}" >&2
  return 1
fi

export PATH="$(dirname "${CUDACXX}"):${PATH}"

if [[ -n "${SGLANG_OVERLAY_ROOT_VALUE}" && -z "${SGLANG_OVERLAY_SITE_VALUE}" ]]; then
  SGLANG_OVERLAY_SITE_VALUE="${SGLANG_OVERLAY_ROOT_VALUE}/lib/python${PY_VER}/site-packages"
fi

if [[ -n "${SGLANG_OVERLAY_SITE_VALUE}" ]]; then
  if [[ ! -d "${SGLANG_OVERLAY_SITE_VALUE}" ]]; then
    echo "[sglang-env] overlay site-packages does not exist: ${SGLANG_OVERLAY_SITE_VALUE}" >&2
    return 1
  fi
  export PYTHONPATH="${SGLANG_OVERLAY_SITE_VALUE}:${PYTHONPATH:-}"
fi

# Runtime libs installed by pip nvidia-* wheels.
if [[ -d "${NVIDIA_SITE}" ]]; then
  EXTRA_LD=""
  for lib_dir in "${NVIDIA_SITE}"/*/lib; do
    if [[ -d "${lib_dir}" ]]; then
      EXTRA_LD="${EXTRA_LD}:${lib_dir}"
    fi
  done
  export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}${EXTRA_LD}"
fi

echo "[sglang-env] PIXI_ENV=${PIXI_ENV}"
echo "[sglang-env] CUDA_HOME=${CUDA_HOME}"
echo "[sglang-env] CUDACXX=${CUDACXX}"
echo "[sglang-env] NINJA_BIN=${NINJA_BIN}"
echo "[sglang-env] CMAKE_MAKE_PROGRAM=${CMAKE_MAKE_PROGRAM}"
if [[ -n "${SGLANG_OVERLAY_SITE_VALUE}" ]]; then
  echo "[sglang-env] SGLANG_OVERLAY_SITE=${SGLANG_OVERLAY_SITE_VALUE}"
fi
