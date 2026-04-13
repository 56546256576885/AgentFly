# SGLang FA3 Rebuild Repo Binding Notes

## Why this note exists

Before rebuilding any packages for the training stack, we need to pin down which local `verl`
repository the launch scripts and runtime actually use. There are two different `verl` checkouts on
this machine, and they do not serve the same purpose.

## Repositories on disk

### 1. Training code repo actually used by AWM launch scripts

- Path:
  - `/home/jovyan1/AgentFly/verl`
- Git commit:
  - `9a713ee1118191402fc1c1566b7c2b4908ee8032`
- Import resolution:
  - `import verl` resolves to `/home/jovyan1/AgentFly/verl/verl/__init__.py`

This is the repo that contains the user's modified `verl` code and is the one that must stay bound
to any rebuilt `sglang` / `sgl-kernel` package work.

### 2. Separate local `verl` checkout currently used as CUDA toolchain source

- Path:
  - `/home/jovyan1/verl`
- Git commit:
  - `c364317a7b05d4eb08d205816af942670d1c81e3`
- Role in current scripts:
  - only used for `CUDA_HOME`, `nvcc`, `ninja`, and related build tools through
    `/home/jovyan1/verl/.pixi/envs/default`

This second checkout is not the `verl` Python codebase the training process imports by default.

## What the current launch scripts point to

The main AWM 14B launch scripts explicitly set:

```bash
VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
PYTHON_BIN="${PYTHON_BIN:-/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python}"
export PYTHONPATH="/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
```

Examples:

- `/home/jovyan1/AgentFly/examples/awm_agent/run_rubric_direct_14b.sh`
- `/home/jovyan1/AgentFly/examples/awm_agent/run_rubric_direct_14b_clean.sh`

A broader grep over `examples/awm_agent/run_*.sh` shows the same default binding pattern is reused
across the AWM training scripts, including:

- `run_rubric_smoke.sh`
- `run_rubric_train.sh`
- `run_rubric_direct_local.sh`
- `run_rubric_direct_local_resume.sh`
- `run_awm_grpo.sh`
- `run_awm_smoke.sh`
- `run_awm_one_step_async_with_judge.sh`

They also separately set:

```bash
CUDA_ENV="/home/jovyan1/verl/.pixi/envs/default"
export CUDA_HOME="${CUDA_ENV}"
export CUDACXX="${CUDA_ENV}/bin/nvcc"
export NINJA_BIN="${CUDA_ENV}/bin/ninja"
```

So the current binding is:

- Python / training code:
  - `/home/jovyan1/AgentFly/verl`
- CUDA toolchain:
  - `/home/jovyan1/verl/.pixi/envs/default`
- local judge startup in the current 14B direct scripts:
  - launched by `cd /home/jovyan1/qwen3_5 && pixi run python -m sglang.launch_server`
  - this judge path does not determine the training-side `verl` import target, but it does mean the
    judge server is currently starting from a different environment unless we replace that flow

## Runtime verification

Running from `/home/jovyan1/AgentFly/verl` with the training interpreter:

```python
import verl
print(verl.__file__)
```

returns:

```text
/home/jovyan1/AgentFly/verl/verl/__init__.py
```

That confirms the active training runtime is bound to the user's modified `AgentFly/verl` checkout,
not to the other local `verl` repo and not to a separately installed `verl` wheel.

## Important caveat: the environment also contains a stale editable `verl`

The `agentfly-locked` environment is not completely neutral. It contains:

- `/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/lib/python3.12/site-packages/__editable__.verl-0.7.0.dev0.pth`

and that `.pth` file contains:

```text
/home/jovyan/verl
```

That path does not exist on this machine anymore, so the editable installation is stale.

`pip show verl` currently reports:

- package name:
  - `verl`
- version:
  - `0.7.0.dev0`
- editable project location:
  - `/home/jovyan/verl`

## Why training still imports the correct repo

The launch scripts explicitly do:

```bash
VERL_HOME="${VERL_HOME:-/home/jovyan1/AgentFly/verl}"
cd "${VERL_HOME}"
```

Because Python puts the current working directory at the front of `sys.path`, running from
`/home/jovyan1/AgentFly/verl` makes:

```python
import verl
```

resolve to:

```text
/home/jovyan1/AgentFly/verl/verl/__init__.py
```

