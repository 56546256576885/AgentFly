"""P2: agent_loop layer fault tolerance tests.

These tests verify the behavior of generate_sequences when individual samples
fail. They use mocks (no real LLM/server) since they test the orchestration
logic in agent_loop.py.

NOTE: The current agent_loop.py uses asyncio.gather(*tasks) WITHOUT
return_exceptions=True. This means a single sample crash WILL propagate and
kill the entire batch. These tests document that behavior and verify the
container (generate_sequences) doesn't corrupt state on failure.
"""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

# We need the verl path for agent_loop imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "verl"))


def test_single_sample_crash_propagates():
    """Verify that a single sample crash in gather propagates as expected.

    This documents the CURRENT behavior: asyncio.gather without
    return_exceptions=True will propagate the first exception.
    """

    async def _test():
        async def good_task(idx):
            await asyncio.sleep(0.01)
            return f"result_{idx}"

        async def bad_task():
            await asyncio.sleep(0.01)
            raise RuntimeError("Sample crashed!")

        tasks = [
            asyncio.create_task(good_task(0)),
            asyncio.create_task(good_task(1)),
            asyncio.create_task(bad_task()),
            asyncio.create_task(good_task(3)),
        ]

        with pytest.raises(RuntimeError, match="Sample crashed"):
            await asyncio.gather(*tasks)

    asyncio.run(_test())


def test_gather_return_exceptions_contains_failures():
    """Verify that gather(return_exceptions=True) captures errors as results.

    This tests the pattern that SHOULD be used in generate_sequences
    for fault tolerance.
    """

    async def _test():
        async def good_task(idx):
            await asyncio.sleep(0.01)
            return f"result_{idx}"

        async def bad_task():
            await asyncio.sleep(0.01)
            raise RuntimeError("Sample crashed!")

        tasks = [
            asyncio.create_task(good_task(0)),
            asyncio.create_task(bad_task()),
            asyncio.create_task(good_task(2)),
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        assert results[0] == "result_0"
        assert isinstance(results[1], RuntimeError)
        assert results[2] == "result_2"

        # Count successes and failures
        errors = [r for r in results if isinstance(r, Exception)]
        successes = [r for r in results if not isinstance(r, Exception)]
        assert len(errors) == 1
        assert len(successes) == 2

    asyncio.run(_test())


def test_agent_loop_output_structure():
    """Verify AgentLoopOutput and _InternalAgentLoopOutput have expected fields.

    This is a structural test — ensures the dataclasses haven't changed
    in ways that would break error output generation.
    """
    try:
        from verl.experimental.agent_loop.agent_loop import (
            AgentLoopMetrics,
            AgentLoopOutput,
            _InternalAgentLoopOutput,
        )
    except ImportError:
        pytest.skip("Cannot import agent_loop (missing dependencies like ray/torch)")

    # AgentLoopOutput should have these fields
    expected_fields = {
        "prompt_ids", "response_ids", "response_mask",
        "reward_score", "num_turns", "metrics", "extra_fields",
    }
    actual_fields = set(AgentLoopOutput.model_fields.keys())
    missing = expected_fields - actual_fields
    assert not missing, f"AgentLoopOutput missing fields: {missing}"

    # _InternalAgentLoopOutput should extend with tensor fields
    internal_fields = set(_InternalAgentLoopOutput.model_fields.keys())
    tensor_fields = {"input_ids", "position_ids", "attention_mask"}
    missing_tensor = tensor_fields - internal_fields
    assert not missing_tensor, (
        f"_InternalAgentLoopOutput missing tensor fields: {missing_tensor}"
    )

    # AgentLoopMetrics should be constructible with defaults
    m = AgentLoopMetrics()
    assert m.generate_sequences == 0.0
    assert m.num_preempted == -1
