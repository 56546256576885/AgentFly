from __future__ import annotations

import inspect
import json
import logging
import re
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _outcome_to_components(outcome: str, prefix: str) -> dict[str, float]:
    _COMPLETE = {"completed"}
    _PARTIAL = {"partially_completed", "partially completed"}
    _ENV_ERROR = {"environment_error", "environment error"}
    _AGENT_ERROR = {"agent_error", "agent error"}
    key = outcome.strip().lower()
    return {
        f"{prefix}_is_complete": float(key in _COMPLETE),
        f"{prefix}_is_partial": float(key in _PARTIAL),
        f"{prefix}_is_env_error": float(key in _ENV_ERROR),
        f"{prefix}_is_agent_error": float(key in _AGENT_ERROR),
    }


def _normalize_outcome(value: Any) -> str:
    if value is None:
        return "others"
    return str(value).strip().lower().replace("-", "_").replace(" ", "_")


def _run_verifier(
    verifier_code: str,
    initial_db_path: str | None,
    final_db_path: str | None,
    final_answer: str | None,
) -> dict[str, Any]:
    """Execute verifier code and return its output dict.

    The verifier function returns DB state diff information for the judge LLM.
    It does NOT necessarily return a 'result' field — that's by design (AWM paper).
    """
    if not verifier_code:
        return {"error": "missing_verifier_code"}

    local_ns: dict[str, Any] = {}
    try:
        exec(verifier_code, {}, local_ns)
    except Exception as e:
        return {"error": f"verifier_exec_error: {e}"}

    fn = local_ns.get("verify_task") or local_ns.get("verify_task_completion")
    if fn is None:
        return {"error": "verifier_function_not_found"}

    try:
        sig = inspect.signature(fn)
        kwargs: dict[str, Any] = {}
        if "initial_db_path" in sig.parameters:
            kwargs["initial_db_path"] = initial_db_path
        if "final_db_path" in sig.parameters:
            kwargs["final_db_path"] = final_db_path
        if "final_answer" in sig.parameters:
            kwargs["final_answer"] = final_answer

        result = fn(**kwargs)
        if isinstance(result, dict):
            return result
        return {"raw_output": str(result)}
    except Exception as e:
        return {"error": f"verifier_runtime_error: {e}"}


def _verifier_has_error(verifier_result: dict[str, Any]) -> bool:
    """Check if verifier execution encountered an error."""
    return bool(verifier_result.get("error"))


# ---------------------------------------------------------------------------
# rubric_env scoring
# ---------------------------------------------------------------------------

def _run_rubric_verifier(
    code: str,
    func_name: str,
    initial_db_path: str | None,
    final_db_path: str | None,
    final_answer: str | None,
    trajectory_path: str | None,
) -> dict[str, Any]:
    """Execute a rubric_env verifier function.

    Unlike AWM's _run_verifier, this uses the rubric's verifier_function name
    and supports trajectory_path.
    """
    if not code:
        return {"error": "missing_verifier_code"}

    local_ns: dict[str, Any] = {}
    try:
        exec(code, {}, local_ns)
    except Exception as e:
        return {"error": f"verifier_exec_error: {e}"}

    fn = local_ns.get(func_name)
    if fn is None:
        return {"error": f"verifier_function_not_found: {func_name}"}

    try:
        sig = inspect.signature(fn)
        kwargs: dict[str, Any] = {}
        if "initial_db_path" in sig.parameters:
            kwargs["initial_db_path"] = initial_db_path
        if "final_db_path" in sig.parameters:
            kwargs["final_db_path"] = final_db_path
        if "final_answer" in sig.parameters:
            kwargs["final_answer"] = final_answer
        if "trajectory_path" in sig.parameters:
            kwargs["trajectory_path"] = trajectory_path

        result = fn(**kwargs)
        if isinstance(result, dict):
            return result
        return {"error": f"verifier_returned_non_dict: {type(result).__name__}"}
    except Exception as e:
        return {"error": f"verifier_runtime_error: {e}"}


_ADJUDICATOR_SOFT_PROMPT = """\
You are a rubric adjudicator. Based ONLY on the provided evidence collected by a verifier, decide whether the rubric criterion is satisfied.

## Rubric
{rubric_description}

## Task
{task}

## Evidence collected by verifier
{evidence}

Rules:
- You may ONLY use the evidence provided above to make your decision.
- Do NOT assume or infer any facts about the environment, database, or execution beyond what is explicitly stated in the evidence.
- If the evidence is insufficient to determine pass/fail, output "fail".

Output strict JSON: {{"decision": "pass" or "fail", "reasoning": "<brief explanation>"}}\
"""

