"""Forwarder entrypoint so ``agentfly train`` keeps working."""

from verl.trainer.main_ppo import *  # noqa: F401,F403
from verl.trainer.main_ppo import main


if __name__ == "__main__":
    main()
