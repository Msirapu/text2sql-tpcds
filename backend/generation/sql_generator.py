"""
SQL Generator — Phase 4
========================
Generates SQL from the compressed blueprint built by
executor._build_sql_blueprint(). The blueprint carries all
query-specific schema knowledge (tables, columns, join conditions,
literal translations). This file contains only universal SQL rules —
no table names, no domain-specific patterns, no hardcoded join logic.

The SQL dialect and a short domain description are read from settings
rather than hardcoded, so this file works unmodified regardless of
which schema/database this deployment is pointed at.

Join type (LEFT vs INNER) is left entirely to the model's own SQL
reasoning based on the question and the schema it is given. The
critical prerequisite for this to work correctly is that the
blueprint actually contains the tables the query needs — that is
handled upstream by Track A relationship expansion + the reranker's
relevance filtering (see reranker.py), not by this file.
"""
import logging
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


async def _build_system_prompt(settings) -> str:
    """
    Build the system prompt from the Langfuse-hosted (or hardcoded-default
    fallback) template, filling in dialect/domain from settings — falling
    back to generic, non-domain-specific defaults if those are unset.
    """
    from backend.prompts.manager import get_prompt

    dialect = settings.sql_dialect or "SQL"
    domain = settings.domain_description or "the connected database"

    template, _ = await get_prompt("sql_generation_system_prompt")
    return template.format(dialect=dialect, domain=domain)


def _extract_sql_from_response(text: str) -> Optional[str]:
    from backend.llm.client import extract_json

    parsed = extract_json(text)
    if parsed and parsed.get("generated_sql"):
        return parsed["generated_sql"].strip()

    match = re.search(r'"generated_sql"\s*:\s*"(.*?)(?:"\s*}|$)', text, re.DOTALL)
    if match:
        sql = match.group(1).strip()
        sql = sql.replace('\\n', ' ').replace('\\"', '"')
        if sql.upper().startswith("SELECT"):
            return sql

    match = re.search(r'(SELECT\s+.+?)(?:;?\s*$)', text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip().rstrip(';')

    return None


async def generate_sql(
    question: str,
    reranked_schema: Dict,
    semantic_anchors: List[Dict],
    compressed_context: str,
    settings,
    span=None
) -> Tuple[Optional[str], str]:
    from backend.llm.client import call_llm

    if len(compressed_context) > 8000:
        compressed_context = compressed_context[:8000] + "\n[truncated]"

    user_prompt = (
        f"Question: {question}\n\n"
        f"Blueprint:\n{compressed_context}\n\n"
        f"Return JSON: {{\"generated_sql\": \"SELECT ...\"}}"
    )

    messages = [
        {"role": "system", "content": await _build_system_prompt(settings)},
        {"role": "user", "content": user_prompt}
    ]

    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages,
        settings=settings,
        json_mode=False,
        max_tokens=2000
    )

    logger.info(f"SQL gen: in={input_tokens} out={output_tokens} TPM={input_tokens+output_tokens}")

    if span:
        span.record_llm_call(
            name="sql_generation",
            model=settings.llm_model_name,
            prompt_messages=messages,
            completion=response_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens
        )

    sql = _extract_sql_from_response(response_text)
    if not sql:
        logger.error(f"Could not extract SQL from: {response_text[:200]}")
        return None, response_text

    logger.info(f"SQL: {sql[:100]}...")
    return sql, response_text