_ADJUDICATOR_NONE_PROMPT = """\
You are a rubric adjudicator. Based on the task description, agent trajectory, and final answer, decide whether the rubric criterion is satisfied.

## Rubric
{rubric_description}

## Task
{task}

## Agent trajectory (rollout text)
{trajectory}

## Final answer
{final_answer}

Rules:
- You may ONLY use the information provided above.
- Do NOT reference any database state, tool outputs, or environmental facts not present in the trajectory.
- If the trajectory does not provide enough information, output "fail".

Output strict JSON: {{"decision": "pass" or "fail", "reasoning": "<brief explanation>"}}\
"""


def _adjudicate_with_llm(
    rubric_description: str,
    task: str,
    endpoint: str,
    model: str,
    api_key: str,
    timeout: float,
    *,
    evidence: dict[str, Any] | None = None,
    trajectory: str | None = None,
    final_answer: str | None = None,
    max_tokens: int = 768,
    max_retries: int = 5,
    reasoning_effort: str | None = None,
    enable_thinking: bool | None = None,
) -> dict[str, Any]:
    """Call adjudicator LLM for verifier_soft (with evidence) or verifier_none."""
    if evidence is not None:
        user_msg = _ADJUDICATOR_SOFT_PROMPT.format(
            rubric_description=rubric_description,
            task=task,
            evidence=json.dumps(evidence, ensure_ascii=False, default=str),
        )
    else:
        user_msg = _ADJUDICATOR_NONE_PROMPT.format(
            rubric_description=rubric_description,
            task=task,
            trajectory=trajectory or "",
            final_answer=final_answer or "",
        )

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": user_msg}],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    effort = reasoning_effort
    if effort:
        payload["reasoning_effort"] = effort
    if enable_thinking is not None:
        payload["enable_thinking"] = enable_thinking
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    url = endpoint.rstrip("/") + "/chat/completions"

    import time as _time
    last_exc = None
    for attempt in range(max_retries):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
            resp.raise_for_status()
            break
        except Exception as e:
            last_exc = e
            if attempt < max_retries - 1:
                wait = min(2 ** attempt * 2, 60)
                logger.warning("Adjudicator attempt %d/%d failed (%s), retrying in %ds...", attempt + 1, max_retries, e, wait)
                _time.sleep(wait)
    else:
        return {"decision": "error", "error": f"adjudicator_all_retries_failed: {last_exc}", "raw": ""}
    resp.raise_for_status()

    content = resp.json()["choices"][0]["message"]["content"]
    try:
        parsed = json.loads(content)
    except Exception:
        return {"decision": "error", "error": f"adjudicator_non_json: {content[:200]}", "raw": content}

    decision = parsed.get("decision", "")
    if decision not in ("pass", "fail"):
        return {"decision": "error", "error": f"adjudicator_invalid_decision: {decision}", "raw": content}

    return {"decision": decision, "reasoning": parsed.get("reasoning", ""), "raw": content}


