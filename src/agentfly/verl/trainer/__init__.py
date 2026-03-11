"""Forwarder module for ``agentfly.verl.trainer``."""

from importlib import import_module

main_ppo = import_module("verl.trainer.main_ppo")

__all__ = ["main_ppo"]
