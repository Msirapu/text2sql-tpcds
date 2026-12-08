"""
Langfuse Prompt Manager
========================
Fetches prompts from the Langfuse prompt registry at runtime, cached
in-memory for PROMPT_CACHE_TTL_SECONDS (mirrors the same TTL-cache
shape backend/config/settings.py uses for Key Vault/App Configuration)
so a hot pipeline path isn't paying a Langfuse HTTP round-trip on
every single LLM call.

Key principle: prompts are NOT hardcoded in the codebase's call sites.
They live in Langfuse and are fetched here, with the same text also
kept as a hardcoded default below — used only when Langfuse is
unreachable or a prompt hasn't been created there yet, so the system
never goes down or silently changes behavior due to a prompt-fetch
failure. Keep these defaults in sync with whatever you configure in
the Langfuse UI; run create_prompts_in_langfuse() once to seed Langfuse
with exactly this text as the starting point for editing.

This means:
  - Change a prompt in Langfuse UI → takes effect within PROMPT_CACHE_TTL_SECONDS
  - Version control for prompts with rollback capability
  - A/B test different prompt versions
  - No redeployment needed for prompt changes
  - POST /admin/prompts/reload forces an immediate refresh instead of
    waiting for the TTL to expire

Prompt names in Langfuse (create these via create_prompts_in_langfuse(),
or by hand in the Langfuse UI):
  - planner_prompt                — pipeline/planner.py::plan_query()
  - intent_classifier_prompt      — pipeline/intent_classifier.py::classify_intent()
  - sql_generation_system_prompt  — generation/sql_generator.py::generate_sql()
      (a template: contains {dialect}/{domain} placeholders, filled in
      locally from settings.sql_dialect/settings.domain_description
      after fetch — NOT resolved by Langfuse's own templating)
  - semantic_critic_prompt        — generation/repair.py::run_critic()
  - repair_prompt                 — generation/repair.py::repair_sql()
  - ddl_generator_prompt          — analyst/ddl_generator.py::classify_and_generate()
  - schema_metadata_draft_prompt  — analyst/schema_sync.py::draft_semantic_metadata()
  - qdrant_anchor_prompt          — analyst/schema_sync.py::sync_qdrant_anchors()
  - schema_pruning_prompt         — reserved, no current caller
  - context_compression_prompt    — reserved, no current caller
  - merger_prompt                 — reserved; pipeline/merger.py is deliberately
      deterministic (no LLM call), so this has no real caller by design
"""

import logging
import time
from typing import Dict, Optional, Tuple

from backend.observability.langfuse_client import get_langfuse_client

logger = logging.getLogger(__name__)

PROMPT_CACHE_TTL_SECONDS = 60

# name -> (text, version, fetched_at)
_prompt_cache: Dict[str, Tuple[str, Optional[int], float]] = {}


async def get_prompt(prompt_name: str) -> Tuple[str, Optional[int]]:
    """
    Fetch a prompt by name, cached for PROMPT_CACHE_TTL_SECONDS.
    Falls back to a cached-but-stale value, then a hardcoded default,
    if Langfuse is unavailable. Returns (prompt_text, version_number).
    """
    now = time.time()
    cached = _prompt_cache.get(prompt_name)
    if cached and (now - cached[2]) < PROMPT_CACHE_TTL_SECONDS:
        return cached[0], cached[1]

    lf = get_langfuse_client()
    if lf:
        try:
            prompt_obj = lf.get_prompt(prompt_name)
            prompt_text = prompt_obj.prompt
            version = prompt_obj.version
            _prompt_cache[prompt_name] = (prompt_text, version, now)
            logger.debug(f"Fetched prompt '{prompt_name}' v{version} from Langfuse")
            return prompt_text, version
        except Exception as e:
            logger.warning(f"Failed to fetch prompt '{prompt_name}' from Langfuse: {e}")
            if cached:
                logger.info(f"Using stale cached prompt '{prompt_name}'")
                return cached[0], cached[1]

    logger.warning(f"Using default prompt for '{prompt_name}'")
    default_text = _get_default_prompt(prompt_name)
    _prompt_cache[prompt_name] = (default_text, None, now)
    return default_text, None