def _compute_rubric_env_score(
    extra_info: dict[str, Any],
    rubrics: list[dict[str, Any]],
    solution_str: str,
    **kwargs: Any,
) -> dict[str, Any]:
    """Score using rubric_env rubrics. Each rubric is equally weighted."""
    initial_db = extra_info.get("initial_db_path")
    final_db = extra_info.get("final_db_path")
    final_answer = extra_info.get("final_answer") or solution_str
    trajectory_path = extra_info.get("trajectory_path")
    task = extra_info.get("task") or ""

    adj_endpoint = kwargs.get("adjudicator_endpoint") or extra_info.get("adjudicator_endpoint")
    adj_model = kwargs.get("adjudicator_model") or extra_info.get("adjudicator_model")
    adj_api_key = kwargs.get("adjudicator_api_key") or extra_info.get("adjudicator_api_key") or "EMPTY"
    adj_timeout = float(kwargs.get("adjudicator_timeout", extra_info.get("adjudicator_timeout", 120)))
    adj_max_tokens = int(kwargs.get("adjudicator_max_tokens") or extra_info.get("adjudicator_max_tokens") or 768)
    adj_max_retries = int(kwargs.get("adjudicator_max_retries", extra_info.get("adjudicator_max_retries", 5)))
    adj_reasoning_effort = kwargs.get("adjudicator_reasoning_effort") or extra_info.get("adjudicator_reasoning_effort")
    adj_enable_thinking = (
        kwargs["adjudicator_enable_thinking"]
        if "adjudicator_enable_thinking" in kwargs
        else extra_info.get("adjudicator_enable_thinking")
    )

    needs_adjudicator = any(
        r.get("adjudication_mode") in ("verifier_soft", "verifier_none") for r in rubrics
    )
    if needs_adjudicator and (not adj_endpoint or not adj_model):
        raise ValueError(
            "rubric_env rubrics contain verifier_soft/verifier_none but no adjudicator configured. "
            "Set adjudicator_endpoint and adjudicator_model in reward_kwargs."
        )

    results = []
    for rubric in rubrics:
        rubric_id = rubric.get("rubric_id", "unknown")
        mode = rubric.get("adjudication_mode", "")
        code = rubric.get("verifier_code") or ""
        func_name = rubric.get("verifier_function", "")
        description = rubric.get("description", "")

        entry: dict[str, Any] = {
            "rubric_id": rubric_id,
            "adjudication_mode": mode,
            "decision": "error",
            "verifier_output": None,
            "adjudicator_raw": None,
            "error": None,
        }

        if mode == "verifier_hard":
            vresult = _run_rubric_verifier(code, func_name, initial_db, final_db, final_answer, trajectory_path)
            entry["verifier_output"] = vresult
            if vresult.get("error"):
                entry["error"] = vresult["error"]
            elif vresult.get("decision") in ("pass", "fail"):
                entry["decision"] = vresult["decision"]
            else:
                entry["error"] = f"verifier_hard_no_decision: got keys {list(vresult.keys())}"

        elif mode == "verifier_soft":
            vresult = _run_rubric_verifier(code, func_name, initial_db, final_db, final_answer, trajectory_path)
            entry["verifier_output"] = vresult
            if vresult.get("error"):
                entry["error"] = vresult["error"]
            elif "observed" not in vresult:
                entry["error"] = f"verifier_soft_no_evidence: got keys {list(vresult.keys())}"
            else:
                try:
                    adj_result = _adjudicate_with_llm(
                        rubric_description=description,
                        task=task,
                        endpoint=adj_endpoint,
                        model=adj_model,
                        api_key=adj_api_key,
                        timeout=adj_timeout,
                        max_tokens=adj_max_tokens,
                        max_retries=adj_max_retries,
                        reasoning_effort=adj_reasoning_effort,
                        enable_thinking=adj_enable_thinking,
                        evidence=vresult,
                    )
                    entry["adjudicator_raw"] = adj_result.get("raw")
                    entry["decision"] = adj_result["decision"]
                    if adj_result["decision"] == "error":
                        entry["error"] = adj_result.get("error")
                except Exception as e:
                    entry["error"] = f"adjudicator_call_failed: {e}"

        elif mode == "verifier_none":
            try:
                adj_result = _adjudicate_with_llm(
                    rubric_description=description,
                    task=task,
                    endpoint=adj_endpoint,
                    model=adj_model,
                    api_key=adj_api_key,
                    timeout=adj_timeout,
                    max_tokens=adj_max_tokens,
                    max_retries=adj_max_retries,
                    reasoning_effort=adj_reasoning_effort,
                    enable_thinking=adj_enable_thinking,
                    trajectory=solution_str,
                    final_answer=str(final_answer),
                )
                entry["adjudicator_raw"] = adj_result.get("raw")
                entry["decision"] = adj_result["decision"]
                if adj_result["decision"] == "error":
                    entry["error"] = adj_result.get("error")
            except Exception as e:
                entry["error"] = f"adjudicator_call_failed: {e}"

        else:
            entry["error"] = f"unknown_adjudication_mode: {mode}"

        results.append(entry)

    passed = sum(1 for r in results if r["decision"] == "pass")
    failed = sum(1 for r in results if r["decision"] == "fail")
    error_count = sum(1 for r in results if r["decision"] == "error")
    total = len(results)
    base_score = passed / total if total > 0 else 0.0

    direct_call_count = int(extra_info.get("direct_call_fallback_count", 0))
    direct_call_penalty = min(direct_call_count, 5) * 1.0
    validation_error_count = int(extra_info.get("validation_error_count", 0))
    validation_error_penalty = min(validation_error_count, 5) * 1.0
    final_score = base_score - direct_call_penalty - validation_error_penalty

    return {
        "score": final_score,
        "label": f"rubric_env_{passed}/{total}",
        "rubric_env_results": json.dumps(results, default=str),
        "rubric_env_source": json.dumps(extra_info.get("rubric_env_source"), default=str),
        "rubric_passed": passed,
        "rubric_failed": failed,
        "rubric_error": error_count,
        "rubric_total": total,
        "reward_total": final_score,
        "reward_format_violation": 0.0,
        "reward_rubric_base": base_score,
        "reward_fallback_used": 0.0,
        "direct_call_fallback_count": direct_call_count,
        "direct_call_penalty": direct_call_penalty,
        "validation_error_count": validation_error_count,
        "validation_error_penalty": validation_error_penalty,
    }


