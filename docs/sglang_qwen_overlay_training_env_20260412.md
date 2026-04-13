# SGLang Training Overlay Environment

## Purpose

This document records the exact setup used to run AWM 14B clean-data training with:

- policy rollout on `sglang + fa3`
- adjust/judge on `sglang + fa3`
- no in-place package mutation of the existing environments

The goal is to avoid rewriting or deleting any existing env while still fixing the rollout-side
`sglang` breakage caused by the `agentfly-locked` env's `sgl_kernel` ABI mismatch.

## Why this overlay exists

The current environments have different strengths:

- Training env: `/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked`
  - Has `ray`, `hydra`, `omegaconf`, `swanlab`, and the rest of the training stack.
  - Fails on `sgl_kernel` import.
- SGLang env: `/home/jovyan1/qwen3_5/.pixi/envs/default`
  - Has a working `torch + sglang + sgl_kernel` stack that is already used by the live judge.
  - Does not have training-only packages such as `ray` and `hydra`.

Observed package state:

- `agentfly-locked`
  - `torch==2.7.1+cu126`
  - `sglang==0.5.2`
  - `sgl_kernel==0.3.9.post2`
  - `transformers==5.3.0`
  - `flash_attn==2.8.3`
  - `flash_attn_3==3.0.0`
- `qwen3_5`
  - `torch==2.9.1+cu128`
  - `sglang==0.5.10.post1`
  - `sgl_kernel==0.4.1`
  - `transformers==5.3.0`
  - `flash_attn_4==4.0.0b8`

The concrete failure in `agentfly-locked` is:

```text
ImportError: .../sgl_kernel/common_ops.abi3.so: undefined symbol: _ZN3c104cuda9SetDeviceEab
```

That indicates an ABI mismatch between the installed `sgl_kernel` binary and the torch/CUDA stack in
that env. This is not a pure FA3 installation problem.

## Overlay strategy

Keep the training interpreter from `agentfly-locked`, but prepend the `qwen3_5` site-packages so that
the following modules come from the working SGLang env:

- `torch`
- `transformers`
- `sglang`
- `sgl_kernel`
- related CUDA wheels under `qwen3_5/.../site-packages/nvidia`

Allow the rest of the training-only Python stack to continue coming from `agentfly-locked`:

- `ray`
- `hydra`
- `omegaconf`
- `swanlab`
- other verl training dependencies

This works because:

1. The Python version matches (`3.12`) in both envs.
2. The rollout-side imports resolve `sglang` from `qwen3_5`.
3. The training-side imports still resolve `ray/hydra` from `agentfly-locked`.

## Files added for this setup

- Config:
  - `/home/jovyan1/AgentFly/examples/awm_agent/config/awm_rubric_direct_14b_clean_sglang_overlay.yaml`
- Run script:
  - `/home/jovyan1/AgentFly/examples/awm_agent/run_rubric_direct_14b_clean_sglang_overlay.sh`

## How the run script works

The run script uses:

- Python interpreter:
  - `/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/bin/python`
- Prepended Python package path:
  - `/home/jovyan1/qwen3_5/.pixi/envs/default/lib/python3.12/site-packages`
- CUDA toolkit path:
  - `/home/jovyan1/verl/.pixi/envs/default`

Important exported variables:

```bash
export PYTHONPATH="/home/jovyan1/qwen3_5/.pixi/envs/default/lib/python3.12/site-packages:/home/jovyan1/AgentFly/src:${PYTHONPATH:-}"
export CUDA_HOME="/home/jovyan1/verl/.pixi/envs/default"
export CUDACXX="/home/jovyan1/verl/.pixi/envs/default/bin/nvcc"
export NINJA_BIN="/home/jovyan1/verl/.pixi/envs/default/bin/ninja"
export PATH="/home/jovyan1/verl/.pixi/envs/default/bin:${PATH}"
```

It also prepends CUDA wheel libraries from:

- `/home/jovyan1/qwen3_5/.pixi/envs/default/lib/python3.12/site-packages/nvidia`

and then appends the training env's CUDA wheels as fallback:

- `/home/jovyan1/AgentFly/.pixi/envs/agentfly-locked/lib/python3.12/site-packages/nvidia`

## Rollout and judge backends

### Policy rollout

The rollout config is set to:

```yaml
actor_rollout_ref:
  rollout:
    name: sglang
    engine_kwargs:
      sglang:
        attention_backend: fa3
```

The verl SGLang async server code also defaults rollout attention to `fa3` when not overridden:

- `/home/jovyan1/AgentFly/verl/verl/workers/rollout/sglang_rollout/async_sglang_server.py`

### Adjust / judge model

The run script launches the local judge with:

```bash
pixi run python -m sglang.launch_server \
  --model-path /home/jovyan1/models/Qwen3.5-35B-A3B \
  --tensor-parallel-size 2 \
  --attention-backend fa3
```

That runs in:

- `/home/jovyan1/qwen3_5`

## Launch procedure

### 1. Optional smoke run

```bash
cd /home/jovyan1/AgentFly/examples/awm_agent
SKIP_JUDGE_START=1 bash run_rubric_direct_14b_clean_sglang_overlay.sh trainer.total_training_steps=2
```

Use `SKIP_JUDGE_START=1` if an external judge is already alive on `http://127.0.0.1:30080/v1`.

### 2. Full run in tmux

```bash
/home/jovyan1/.pixi/envs/tmux/bin/tmux new-session -d -s trainer_awm14b_clean_sglang_overlay \
  "cd /home/jovyan1/AgentFly/examples/awm_agent && SKIP_JUDGE_START=1 bash run_rubric_direct_14b_clean_sglang_overlay.sh"
```

If no judge is already running, omit `SKIP_JUDGE_START=1`.

### 3. Check the session

```bash
/home/jovyan1/.pixi/envs/tmux/bin/tmux ls
/home/jovyan1/.pixi/envs/tmux/bin/tmux capture-pane -pt trainer_awm14b_clean_sglang_overlay
```

## Validation already performed

The following import path has been verified to work:

- `torch` from `qwen3_5`
- `transformers` from `qwen3_5`
- `sglang` from `qwen3_5`
- `verl.workers.rollout.sglang_rollout.sglang_rollout` from the local repo
- `ray` from `agentfly-locked`
- `hydra` from `agentfly-locked`
- `omegaconf` from `agentfly-locked`

In other words, the overlay solves the `sgl_kernel` ABI issue without changing the installed packages.

## What this setup does not do

- It does not modify or delete files under either existing environment.
- It does not reinstall `sglang`, `torch`, `sgl_kernel`, or `flash_attn`.
- It does not guarantee long-term reproducibility unless the same path order is preserved.

## Risks

- This is an overlay of two existing envs, not a fully rebuilt lockfile environment.
- Future package upgrades in either env can silently break the path ordering assumption.
- If another process starts with a different `PYTHONPATH`, results may diverge.

## Recommended long-term cleanup

If this overlay run is stable, the long-term cleaner solution is:

1. Freeze both current envs.
2. Build a dedicated new training env that directly contains:
   - working `torch`
   - working `sglang`
   - working `sgl_kernel`
   - FA3-compatible attention stack
   - the full training stack (`ray`, `hydra`, `omegaconf`, `swanlab`, verl deps)
3. Keep this overlay document as the rollback / forensic reference.
