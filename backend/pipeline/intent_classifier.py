"""
Intent Classifier
===================
Distinguishes real data questions from questions about the schema
itself (metadata) and chitchat, so the Business tab can answer the
latter directly and honestly instead of running them through the
SQL-generation pipeline — where they previously either produced a
nonsense query or errored out, since there's no SQL that answers
"how many tables do you have."

METADATA_DISCOVERY answers are grounded strictly in the real schema
tree (same one Track A uses — reused via track_a.fetch_schema_from_cosmos
so this always reflects analyst-created tables too, not a stale
snapshot). The prompt explicitly forbids stating any table, column, or
datatype not present in the injected listing, and a set of computed
facts (table count, table names) is injected alongside the raw
listing so the model doesn't need to count a list itself, which is a
common source of small hallucinated errors.

If the model isn't confident which bucket a question falls into, or a
metadata question can't be answered from what's actually in the
schema, intent comes back UNCLEAR with a clarifying_question to ask
the user — never a guess dressed up as an answer.
"""

import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

VALID_INTENTS = {"SQL_RETRIEVAL", "METADATA_DISCOVERY", "CHITCHAT", "UNCLEAR"}


def _collect_leaves(node: Dict) -> List[Dict]:
    # A real table always has a "columns" key — testing for that rather
    # than "has no children" correctly skips an empty domain container
    # (e.g. after all its analyst-created tables were dropped) instead
    # of miscounting it as a phantom table. See track_a.py's identical
    # fix for how this was found (miscounted a real table count by one).
    if "columns" in node:
        return [node]
    leaves = []
    for child in node.get("nodes", []):
        if isinstance(child, dict):
            leaves.extend(_collect_leaves(child))
    return leaves


def _format_schema_context(tree: Optional[Dict], max_tables: int = 60) -> str:
    if not tree:
        return "No schema information available."

    table_names = []
    lines = []
    count = 0
    for domain_node in tree.get("nodes", []):
        domain_title = domain_node.get("title", "")
        for leaf in _collect_leaves(domain_node):
            if count >= max_tables:
                break
            title = leaf.get("title", "")
            if not title:
                continue
            table_names.append(title)
            columns = leaf.get("columns", {})
            col_parts = []
            if isinstance(columns, dict):
                for col_name, col_info in columns.items():
                    col_type = col_info.get("type", "") if isinstance(col_info, dict) else ""
                    col_parts.append(f"{col_name}:{col_type}" if col_type else col_name)
            summary = leaf.get("summary", "")
            lines.append(
                f"- {title} [{domain_title}]"
                + (f" — {summary[:120]}" if summary else "")
                + f"\n    columns: {', '.join(col_parts)}"
            )
            count += 1

    computed_facts = (
        f"Computed facts:\n"
        f"  Total tables: {len(table_names)}\n"
        f"  Table names: {', '.join(table_names)}\n"
    )

    return computed_facts + "\nTable listing:\n" + "\n".join(lines)


def _format_history(history: List[Dict], max_turns: int = 6) -> str:
    if not history:
        return "No previous conversation."
    recent = history[-max_turns:]
    return "\n".join(
        f"{turn.get('role', '')}: {str(turn.get('content', ''))[:200]}"
        for turn in recent
    )


async def classify_intent(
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
    system_prompt, _ = await get_prompt("intent_classifier_prompt")

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": (
            f"{schema_context}\n\n"
            f"Conversation so far:\n{history_text}\n\n"
            f"Question: {question}\n\n"
            f"Return JSON."
        )}
    ]

    try:
        response_text, input_tokens, output_tokens = await call_llm(
            messages=messages, settings=settings, json_mode=False, max_tokens=500
        )
    except Exception as e:
        logger.error(f"Intent classification call failed: {e} — defaulting to SQL_RETRIEVAL")
        return {"intent": "SQL_RETRIEVAL", "answer": None, "clarifying_question": None}

    if span:
        span.record_llm_call(
            name="intent_classifier", model=settings.llm_model_name,
            prompt_messages=messages, completion=response_text,
            input_tokens=input_tokens, output_tokens=output_tokens
        )

    parsed = extract_json(response_text)
    if not parsed or parsed.get("intent") not in VALID_INTENTS:
        logger.warning(
            f"Intent classifier returned unparseable/invalid response: {response_text[:200]!r} "
            f"— defaulting to SQL_RETRIEVAL"
        )
        return {"intent": "SQL_RETRIEVAL", "answer": None, "clarifying_question": None}

    return {
        "intent": parsed["intent"],
        "answer": parsed.get("answer"),
        "clarifying_question": parsed.get("clarifying_question"),
    }
