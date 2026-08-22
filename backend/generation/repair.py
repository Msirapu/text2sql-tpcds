"""
Self-Healing Repair Loop
Critic: max_tokens=300, no json_mode
Repair: max_tokens=2000, no json_mode
TPM per repair cycle: ~550 (critic) + ~1,800 (repair) = ~2,350 tokens
"""
import re
import logging
from typing import List, Dict, Tuple, Optional, Any

logger = logging.getLogger(__name__)

CRITIC_SYSTEM_PROMPT = """You audit SQL logic for analytical queries.
Check: correct tables joined, right WHERE filters, proper aggregation, no double-counting.
Return JSON: {"logic_is_sound": true, "critic_feedback": "", "issues_found": []}"""

REPAIR_SYSTEM_PROMPT = """Fix broken SQL for analytical queries against the connected database.
Given failure reason and previous attempts, generate corrected SQL.
Do NOT repeat previously failed SQL queries.
Return JSON: {"generated_sql": "SELECT ..."}"""


async def run_critic(question, sql, reranked_schema, settings, span=None) -> Tuple[bool, str]:
    from backend.llm.client import call_llm, extract_json

    schema_summary = ", ".join(reranked_schema.keys()) if reranked_schema else "unknown"
    messages = [
        {"role": "system", "content": CRITIC_SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"Question: {question}\nSQL:\n{sql}\nTables: {schema_summary}\n"
            f"Is logic sound? Return JSON."
        )}
    ]

    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages, settings=settings, json_mode=False, max_tokens=300
    )

    logger.info(f"Critic: in={input_tokens} out={output_tokens}")
    if span:
        span.record_llm_call(
            name="semantic_critic", model=settings.llm_model_name,
            prompt_messages=messages, completion=response_text,
            input_tokens=input_tokens, output_tokens=output_tokens
        )

    parsed = extract_json(response_text)
    if parsed:
        return parsed.get("logic_is_sound", True), parsed.get("critic_feedback", "")
    return True, ""


async def repair_sql(repair_reason, error_details, failed_sql, question,
                     reranked_schema, semantic_anchors, sql_history, settings, span=None) -> Optional[str]:
    from backend.llm.client import call_llm, extract_json

    history_text = "\n\n".join([f"Attempt {i+1}:\n{sql}" for i, sql in enumerate(sql_history)])
    anchor_text = "\n".join([
        f"  '{a['meaning']}' = {a['table']}.{a['column']}='{a['literal']}'"
        for a in semantic_anchors
    ]) if semantic_anchors else "None"

    messages = [
        {"role": "system", "content": REPAIR_SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"Question: {question}\n"
            f"Failure: {repair_reason} — {error_details}\n"
            f"Tables: {', '.join(reranked_schema.keys())}\n"
            f"Literal translations:\n{anchor_text}\n"
            f"Previous failed attempts (do NOT repeat):\n{history_text}\n"
            f"Return fixed SQL as JSON."
        )}
    ]

    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages, settings=settings, json_mode=False, max_tokens=2000
    )

    logger.info(f"Repair: in={input_tokens} out={output_tokens}")
    if span:
        span.record_llm_call(
            name=f"repair", model=settings.llm_model_name,
            prompt_messages=messages, completion=response_text,
            input_tokens=input_tokens, output_tokens=output_tokens
        )

    parsed = extract_json(response_text)
    if parsed and parsed.get("generated_sql"):
        sql = parsed["generated_sql"].strip()
        logger.info(f"Repair SQL: {sql[:80]}...")
        return sql

    # Fallback: extract raw SELECT
    match = re.search(r'(SELECT\s+.+?)(?:;?\s*$)', response_text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip().rstrip(';')

    return None


async def execute_with_healing(
    initial_sql, question, reranked_schema, semantic_anchors,
    allowed_tables, max_rows, settings, span=None
) -> Tuple[Optional[str], List[Dict[str, Any]], str, int, int]:
    from backend.execution.ast_check import validate_sql, clean_sql
    from backend.execution.db_executor import execute_query

    max_attempts = settings.max_repair_attempts
    sql_history = []
    current_sql = initial_sql
    total_repairs = 0

    for attempt in range(1, max_attempts + 1):
        logger.info(f"Attempt {attempt}/{max_attempts}")
        cleaned_sql = clean_sql(current_sql)

        is_valid, ast_error = validate_sql(cleaned_sql, allowed_tables)
        if not is_valid:
            sql_history.append(cleaned_sql)
            if attempt == max_attempts:
                return None, [], f"Security check failed: {ast_error}", 0, total_repairs
            repaired = await repair_sql("SYNTAX_COMPILER_ERROR", ast_error, cleaned_sql,
                question, reranked_schema, semantic_anchors, sql_history, settings, span)
            if repaired:
                current_sql = repaired
                total_repairs += 1
            continue

        rows, db_error, exec_time_ms = await execute_query(cleaned_sql, settings, max_rows)
        if span:
            span.add_event(f"execution_attempt_{attempt}", {
                "sql": cleaned_sql[:200], "rows": len(rows),
                "time_ms": exec_time_ms, "error": db_error
            })

        if db_error:
            sql_history.append(cleaned_sql)
            if attempt == max_attempts:
                return cleaned_sql, [], db_error, 0, total_repairs
            repaired = await repair_sql("SYNTAX_COMPILER_ERROR", db_error, cleaned_sql,
                question, reranked_schema, semantic_anchors, sql_history, settings, span)
            if repaired:
                current_sql = repaired
                total_repairs += 1
            continue

        if len(rows) == 0:
            sql_history.append(cleaned_sql)
            if attempt == max_attempts:
                return cleaned_sql, [], "No results", 0, total_repairs
            repaired = await repair_sql("SEMANTIC_EMPTY_SET",
                "0 rows. Check literal values and JOIN conditions.",
                cleaned_sql, question, reranked_schema, semantic_anchors,
                sql_history, settings, span)
            if repaired:
                current_sql = repaired
                total_repairs += 1
            continue

        is_sound, feedback = await run_critic(question, cleaned_sql, reranked_schema, settings, span)
        if span:
            span.add_event(f"critic_{attempt}", {"sound": is_sound, "feedback": feedback})

        if not is_sound:
            sql_history.append(cleaned_sql)
            if attempt == max_attempts:
                return cleaned_sql, rows, f"Logic flaw: {feedback}", len(rows), total_repairs
            repaired = await repair_sql("SEMANTIC_LOGIC_FLAW", feedback, cleaned_sql,
                question, reranked_schema, semantic_anchors, sql_history, settings, span)
            if repaired:
                current_sql = repaired
                total_repairs += 1
            continue

        logger.info(f"Success: {len(rows)} rows, {total_repairs} repairs")
        return cleaned_sql, rows, "", len(rows), total_repairs

    return current_sql, [], "Max attempts exceeded", 0, total_repairs