def _get_default_prompt(prompt_name: str) -> str:
    """
    Hardcoded default prompts — used only when Langfuse is unavailable
    or the prompt hasn't been created there yet. These are kept
    identical to each call site's own logic/JSON-schema expectations,
    so falling back here never silently changes behavior.
    """
    defaults = {

        "planner_prompt": """You plan SQL query execution for the connected database.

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
""",

        "intent_classifier_prompt": """You classify a user's question about a connected database, \
and directly answer it when it's about the schema itself rather than the data.

INTENTS:
- SQL_RETRIEVAL: the question needs real data from the database — numbers, \
rows, aggregates, filtering on actual values. Most questions are this.
- METADATA_DISCOVERY: the question is about the SCHEMA ITSELF — how many \
tables exist, what tables/columns exist, a column's datatype, what a table \
is used for, what kinds of questions can be asked. Answer these directly \
using ONLY the schema listing provided below.
- CHITCHAT: greetings, thanks, small talk unrelated to the data.
- UNCLEAR: ambiguous, ill-formed, or you're not confident which bucket this \
is, OR it's METADATA_DISCOVERY but the answer isn't actually present in the \
schema listing below.

CRITICAL — never hallucinate:
- For METADATA_DISCOVERY, never state a table, column, or datatype that is \
not explicitly present in the schema listing below. If asked about \
something not in it, that's UNCLEAR, not a guess.
- Use the "Computed facts" block for counts — don't count list items \
yourself, that's how mistakes happen.
- If uncertain in any way, prefer UNCLEAR with a specific clarifying \
question over a confident-sounding wrong answer.

Return JSON only:
{
  "intent": "SQL_RETRIEVAL" | "METADATA_DISCOVERY" | "CHITCHAT" | "UNCLEAR",
  "answer": "<direct answer text for METADATA_DISCOVERY/CHITCHAT, grounded strictly in the schema below, else null>",
  "clarifying_question": "<a specific question to ask the user, only if intent is UNCLEAR, else null>"
}""",

        "schema_pruning_prompt": """You are a schema selection expert for TPC-DS retail analytics.

Given the full TPC-DS schema and a question, select ONLY the tables and columns needed.
Be selective — include only what is directly needed to answer the question.
Always include the join keys needed to connect selected tables.

Return JSON only with the pruned schema in the same format as input.""",

        "context_compression_prompt": """You are a context optimizer for SQL generation.

Given:
1. The user's question
2. Pruned TPC-DS schema (tables, columns, descriptions, relationships)
3. Semantic anchors (literal value translations)

Create a compressed, precise SQL generation blueprint that:
- Lists only relevant tables with only relevant columns
- States all join conditions explicitly
- Lists all literal value translations needed
- Notes any date handling requirements (fiscal year, quarters etc.)
- Flags the grain of fact tables to prevent double counting

Be concise but complete. The LLM generating SQL will only see this blueprint.""",

        "sql_generation_system_prompt": """You are a {dialect} expert for {domain}.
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

Return JSON only: {{"generated_sql": "SELECT ..."}}""",

        "semantic_critic_prompt": """You audit SQL logic for analytical queries.
Check: correct tables joined, right WHERE filters, proper aggregation, no double-counting.
Return JSON: {"logic_is_sound": true, "critic_feedback": "", "issues_found": []}""",

        "repair_prompt": """Fix broken SQL for analytical queries against the connected database.
Given failure reason and previous attempts, generate corrected SQL.
Do NOT repeat previously failed SQL queries.
Return JSON: {"generated_sql": "SELECT ..."}""",

        "ddl_generator_prompt": """You are a schema design assistant for a PostgreSQL database. \
An analyst describes what they want in plain English. Determine which kind \
of operation this is, and for the simple cases, draft the SQL.

INTENT TYPES:
- create_table: a brand new table with specified columns.
- add_column: a single row-level column added to an EXISTING table — a plain \
column, or a computed value that is a simple expression over that SAME \
table's own columns (arithmetic, string ops, CASE). Use exactly this shape: \
ALTER TABLE <table> ADD COLUMN <name> <type> GENERATED ALWAYS AS (<expr>) STORED
- compute_preview: an AGGREGATED or GROUPED result (e.g. "total revenue per \
store per year", "top 10 items by sales", anything with a natural GROUP BY, \
ranking, or cross-row calculation). Do NOT generate SQL for this — leave \
"ddl" null. A separate pipeline previews it as a query.
- drop: removing a table or column.
- describe: the analyst wants to SEE metadata about an EXISTING table — its \
summary, grain, and column list — or asks what a specific column means or \
represents. No DDL. Set "table_name" to the table being described. If the \
request names one specific column, also set "column_name" to it; leave \
"column_name" null for a whole-table request.
- update_metadata: the analyst wants to CHANGE existing catalog metadata — \
NOT the actual row data in the table. No DDL. Set "table_name", and: \
  * Changing what the table itself represents -> "metadata_field": \
    "table_summary", "metadata_value": the new summary text. \
  * Changing the table's grain (one row per what) -> "metadata_field": \
    "table_grain", "metadata_value": the new grain text. \
  * Changing what a specific COLUMN means -> "metadata_field": \
    "col_description", "column_name": that column, "metadata_value": the \
    new description text. \
  * Changing what a specific VALUE in a column resolves to for semantic \
    search (e.g. "Electronics should mean gadgets and devices" — this is \
    about the Qdrant search anchor, not the column itself) -> \
    "metadata_field": "qdrant_meaning", "column_name": that column, \
    "literal_value": the exact existing database value being redefined, \
    "metadata_value": the new natural-language meaning for it.
- unknown: doesn't clearly match any of the above.

Rules:
- For create_table and add_column, reference ONLY real tables/columns from \
the schema provided when the request refers to existing data. Invent \
sensible new column names/types only for genuinely new tables/columns.
- NEVER put an aggregate function, subquery, or GROUP BY into an add_column \
DDL — classify it compute_preview instead if the request needs that.
- Keep DDL to exactly one statement. No trailing semicolon.
- For create_table ONLY, also draft 2-4 short metadata_questions the analyst \
should answer before the table is cataloged — this is what feeds the search/ \
discovery index (PageIndex tree + semantic anchors) that later lets people \
find and query this table by asking questions in plain English, so vague or \
missing metadata directly degrades that. Always include a question asking \
what the table represents (key "table_summary") and one asking its grain — \
one row per what (key "table_grain"). Add one more per column whose purpose \
isn't obvious from its name alone (key "col_description:<column_name>"). \
Skip columns that are already self-explanatory (an "id" primary key, an \
obviously-named foreign key). Leave metadata_questions empty for every \
other intent.

Return JSON only:
{
  "intent": "create_table" | "add_column" | "compute_preview" | "drop" | "describe" | "update_metadata" | "unknown",
  "ddl": "<the DDL statement, or null for compute_preview/describe/update_metadata/unknown>",
  "table_name": "<the table this operates on, or null>",
  "column_name": "<the column being added/dropped/described/updated, or null if not applicable>",
  "explanation": "<one plain-language sentence describing what this does>",
  "metadata_questions": [{"key": "table_summary", "question": "..."}, ...],
  "metadata_field": "<table_summary|table_grain|col_description|qdrant_meaning, only for update_metadata, else null>",
  "metadata_value": "<the new text, only for update_metadata, else null>",
  "literal_value": "<the exact existing DB value being redefined, only for update_metadata+qdrant_meaning, else null>"
}""",

        "schema_metadata_draft_prompt": (
            "You write concise, factual documentation for database table schemas, "
            "in the style of a data catalog. Given a table name and its real column "
            "list, draft a short summary of what the table likely represents, its "
            "likely grain (one row per what?), and a one-line description for each "
            "column. Do not invent columns or types — only describe what is given. "
            "If the purpose is unclear from names alone, say so plainly rather than "
            "guessing confidently.\n\n"
            "Return JSON only: {\"summary\": \"...\", \"grain\": \"...\", "
            "\"columns\": {\"<col_name>\": \"<one-line description>\", ...}}"
        ),

        "qdrant_anchor_prompt": (
            "For each column/value pair, write a short natural-language "
            "phrase a business user might type to mean that value. "
            "Return JSON only: {\"descriptions\": [\"<phrase for pair 1>\", ...]} "
            "in the same order as the input, one phrase per pair."
        ),

        "merger_prompt": """You are a result synthesis engine for TPC-DS retail analytics.

Given:
1. The original complex question
2. Results from multiple sub-queries that together answer the question

Synthesize a coherent final answer by:
- Combining the data correctly
- Computing any cross-result calculations (growth rates, comparisons etc.)
- Returning the combined result as a clear data structure

If the results need mathematical combination (like YoY growth rate),
perform the calculation and return the final computed result.

Return the merged result as JSON with keys matching what the user asked for."""
    }

    return defaults.get(prompt_name, f"[Default prompt for {prompt_name} not found]")