def _verifier_has_error(verifier_result: dict[str, Any]) -> bool:
    """Check if verifier execution encountered an error."""
    return bool(verifier_result.get("error"))


_JUDGE_SYSTEM_PROMPT = """\
You are an impartial evaluator for tool-use agent task results with access to database verification. Based on the provided agent trajectory AND the code-based verification results from querying the database, decide the task outcome. The trajectory is generated by a tool-use agent interacting with a synthesized environment. The environment provides a set of tools to help the agent complete the task.

### Input
- task_json: dict containing the user task, execution budget, actual execution steps, and the agent trajectory.
- verification_json: dict containing verification code, reasoning, success_criteria, failure_criteria, and code execution results that verified the database state changes.

### Classification Categories
- Completed: all required steps were successfully executed, AND the database state confirms the task was completed.
- Partially Completed: partial progress was made, or the database state shows the task is not fully completed.
- Environment Error: the agent is blocked by server or environment error, e.g., 5xx errors such as "Internal Server Error", or the server cannot process valid tool calls.
- Agent Error: the agent made mistakes, used invalid parameters, or failed to complete the user's instruction due to agent-side issues.

### Priority Order for Classification
1. Completed (trajectory shows success AND database confirms it)
2. Environment Error (blocked by server or environment error)
3. Agent Error (agent-side issues, e.g., invalid tool arguments, hallucination)
4. Partially Completed (everything else unfinished or database state mismatch)

### Key Considerations
- The verification_json contains checks performed on the database states before and after agent execution.
- Use the verification code execution results to help judge task completion.
- The verification_json provides success_criteria and failure_criteria describing how to interpret state differences.
- The verification results may be empty, erroneous, or inaccurate. Do not fully rely on them. Comprehensively consider the trajectory information to judge task completion.

### Output Format (must be valid JSON)
{"reasoning": "<explanation considering both trajectory and verification results>", "confidence_score": [<int>, <int>, <int>, <int>], "classification": "<Completed | Partially Completed | Environment Error | Agent Error>", "evidence": {"iterations": <int>, "error_signals": ["<important error messages>"], "last_actions": ["<summaries of last few actions>"], "database_verification": "<summary of database state changes>"}}\
"""

_CLASSIFICATION_SCORE = {
    "completed": 1.0,
    "partially completed": 0.1,
    "environment error": 0.0,
    "agent error": 0.0,
}

_CLASSIFICATION_CANONICAL = {
    "completed": "Completed",
    "partially completed": "Partially Completed",
    "environment error": "Environment Error",
    "agent error": "Agent Error",
}


def _parse_judge_classification(text: str) -> tuple[float, str]:
    """Parse judge output → (score, classification_string).

    1. JSON parse → extract 'classification' field
    2. Regex fallback for partial JSON
    3. Score mapping:
       - Completed → 1.0
       - Partially Completed → 0.1
       - Environment Error → 0.0
       - Agent Error → 0.0
    """
    classification = ""

    # Try full JSON parse
    try:
        parsed = json.loads(text)
        classification = str(parsed.get("classification", "")).strip()
    except Exception:
        pass

    # Regex fallback
    if not classification:
        m = re.search(r'"classification"\s*:\s*"([^"]+)"', text)
        if m:
            classification = m.group(1).strip()

    key = classification.lower()
    score = _CLASSIFICATION_SCORE.get(key, 0.0)
    canonical = _CLASSIFICATION_CANONICAL.get(key, classification or "Agent Error")
    return score, canonical


