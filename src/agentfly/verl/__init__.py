"""Compatibility bridge for AgentFly training entrypoints.

AgentFly's CLI imports ``agentfly.verl.trainer.main_ppo``. In this workspace we
run against the external ``verl`` package/repo, so this module forwards imports
instead of requiring a vendored submodule checkout.
"""

from importlib import import_module

__all__ = ["trainer"]


def __getattr__(name: str):
    if name == "trainer":
        return import_module("agentfly.verl.trainer")
    raise AttributeError(name)