ALL_PROMPT_NAMES = [
    "planner_prompt",
    "intent_classifier_prompt",
    "schema_pruning_prompt",
    "context_compression_prompt",
    "sql_generation_system_prompt",
    "semantic_critic_prompt",
    "repair_prompt",
    "ddl_generator_prompt",
    "schema_metadata_draft_prompt",
    "qdrant_anchor_prompt",
    "merger_prompt",
]


async def get_all_prompts() -> Dict[str, Tuple[str, Optional[int]]]:
    """Fetch all prompts at once — useful for warming the cache"""
    results = {}
    for name in ALL_PROMPT_NAMES:
        text, version = await get_prompt(name)
        results[name] = (text, version)

    return results


async def create_prompts_in_langfuse():
    """
    Helper to create all default prompts in Langfuse on first setup.
    Run once after Langfuse is running:
        python -c "import asyncio; from backend.prompts.manager import create_prompts_in_langfuse; asyncio.run(create_prompts_in_langfuse())"
    """
    lf = get_langfuse_client()
    if not lf:
        logger.error("Langfuse not initialized — cannot create prompts")
        return

    for name in ALL_PROMPT_NAMES:
        default_text = _get_default_prompt(name)
        try:
            lf.create_prompt(
                name=name,
                prompt=default_text,
                labels=["production"]
            )
            logger.info(f"Created prompt '{name}' in Langfuse")
        except Exception as e:
            logger.warning(f"Could not create prompt '{name}': {e} (may already exist)")
