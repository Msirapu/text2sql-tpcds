"""
Query Planner — deterministic multi-question detection + LLM planning
"""

import logging
import re
from typing import List, Dict

logger = logging.getLogger(__name__)


PLANNER_SYSTEM_PROMPT = """You plan SQL query execution for the connected database.

Given a question and conversation history, return JSON:

{
  "is_complex": false,
  "resolved_question": "standalone question with references resolved",
  "execution_strategy": "SIMPLE",
  "merge_mode": "NONE",
  "sub_questions": [
    {
      "id": 1,
      "question": "...",
      "depends_on": [],
      "is_final_answer": true
    }
  ]
}

Execution strategies:

- SIMPLE:
  Single question requiring one SQL query.

- PARALLEL_MERGE:
  Multiple independent questions that can be executed independently.
  This includes q1)/q2) markers, numbered lists, or multiple distinct
  questions joined with "and", "and also", etc.

- SEQUENTIAL:
  A question depends on the result of a previous question.

Merge modes:

- NONE:
  Used for SIMPLE and SEQUENTIAL.

- MULTIPLE_TABLES:
  Used when the user asks for multiple independent results that should
  be displayed separately.

- COMBINE:
  Used only when the original question explicitly asks to combine,
  compare, calculate, derive, or synthesize multiple results.

IMPORTANT:

When multiple independent questions are detected, use PARALLEL_MERGE.

For independent questions, use MULTIPLE_TABLES by default.

Use COMBINE only when the original question explicitly requires a
calculation, comparison, ratio, percentage, difference, growth, sum,
or other derived result.

Return only JSON, no other text.
"""


async def plan_query(
    question: str,
    conversation_history: List[Dict],
    settings,
    span=None
) -> Dict:

    from backend.llm.client import call_llm, extract_json

    # Deterministically handle the common multi-question case before
    # asking the LLM. This prevents truncated planner JSON from silently
    # degrading a multi-result request into SIMPLE.
    deterministic_plan = _detect_independent_questions(question)
    if deterministic_plan:
        logger.info(
            "Planner: deterministic multi-question plan "
            f"(sub_questions={len(deterministic_plan['sub_questions'])})"
        )
        return deterministic_plan

    history_text = _format_history_brief(conversation_history)
    messages = [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"History:\n{history_text}\n\n"
            f"Question: {question}\n\n"
            f"Return JSON plan."
        )}
    ]

    try:
        response_text, input_tokens, output_tokens = await call_llm(
            messages=messages,
            settings=settings,
            json_mode=False,
            max_tokens=1000
        )

        if span:
            span.record_llm_call(
                name="planner",
                model=settings.llm_model_name,
                prompt_messages=messages,
                completion=response_text,
                input_tokens=input_tokens,
                output_tokens=output_tokens
            )

        plan = extract_json(response_text)
        if not plan:
            logger.warning(
                "Planner returned unparseable response. "
                f"Raw planner output: {response_text!r}"
            )
            return _make_simple_plan(question)

        plan = _normalize_plan(plan, question)
        logger.info(
            f"Planner: {plan['execution_strategy']} "
            f"merge_mode={plan.get('merge_mode', 'NONE')} "
            f"(in={input_tokens} out={output_tokens})"
        )
        return plan

    except Exception as e:
        logger.error(f"Planner failed: {e} — retrying once")
        try:
            response_text2, input_tokens2, output_tokens2 = await call_llm(
                messages=messages,
                settings=settings,
                json_mode=False,
                max_tokens=1000
            )
            plan = extract_json(response_text2)
            if plan:
                plan = _normalize_plan(plan, question)
                return plan

            logger.warning(
                "Planner retry returned unparseable response. "
                f"Raw planner output: {response_text2!r}"
            )
        except Exception as e2:
            logger.error(f"Planner retry also failed: {e2}")

        deterministic_plan = _detect_independent_questions(question)
        if deterministic_plan:
            return deterministic_plan
        return _make_simple_plan(question)


def _normalize_plan(plan: Dict, question: str) -> Dict:
    plan.setdefault("resolved_question", question)
    plan.setdefault("is_complex", False)
    plan.setdefault("execution_strategy", "SIMPLE")
    plan.setdefault("merge_mode", "NONE")

    if not plan.get("sub_questions"):
        plan["sub_questions"] = [{
            "id": 1,
            "question": plan["resolved_question"],
            "depends_on": [],
            "is_final_answer": True
        }]

    if plan["execution_strategy"] == "PARALLEL_MERGE":
        plan["is_complex"] = True
        if plan.get("merge_mode") not in ("MULTIPLE_TABLES", "COMBINE"):
            plan["merge_mode"] = "MULTIPLE_TABLES"

    return plan


def _detect_independent_questions(question: str) -> Dict | None:
    text = " ".join(str(question).strip().split())
    if not text:
        return None

    # q1) ... q2) ...
    matches = list(re.finditer(
        r"(?:^|\s)(?:q|question)\s*(\d+)\s*[\)\.:]\s*",
        text, flags=re.IGNORECASE
    ))
    if len(matches) >= 2:
        parts = []
        for i, match in enumerate(matches):
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            part = text[start:end].strip(" \t\r\n-")
            if part:
                parts.append(part)
        if len(parts) >= 2:
            return _make_parallel_plan(parts, text)

    # 1) ... 2) ...
    matches = list(re.finditer(r"(?:^|\s)(\d+)\s*[\)\.:]\s*", text))
    if len(matches) >= 2:
        parts = []
        for i, match in enumerate(matches):
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            part = text[start:end].strip(" \t\r\n-")
            if part:
                parts.append(part)
        if len(parts) >= 2:
            return _make_parallel_plan(parts, text)

    # "What is X? What is Y?"
    question_marks = [m.end() for m in re.finditer(r"\?", text)]
    if len(question_marks) >= 2:
        parts = []
        start = 0
        for end in question_marks:
            part = text[start:end].strip()
            if part:
                parts.append(part)
            start = end
        trailing = text[start:].strip()
        if trailing:
            parts.append(trailing)
        if len(parts) >= 2 and all(p.endswith("?") for p in parts):
            return _make_parallel_plan(parts, text)

    return None


def _make_parallel_plan(parts: List[str], resolved_question: str) -> Dict:
    return {
        "is_complex": True,
        "resolved_question": resolved_question,
        "execution_strategy": "PARALLEL_MERGE",
        "merge_mode": "MULTIPLE_TABLES",
        "sub_questions": [
            {
                "id": idx,
                "question": part,
                "depends_on": [],
                "is_final_answer": False
            }
            for idx, part in enumerate(parts, start=1)
        ]
    }


def _format_history_brief(history: List[Dict]) -> str:
    if not history:
        return "No history."
    recent = history[-6:]
    return "\n".join(
        f"{turn.get('role', '')}: {str(turn.get('content', ''))[:200]}"
        for turn in recent
    )


def _make_simple_plan(question: str) -> Dict:
    return {
        "is_complex": False,
        "resolved_question": question,
        "execution_strategy": "SIMPLE",
        "merge_mode": "NONE",
        "sub_questions": [{
            "id": 1,
            "question": question,
            "depends_on": [],
            "is_final_answer": True
        }]
    }
