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
import re
import logging
from typing import Dict, List, Tuple, Optional

logger = logging.getLogger(__name__)


def _build_system_prompt(settings) -> str:
    """
    Build the system prompt using dialect/domain info from settings,
    falling back to generic, non-domain-specific defaults if unset.
    """
    dialect = getattr(settings, "sql_dialect", None) or "SQL"
    domain = getattr(settings, "domain_description", None) or "the connected database"

    return f"""You are a {dialect} expert for {domain}.
Generate syntactically correct {dialect} from the blueprint provided.

RULES:
1. Use ONLY the tables and columns listed in the blueprint
2. Use EXACT literal values from the translations section — never substitute plain English
3. Use the join conditions exactly as listed in the blueprint
4. Prefer explicit date/year columns present in the blueprint over date-extraction functions
5. Use COUNT(DISTINCT <natural key column>) for entity/transaction counts when the blueprint's
   grain notes indicate the fact table has multiple rows per transaction — never COUNT(*) in that case
6. Use the metric column that belongs to the table being measured — if calculating
   return value use the return amount column from the returns table, if calculating
   sales value use the revenue column from the sales table. Never substitute a
   column from a joined table when the primary table has its own measure column.
7. Never use surrogate key columns (_sk suffix) in SELECT or GROUP BY for 
   display purposes. Always find a human-readable alternative in the same 
   table for grouping and display — look for columns named *_name, *_desc, 
   *_id (natural keys), *_status, *_type, *_category in the blueprint.
   Example: GROUP BY i_product_name not i_item_sk,
            GROUP BY s_state not s_store_sk,
            GROUP BY cd_education_status not cd_demo_sk
8. No semicolon at end of query
9. LIMIT N for top-N queries
10. Reason carefully about whether each join should be LEFT or INNER based on what population
    the question needs (e.g. a rate/ratio needs the full population as denominator, so the table
    representing that population should drive the query with LEFT JOIN to any table that only
    has partial/optional matches).
11. For ratio/rate/percentage calculations, always cast the numerator to
    DECIMAL before dividing to avoid integer truncation:
    COALESCE(count_col, 0)::DECIMAL / NULLIF(total_col, 0)

Return JSON only: {{"generated_sql": "SELECT ..."}}"""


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
        {"role": "system", "content": _build_system_prompt(settings)},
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