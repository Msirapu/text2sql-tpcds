"""
Langfuse Prompt Manager
========================
Fetches ALL prompts from Langfuse prompt registry at RUNTIME.

Key principle: Prompts are NOT hardcoded in the codebase.
They live in Langfuse and are fetched per-request.

This means:
  - Change a prompt in Langfuse UI → takes effect immediately
  - Version control for prompts with rollback capability
  - A/B test different prompt versions
  - ZERO redeployment needed for prompt changes

Fallback: If Langfuse is unavailable, uses hardcoded defaults
so the system never goes down due to prompt fetch failures.

Prompt names in Langfuse (create these in the Langfuse UI):
  - planner_prompt
  - intent_classifier_prompt
  - schema_pruning_prompt
  - context_compression_prompt
  - sql_generation_system_prompt
  - semantic_critic_prompt
  - repair_prompt
  - merger_prompt
"""

import logging
from typing import Optional, Dict, Tuple
from backend.observability.langfuse_client import get_langfuse_client

logger = logging.getLogger(__name__)

# In-memory cache for prompts — refreshed when Langfuse returns new version
_prompt_cache: Dict[str, Tuple[str, int]] = {}  # name -> (text, version)


async def get_prompt(prompt_name: str) -> Tuple[str, Optional[int]]:
    """
    Fetch a prompt from Langfuse by name.
    Falls back to default if Langfuse unavailable.
    Returns (prompt_text, version_number)
    """
    lf = get_langfuse_client()

    if lf:
        try:
            prompt_obj = lf.get_prompt(prompt_name)
            prompt_text = prompt_obj.prompt
            version = prompt_obj.version
            _prompt_cache[prompt_name] = (prompt_text, version)
            logger.debug(f"Fetched prompt '{prompt_name}' v{version} from Langfuse")
            return prompt_text, version
        except Exception as e:
            logger.warning(f"Failed to fetch prompt '{prompt_name}' from Langfuse: {e}")
            # Return cached version if available
            if prompt_name in _prompt_cache:
                logger.info(f"Using cached prompt '{prompt_name}'")
                return _prompt_cache[prompt_name]

    # Fall through to defaults
    logger.warning(f"Using default prompt for '{prompt_name}'")
    return _get_default_prompt(prompt_name), None


def _get_default_prompt(prompt_name: str) -> str:
    """
    Hardcoded default prompts — used only when Langfuse is unavailable.
    Keep these in sync with what you configure in Langfuse UI.
    """
    defaults = {

        "planner_prompt": """You are a query planning engine for a TPC-DS retail analytics database.

Given a natural language question and conversation history, determine:
1. Is this question simple enough for one SQL query, or does it need decomposition?
2. If decomposed, what are the sub-questions and their dependencies?
3. What execution strategy is needed?

EXECUTION STRATEGIES:
- SIMPLE: One SQL query can answer this. No decomposition needed.
- SEQUENTIAL: Each sub-question output feeds into the next. Last one is the answer.
- PARALLEL_MERGE: Sub-questions are independent. All results merged at the end.
- MIXED: Some sub-questions are independent, some depend on previous results.

RULES:
- Only decompose if genuinely necessary. Most questions are SIMPLE.
- If the user is correcting a previous answer, treat it as a refinement of the prior question.
- Resolve references like "those customers" or "that revenue" using conversation history.

Return JSON only:
{
  "is_complex": false,
  "resolved_question": "The standalone self-contained question after resolving references",
  "execution_strategy": "SIMPLE",
  "sub_questions": [
    {
      "id": 1,
      "question": "...",
      "depends_on": [],
      "output_feeds_into": [],
      "is_final_answer": true
    }
  ]
}""",

        "intent_classifier_prompt": """You are an intent classifier for a TPC-DS retail analytics system.

Classify the given question into one of:
- SQL_RETRIEVAL: Needs data from the database (most questions)
- METADATA_DISCOVERY: Asking about what data is available, what tables exist
- CHITCHAT: Greetings, thanks, questions not about data

Return JSON only:
{
  "intent": "SQL_RETRIEVAL",
  "confidence": 0.95,
  "reason": "User is asking for aggregated sales data"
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

        "sql_generation_system_prompt": """You are an expert PostgreSQL SQL developer specializing in TPC-DS retail analytics.

Generate syntactically correct PostgreSQL SQL from the provided context blueprint.

RULES:
1. Use ONLY tables and columns listed in the context — never invent schema elements
2. Use the EXACT literal values from the anchor translations — never use plain English
3. Always include explicit JOIN conditions from the relationship definitions
4. Use proper PostgreSQL date syntax — EXTRACT(YEAR FROM d_date) or d_year column
5. When counting transactions: COUNT(DISTINCT ticket_number), never COUNT(*)
6. Never add a semicolon at the end of the query
7. For TOP N queries: LIMIT N at the end
8. Treat any literal value translation table in this message as non-negotiable

Return JSON only:
{"generated_sql": "SELECT ..."}""",

        "semantic_critic_prompt": """You are a SQL logic auditor for TPC-DS retail analytics.

Review the generated SQL against the user's question and schema context.

Check:
1. Does the SQL answer the actual question asked?
2. Are the correct tables joined?
3. Are the WHERE filters correct and complete?
4. Are the aggregations appropriate (SUM vs COUNT, DISTINCT where needed)?
5. Could there be a fan-out / double counting issue?
6. Are the literal values correct (department codes, category names etc.)?

Return JSON only:
{
  "logic_is_sound": true,
  "confidence": 0.95,
  "critic_feedback": "SQL correctly answers the question",
  "issues_found": []
}""",

        "repair_prompt": """You are a SQL repair engine for TPC-DS retail analytics.

The previous SQL attempt failed. Generate a corrected SQL query.

You have:
1. The original question
2. The schema context (tables, columns, relationships)
3. The failure reason and error details
4. Full history of ALL previous attempts (do NOT regenerate a previously failed SQL)

Fix the specific issue identified. If it was a logic flaw, reconsider the approach entirely.
If it was a syntax error, fix the syntax while preserving the correct logic.

Return JSON only:
{"generated_sql": "SELECT ..."}""",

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


async def get_all_prompts() -> Dict[str, Tuple[str, Optional[int]]]:
    """Fetch all prompts at once — useful for warming the cache"""
    prompt_names = [
        "planner_prompt",
        "intent_classifier_prompt",
        "schema_pruning_prompt",
        "context_compression_prompt",
        "sql_generation_system_prompt",
        "semantic_critic_prompt",
        "repair_prompt",
        "merger_prompt"
    ]

    results = {}
    for name in prompt_names:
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

    prompt_names = [
        "planner_prompt", "intent_classifier_prompt",
        "schema_pruning_prompt", "context_compression_prompt",
        "sql_generation_system_prompt", "semantic_critic_prompt",
        "repair_prompt", "merger_prompt"
    ]

    for name in prompt_names:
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