So the current training flow works because `cwd` shadows the stale editable install.

## CWD-dependent import behavior

The same interpreter resolves `verl` differently depending on the current working directory:

- when `cwd=/home/jovyan1/AgentFly/verl`
  - `import verl` -> `/home/jovyan1/AgentFly/verl/verl/__init__.py`
- when `cwd=/home/jovyan1`
  - `import verl` becomes a namespace package rooted at `/home/jovyan1/verl`
- when `cwd=/tmp`
  - `import verl` fails with `ModuleNotFoundError`

This means the environment is currently relying on launch-time `cd` behavior rather than on a
clean, self-consistent installed `verl`.

## Dirty state of the active training repo

The active repo `/home/jovyan1/AgentFly/verl` is not clean. It has many modified tracked files,
including local changes under:

- `verl/experimental/agent_loop/*`
- `verl/utils/*`
- `verl/workers/*`
- training scripts and docs

This matters because any rebuilt package flow must preserve compatibility with this exact local repo
state rather than assuming upstream vanilla `verl`.

## Operational rule for the rebuild

Any rebuilt `sglang` / `sgl-kernel` package path must satisfy all of the following:

1. It must be launched from `/home/jovyan1/AgentFly/verl` or otherwise keep that repo first for
   `import verl`.
2. It must not accidentally redirect Python imports to `/home/jovyan1/verl` as the main code repo.
3. It must not rely on the stale editable `verl` entry that points to `/home/jovyan/verl`.
4. It must remain compatible with the current modified `AgentFly/verl` tree, not just upstream
   `verl`.
5. If an overlay directory is used for rebuilt packages, it should only override the intended
   packages (`sglang`, `sgl_kernel`, and only other strictly required dependencies), while leaving
   `verl` itself bound to `/home/jovyan1/AgentFly/verl`.

## Confirmed package failure in the active env

The current `agentfly-locked` stack reports:

- `sglang==0.5.2`
- `sgl-kernel==0.3.9.post2`
- `torch==2.7.1`

but:

```python
import sgl_kernel
```

fails with:

```text
ImportError: .../sgl_kernel/common_ops.abi3.so: undefined symbol: _ZN3c104cuda9SetDeviceEab
```

This is the concrete breakage that prevents local `sglang` startup inside the active training env.

## Why not just reuse the external qwen3_5 stack

The external `qwen3_5` env can successfully import `sglang` and `sgl_kernel`, but it is not a
drop-in fix for the user's modified local `verl` stack.

When the local `AgentFly/verl` repo is imported together with the newer `qwen3_5` `sglang`
packages, the rollout adapter hits an API mismatch:

```text
ImportError: cannot import name '_launch_subprocesses' from 'sglang.srt.entrypoints.http_server'
```

This means:

- the newer `sglang` package line is importable on this machine
- but the current modified `AgentFly/verl` `sglang_rollout` integration expects the older
  `sglang 0.5.2` API shape
- so the safest path is still:
  - keep the local modified `AgentFly/verl`
  - keep the existing `sglang 0.5.2` Python package line
  - rebuild only the broken `sgl-kernel` binary pieces against the active env

## H20-lean rebuild profile

The first full rebuild attempt on the patched `sgl-kernel` source generated:

- total object targets:
  - `248`
- of which `flash_ops` alone accounted for:
  - `184`

That was unnecessarily broad for this machine. The server has:

- GPU model:
  - `NVIDIA H20Z`
- reported compute capability:
  - `9.0`

So a second source copy was created for a local H20-specific lean build:

- source tree:
  - `/home/jovyan1/AgentFly/package_rebuild/20260412_sgl_kernel/sglang_v0.5.2_h20lean`

The lean profile keeps `fa3`, but narrows the compile scope:

- disables below-SM90 codegen in the lean build
- skips future-arch codegen that is irrelevant to this local Hopper machine
- keeps BF16 FA3 instantiations
- drops the unused FA3 FP16 / FP8 instantiation sets for this training flow

The resulting build graph drops to:

- total object targets:
  - `91`
- `common_ops`:
  - `62`
- `flash_ops`:
  - `24`
- `spatial_ops`:
  - `2`

This is still a true `fa3` build for the current training plan, because both policy and judge are
intended to launch with:

- dtype:
  - `bfloat16`
- attention backend:
  - `fa3`
