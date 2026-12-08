"""
DDL Generator — NL -> DDL Intent
==================================
Classifies an analyst's natural-language request into one of four
shapes and, for the simple ones, drafts the DDL directly. The LLM
never executes anything — every DDL this produces still goes through
ddl_guard.py's strict allowlist validation and an explicit analyst
confirmation before backend/execution/ddl_executor.py ever touches
the database.

compute_preview is deliberately NOT turned into SQL here — an
aggregated/grouped request ("total revenue per store per year") is
just a normal analytical question, so it's handed to the EXISTING,
already-audited SELECT-only pipeline (pipeline/executor.py::
execute_sub_question) by the route handler, exactly like a Business
tab query. Only the final "attach this as a view" step produces new
DDL, built deterministically from the preview SQL — see
api/routes/analyst.py.
"""

import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

VALID_INTENTS = {"create_table", "add_column", "compute_preview", "drop", "describe", "update_metadata", "unknown"}


def _format_schema_context(tree: Optional[Dict], max_tables: int = 40) -> str:
    if not tree:
        return "No schema context available."

    lines = []
    count = 0
    for domain_node in tree.get("nodes", []):
        for leaf in _collect_leaves(domain_node):
            if count >= max_tables:
                break
            title = leaf.get("title", "")
            columns = leaf.get("columns", {})
            col_names = list(columns.keys())[:12] if isinstance(columns, dict) else []
            lines.append(f"{title}({', '.join(col_names)})")
            count += 1
    return "\n".join(lines)


def _collect_leaves(node: Dict) -> List[Dict]:
    # A real table always has a "columns" key — see track_a.py's
    # identical fix for why "has no children" misidentifies an empty
    # domain container as a phantom table.
    if "columns" in node:
        return [node]
    leaves = []
    for child in node.get("nodes", []):
        if isinstance(child, dict):
            leaves.extend(_collect_leaves(child))
    return leaves


def _format_history(history: List[Dict], max_turns: int = 6) -> str:
    if not history:
        return "No previous conversation."
    recent = history[-max_turns:]
    return "\n".join(
        f"{turn.get('role', '')}: {str(turn.get('content', ''))[:300]}"
        for turn in recent
    )


async def classify_and_generate(
    question: str,
    conversation_history: List[Dict],
    settings,
    span=None
) -> Dict:
    from backend.llm.client import call_llm, extract_json
    from backend.prompts.manager import get_prompt
    from backend.retrieval.track_a import fetch_schema_from_cosmos

    tree = await fetch_schema_from_cosmos(settings)
    schema_context = _format_schema_context(tree)
    history_text = _format_history(conversation_history)
    system_prompt, _ = await get_prompt("ddl_generator_prompt")

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": (
            f"Known tables and columns:\n{schema_context}\n\n"
            f"Conversation so far:\n{history_text}\n\n"
            f"Analyst request: {question}\n\n"
            f"Return JSON."
        )}
    ]

    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages, settings=settings, json_mode=False, max_tokens=900
    )

    if span:
        span.record_llm_call(
            name="analyst_ddl_intent", model=settings.llm_model_name,
            prompt_messages=messages, completion=response_text,
            input_tokens=input_tokens, output_tokens=output_tokens
        )

    parsed = extract_json(response_text)
    if not parsed or parsed.get("intent") not in VALID_INTENTS:
        logger.warning(f"DDL generator returned unparseable/invalid response: {response_text[:200]!r}")
        return {
            "intent": "unknown",
            "ddl": None,
            "table_name": None,
            "column_name": None,
            "explanation": "I couldn't understand that request. Could you rephrase it?",
            "metadata_questions": []
        }

    ddl = parsed.get("ddl")
    if ddl:
        ddl = str(ddl).strip().rstrip(";")

    raw_questions = parsed.get("metadata_questions", [])
    metadata_questions = [
        {"key": str(q["key"]), "question": str(q["question"])}
        for q in raw_questions
        if isinstance(q, dict) and q.get("key") and q.get("question")
    ] if isinstance(raw_questions, list) else []

    # table_summary/table_grain feed the PageIndex search/discovery index
    # directly (see sync_schema_tree) — too load-bearing to leave to the
    # LLM's compliance with the "always include" prompt instruction alone.
    if parsed["intent"] == "create_table":
        existing_keys = {q["key"] for q in metadata_questions}
        required = [
            {"key": "table_summary", "question": "What does this table represent?"},
            {"key": "table_grain", "question": "What does one row in this table represent?"},
        ]
        metadata_questions = [q for q in required if q["key"] not in existing_keys] + metadata_questions

    return {
        "intent": parsed["intent"],
        "ddl": ddl or None,
        "table_name": parsed.get("table_name"),
        "column_name": parsed.get("column_name"),
        "explanation": parsed.get("explanation", ""),
        "metadata_questions": metadata_questions,
        # Only populated for update_metadata — see prompt below.
        "metadata_field": parsed.get("metadata_field"),
        "metadata_value": parsed.get("metadata_value"),
        "literal_value": parsed.get("literal_value"),
    }