def _judge_with_llm(
    task: str,
    trajectory: str,
    final_answer: str,
    verifier_code: str,
    verifier_reasoning: str,
    success_criteria: str,
    failure_criteria: str,
    verifier_result: dict[str, Any],
    endpoint: str,
    model: str,
    api_key: str,
    timeout: float,
    max_tokens: int = 768,
    reasoning_effort: str | None = None,
    enable_thinking: bool | None = None,
) -> tuple[float, str, str]:
    task_json = {
        "task": task,
        "agent_trajectory": trajectory,
    }
    verification_json = {
        "verification_code": verifier_code,
        "reasoning": verifier_reasoning,
        "success_criteria": success_criteria,
        "failure_criteria": failure_criteria,
        "code_execution_result": verifier_result,
    }
    user_msg = (
        f"## task_json\n{json.dumps(task_json, ensure_ascii=False)}\n\n"
        f"## verification_json\n{json.dumps(verification_json, ensure_ascii=False)}"
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    effort = reasoning_effort
    if effort:
        payload["reasoning_effort"] = effort
    if enable_thinking is not None:
        payload["enable_thinking"] = enable_thinking
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    resp = requests.post(endpoint.rstrip("/") + "/chat/completions", json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()

    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    score, classification = _parse_judge_classification(content)

    return score, classification, content


def compute_score(
    data_source,
    solution_str,
    ground_truth,
    extra_info=None,
    **kwargs,
):
    """Hybrid AWM reward: format violation early penalty + outcome verification.

    This function is called by verl reward manager with `(data_source, solution_str,
    ground_truth, extra_info)` signature.
    """
    extra_info = extra_info or {}

    # If the rollout explicitly carries format violation, fail fast.
    if bool(extra_info.get("format_violation", False)):
        return {
            "score": -1.0,
            "label": "format_violation",
            "verifier_result": {},
            "judge_raw": "",
            "reward_total": -1.0,
            "reward_format_violation": 1.0,
            "reward_judge": 0.0,
            "reward_fallback_used": 0.0,
            "direct_call_fallback_count": int(extra_info.get("direct_call_fallback_count", 0)),
            "direct_call_penalty": 0.0,
            "validation_error_count": int(extra_info.get("validation_error_count", 0)),
            "validation_error_penalty": 0.0,
            **_outcome_to_components("format_violation", "verifier"),
            **_outcome_to_components("agent_error", "judge"),
        }

    # ========= rubric_env switch =========
    use_rubric_env = kwargs.get("use_rubric_env", False)
    rubric_env_rubrics = extra_info.get("rubric_env_rubrics")

    if use_rubric_env:
        if not rubric_env_rubrics:
            raise ValueError("use_rubric_env=True but no rubric_env_rubrics in extra_info")
        return _compute_rubric_env_score(extra_info, rubric_env_rubrics, solution_str=solution_str, **kwargs)

    verifier_code = extra_info.get("verifier_code", "")
    initial_db_path = extra_info.get("initial_db_path")
    final_db_path = extra_info.get("final_db_path")
    final_answer = extra_info.get("final_answer") or solution_str
    task = extra_info.get("task") or ground_truth or ""

    verifier_result = _run_verifier(
        verifier_code=verifier_code,
        initial_db_path=initial_db_path,
        final_db_path=final_db_path,
        final_answer=final_answer,
    )

    judge_endpoint = kwargs.get("judge_endpoint") or extra_info.get("judge_endpoint")
    judge_model = kwargs.get("judge_model") or extra_info.get("judge_model")
    judge_api_key = kwargs.get("judge_api_key") or extra_info.get("judge_api_key") or "EMPTY"
    judge_timeout = float(kwargs.get("judge_timeout", extra_info.get("judge_timeout", 180)))
    judge_max_tokens = int(kwargs.get("judge_max_tokens") or extra_info.get("judge_max_tokens") or 768)
    judge_max_retries = int(kwargs.get("judge_max_retries", extra_info.get("judge_max_retries", 5)))
    judge_reasoning_effort = kwargs.get("judge_reasoning_effort") or extra_info.get("judge_reasoning_effort")
    judge_enable_thinking = (
        kwargs["judge_enable_thinking"] if "judge_enable_thinking" in kwargs else extra_info.get("judge_enable_thinking")
    )

    verifier_error = _verifier_has_error(verifier_result)

    # Fallback to score=0 if no online judge is configured.
    # Without judge, we cannot reliably determine task completion because
    # AWM verifier code returns DB state diffs, not pass/fail verdicts.
    if not judge_endpoint or not judge_model:
        return {
            "score": 0.0,
            "label": "no_judge_fallback",
            "verifier_error": verifier_error,
            "verifier_result": verifier_result,
            "judge_raw": "",
            "reward_total": 0.0,
            "reward_format_violation": 0.0,
            "reward_judge": 0.0,
            "reward_fallback_used": 1.0,
            "direct_call_fallback_count": int(extra_info.get("direct_call_fallback_count", 0)),
            "direct_call_penalty": 0.0,
            "validation_error_count": int(extra_info.get("validation_error_count", 0)),
            "validation_error_penalty": 0.0,
            **_outcome_to_components("others", "verifier"),
            **_outcome_to_components("others", "judge"),
        }

    try:
        score, classification, judge_raw = None, None, None
        last_exc = None
        for attempt in range(judge_max_retries):
            try:
                score, classification, judge_raw = _judge_with_llm(
                    task=str(task),
                    trajectory=str(solution_str),
                    final_answer=str(final_answer),
                    verifier_code=str(verifier_code),
                    verifier_reasoning=str(extra_info.get("verifier_reasoning", "")),
                    success_criteria=str(extra_info.get("verifier_success_criteria", "")),
                    failure_criteria=str(extra_info.get("verifier_failure_criteria", "")),
                    verifier_result=verifier_result,
                    endpoint=str(judge_endpoint),
                    model=str(judge_model),
                    api_key=str(judge_api_key),
                    timeout=judge_timeout,
                    max_tokens=judge_max_tokens,
                    reasoning_effort=judge_reasoning_effort,
                    enable_thinking=judge_enable_thinking,
                )
                break
            except Exception as e:
                last_exc = e
                if attempt < judge_max_retries - 1:
                    import time
                    wait = min(2 ** attempt * 2, 30)
                    logger.warning("Judge attempt %d/%d failed (%s), retrying in %ds...", attempt + 1, judge_max_retries, e, wait)
                    time.sleep(wait)
        if score is None:
            raise last_exc
        # Penalize direct-call fallback usage (unrecognized tool → call_tool auto-conversion)
        direct_call_count = int(extra_info.get("direct_call_fallback_count", 0))
        direct_call_penalty = min(direct_call_count, 5) * 1.0
        # Penalize validation errors (agent parameter mistakes)
        validation_error_count = int(extra_info.get("validation_error_count", 0))
        validation_error_penalty = min(validation_error_count, 5) * 1.0
        score = score - direct_call_penalty - validation_error_penalty

        return {
            "score": score,
            "label": _normalize_outcome(classification),
            "judge_classification": classification,
            "verifier_error": verifier_error,
            "verifier_result": verifier_result,
            "judge_raw": judge_raw,
            "reward_total": float(score),
            "reward_format_violation": 0.0,
            "reward_judge": float(score + direct_call_penalty + validation_error_penalty),
            "reward_fallback_used": 0.0,
            "direct_call_fallback_count": direct_call_count,
            "direct_call_penalty": direct_call_penalty,
            "validation_error_count": validation_error_count,
            "validation_error_penalty": validation_error_penalty,
            **_outcome_to_components(_normalize_outcome(classification), "judge"),
        }
    except Exception as e:
        logger.warning("Judge request failed, fallback to score=0: %s", e)
        return {
            "score": 0.0,
            "label": "judge_error_fallback",
            "verifier_error": verifier_error,
            "verifier_result": verifier_result,
            "judge_raw": "",
            "judge_error": str(e),
            "reward_total": 0.0,
            "reward_format_violation": 0.0,
            "reward_judge": 0.0,
            "reward_fallback_used": 1.0,
            "direct_call_fallback_count": int(extra_info.get("direct_call_fallback_count", 0)),
            "direct_call_penalty": 0.0,
            "validation_error_count": int(extra_info.get("validation_error_count", 0)),
            "validation_error_penalty": 0.0,
            **_outcome_to_components("others", "judge"),
        }
