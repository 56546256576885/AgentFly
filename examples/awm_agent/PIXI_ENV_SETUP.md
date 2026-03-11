# AgentFly Pixi Environment (No Conda)

This workspace uses a copied Pixi environment and does **not** require `conda/anaconda/miniconda`.

## 1. Copy/Link the verified verl environment

Reference: `/home/jovyan/verl/ENV_LOCKED_VERSIONS.md`

```bash
mkdir -p /home/jovyan/.pixi/envs/agentfly/envs
ln -sfn /home/jovyan/.pixi/envs/verl/envs/verl /home/jovyan/.pixi/envs/agentfly/envs/agentfly
ln -sfn /home/jovyan/.pixi/envs/agentfly/envs /home/jovyan/AgentFly/.pixi/envs
```

## 2. Use the copied environment directly

```bash
/home/jovyan/.pixi/envs/agentfly/envs/agentfly/bin/python -V
PYTHONPATH=/home/jovyan/AgentFly/src:$PYTHONPATH \
  /home/jovyan/.pixi/envs/agentfly/envs/agentfly/bin/python -m pytest -q tests/unit/awm
```

## 3. AWM quick commands

```bash
bash /home/jovyan/AgentFly/examples/awm_agent/prepare_data.sh
bash /home/jovyan/AgentFly/examples/awm_agent/serve_judge_vllm.sh
bash /home/jovyan/AgentFly/examples/awm_agent/run_awm_grpo.sh
```

## 4. Mandatory sglang environment pins

On this server, always pin CUDA toolkit and Ninja paths before any sglang launch.
This is enforced by:

```bash
/home/jovyan/AgentFly/examples/awm_agent/setup_sglang_env.sh
```

It exports:
- `CUDA_HOME` (defaults to pixi env's `site-packages/nvidia/cuda_nvcc`)
- `NINJA_BIN` (defaults to pixi env's `bin/ninja`)
- `PATH` / `LD_LIBRARY_PATH` for CUDA and pip-installed NVIDIA libs
