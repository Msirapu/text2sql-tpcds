"""
Sub-Question Executor
=====================
Executes the full PageIndex pipeline for one sub-question.

Pipeline (in exact order):

  PHASE 1 — Track A: LLM Tree Navigation (~1,150 tokens)
    LLM sees ONLY the compact navigation summary (titles + summaries)
    Returns node_ids of core tables it believes are needed.

  PHASE 2 — Track A: Full Schema Fetch + Relationship Expansion (0 tokens)
    Pull complete column definitions for selected nodes, then
    automatically add every table directly related to them via
    declared FK relationships in the schema (see track_a.py
    expand_by_relationships()). This is schema-structure-driven,
    not keyword/table-name driven — it works for any schema size
    because it just follows relationships already declared in the
    page index, whatever they are.

  PHASE 3 — Track B: Qdrant Hybrid Search
    BM25 + dense vector search for semantic anchors
    (literal value translations, e.g. "Electronics" → i_category = 'Electronics')
    Filtered to the tables selected in Phase 2 to reduce noise.

  PHASE 4 — Combined Reranker (cross-encoder, relative-margin filtering)
    Scores Track A's expanded candidate schemas + Track B anchors
    together against the question. Only candidates within a margin
    of the top score for that query survive — see reranker.py for
    why a fixed absolute threshold does not work for cross-encoders.
    This is the step that prunes the expanded candidate set down to
    what is actually relevant to THIS question.

  PHASE 5 — Context Compression
    Build a focused SQL blueprint from reranked schemas + anchors:
    tables, key columns, join conditions, literal translations.
    No SQL patterns or join-type prescriptions are injected here —
    that reasoning is left to the SQL generation model itself.

  PHASE 6 — SQL Generation
    LLM sees the focused blueprint and produces PostgreSQL SQL.

  PHASE 7 — Self-Healing Execution
    AST security check → execute → semantic critic → repair if needed
    (max N attempts, full SQL history passed to each repair call).
"""

import json
import logging
from typing import Dict, List

logger = logging.getLogger(__name__)


async def execute_sub_question(
    question: str,
    prior_results: Dict[int, Dict],
    settings,
    span=None,
    max_results: int = 200
) -> Dict:
    """
    Full pipeline for one sub-question.
    Returns: {sql, rows, row_count, repair_attempts, error, selected_tables, anchor_count}
    """
    from backend.generation.repair import execute_with_healing
    from backend.generation.sql_generator import generate_sql
    from backend.retrieval.reranker import rerank_combined_context
    from backend.retrieval.track_a import get_relevant_schema
    from backend.retrieval.track_b import resolve_semantic_anchors

    # ── Enrich question with prior results (sequential strategy) ──
    enriched_question = question
    if prior_results:
        snippets = []
        for sq_id, prior in prior_results.items():
            rows = prior.get("rows", [])
            if rows:
                preview = json.dumps(rows[:3], default=str)
                snippets.append(f"Prior result (sub-question {sq_id}): {preview}")
        if snippets:
            enriched_question = (
                f"{question}\n\n"
                f"Context from prior steps:\n" + "\n".join(snippets)
            )

    # ═══════════════════════════════════════════════════════════
    # PHASE 1 + 2 — Track A: navigate tree, fetch schemas, expand
    # by relationships. See track_a.get_relevant_schema() for the
    # full three-step implementation.
    # ═══════════════════════════════════════════════════════════
    if span:
        span.add_event("track_a_start", {
            "question": enriched_question[:200],
            "approach": "pageindex_navigation_plus_relationship_expansion"
        })

    try:
        selected_schemas, table_names = await get_relevant_schema(
            enriched_question, settings, span
        )
    except Exception as e:
        logger.error(f"Schema retrieval failed: {e}")
        return {
            "sql": None,
            "rows": [],
            "row_count": 0,
            "repair_attempts": 0,
            "error": f"Schema retrieval failed — please try again: {str(e)[:100]}",
            "selected_tables": [],
            "anchor_count": 0
        }

    if span:
        span.add_event("track_a_complete", {
            "tables_selected": table_names,
            "schema_count": len(selected_schemas),
            "note": "Full schemas fetched + relationship-expanded — ready for reranker"
        })

    # ═══════════════════════════════════════════════════════════
    # PHASE 3 — Track B: Qdrant hybrid search for semantic anchors
    # ═══════════════════════════════════════════════════════════
    if span:
        span.add_event("track_b_start", {"filter_tables": table_names})

    semantic_anchors = await resolve_semantic_anchors(
        enriched_question,
        settings,
        relevant_tables=table_names,
        span=span
    )

    if span:
        span.add_event("track_b_complete", {
            "anchor_count": len(semantic_anchors),
            "anchors": semantic_anchors
        })

    # ═══════════════════════════════════════════════════════════
    # PHASE 4 — Combined reranker: relative-margin filtering of
    # the expanded candidate set down to what's actually relevant
    # to this specific question. See reranker.py docstring for why
    # margin-based filtering replaces a fixed absolute threshold.
    # ═══════════════════════════════════════════════════════════
    reranked_schemas, reranked_anchors = await rerank_combined_context(
        enriched_question,
        selected_schemas,
        semantic_anchors,
        settings=settings,
        span=span
    )

    # ═══════════════════════════════════════════════════════════
    # PHASE 5 — Context compression into a focused SQL blueprint
    # ═══════════════════════════════════════════════════════════
    compressed_context = _build_sql_blueprint(
        enriched_question, reranked_schemas, reranked_anchors
    )

    if span:
        span.add_event("blueprint_ready", {
            "tables_in_blueprint": list(reranked_schemas.keys()),
            "anchors_in_blueprint": len(reranked_anchors),
            "blueprint_length": len(compressed_context)
        })

    # ═══════════════════════════════════════════════════════════
    # PHASE 6 — SQL generation from the blueprint
    # ═══════════════════════════════════════════════════════════
    initial_sql, raw_response = await generate_sql(
        enriched_question,
        reranked_schemas,
        reranked_anchors,
        compressed_context,
        settings,
        span=span
    )

    if not initial_sql:
        return {
            "sql": None,
            "rows": [],
            "row_count": 0,
            "repair_attempts": 0,
            "error": "SQL generation returned empty result",
            "selected_tables": table_names,
            "anchor_count": len(reranked_anchors)
        }

    # ── Memory-leak check: does the SQL reference tables outside ──
    # ── the blueprint? If so, the model likely answered from its ──
    # ── own training-data knowledge rather than our retrieved     ──
    # ── context. This does not block execution (the SQL might     ──
    # ── still be correct) but is flagged loudly for review, since ──
    # ── it means our retrieval pipeline was not actually load-    ──
    # ── bearing for this query.                                   ──
    leaked_tables = _detect_blueprint_leak(initial_sql, reranked_schemas)
    if leaked_tables:
        logger.warning(
            f"BLUEPRINT LEAK: SQL references tables not in blueprint: "
            f"{leaked_tables}. Model may have answered from memorized "
            f"schema knowledge rather than retrieved context."
        )
        if span:
            span.add_event("blueprint_leak_detected", {
                "leaked_tables": leaked_tables,
                "blueprint_tables": list(reranked_schemas.keys())
            })

    # ═══════════════════════════════════════════════════════════
    # PHASE 7 — Self-healing execution loop
    # ═══════════════════════════════════════════════════════════
    final_sql, rows, error, row_count, repair_attempts, truncated = await execute_with_healing(
        initial_sql=initial_sql,
        question=enriched_question,
        reranked_schema=reranked_schemas,
        semantic_anchors=reranked_anchors,
        allowed_tables=table_names,
        max_rows=max_results,
        settings=settings,
        span=span
    )

    result = {
        "sql": final_sql,
        "rows": rows,
        "row_count": row_count,
        "repair_attempts": repair_attempts,
        "error": error,
        "selected_tables": table_names,
        "anchor_count": len(reranked_anchors),
        "blueprint_leak": leaked_tables if leaked_tables else None,
        "truncated": truncated
    }

    logger.info(
        f"Sub-question complete: "
        f"rows={row_count} repairs={repair_attempts} "
        f"tables={table_names} leak={bool(leaked_tables)}"
    )

    return result


def _detect_blueprint_leak(sql: str, schemas: Dict[str, Dict]) -> List[str]:
    """
    Check whether the generated SQL references any table name that is
    NOT present in the blueprint it was given. A non-empty result means
    the model likely pulled table/column knowledge from its own training
    data instead of the retrieved context — a serious signal on any
    schema the model hasn't memorized, and worth flagging even on
    well-known public schemas since it means the pipeline itself failed
    even though the output may look correct.

    This is intentionally generic: it just extracts lowercase table-like
    tokens from the SQL FROM/JOIN clauses and compares against the
    blueprint's table names. No schema-specific knowledge is used.
    """
    import re

    blueprint_tables = {t.lower() for t in schemas.keys()}
    if not blueprint_tables:
        return []

    # Extract table names following FROM or JOIN keywords
    pattern = re.compile(r'\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)', re.IGNORECASE)
    referenced = {m.group(1).lower() for m in pattern.finditer(sql)}

    leaked = sorted(referenced - blueprint_tables)
    return leaked


def _build_sql_blueprint(
    question: str,
    schemas: Dict[str, Dict],
    anchors: List[Dict]
) -> str:
    """
    Build a concise SQL generation blueprint from reranked schemas and anchors.

    This is NOT sent through an LLM — it is structured context assembled
    directly from schema data and passed to the SQL generator. It contains
    only facts already present in the page index (summaries, grain, columns,
    relationships) and Track B anchors. No SQL patterns, join-type rules,
    or table-specific instructions are synthesized here.
    """
    lines = [f"Query goal: {question}\n"]

    # ── Tables with grain info ─────────────────────────────────
    lines.append("APPROVED TABLES:")
    for table_name, node in schemas.items():
        if not isinstance(node, dict):
            continue
        summary = node.get("summary", "")
        grain = node.get("grain", "")
        grain_warning = node.get("grain_warning", "")

        line = f"  {table_name}"
        if summary:
            line += f" — {summary[:100]}"
        lines.append(line)
        if grain:
            lines.append(f"    Grain: {grain}")
        if grain_warning:
            lines.append(f"    ⚠️  {grain_warning}")

    # ── Key columns (revenue metrics + filters + keys) ──
    # NATURAL_KEY is included so sql_generator.py's "use a natural-key
    # display column instead of the surrogate key" rule has one to point at.
    lines.append("\nKEY COLUMNS:")
    for table_name, node in schemas.items():
        if not isinstance(node, dict):
            continue
        columns = node.get("columns", {})
        if not isinstance(columns, dict):
            continue
        important_cols = []
        for col_name, col_info in columns.items():
            if isinstance(col_info, dict):
                key = col_info.get("key", "")
                desc = col_info.get("description", "")
                if any(k in key for k in ["REVENUE_MEASURE", "PK", "FILTER", "NATURAL_KEY"]):
                    important_cols.append(f"    {col_name} [{key}]: {desc}")
        if important_cols:
            lines.append(f"  {table_name}:")
            lines.extend(important_cols[:8])

    # ── Join conditions (factual, direction-neutral) ───────────
    join_lines = []
    seen_joins = set()
    for table_name, node in schemas.items():
        if not isinstance(node, dict):
            continue
        relationships = node.get("relationships", {})
        if not isinstance(relationships, dict):
            continue
        for related_table, condition in relationships.items():
            related_in_schema = any(
                related_table.lower() in t.lower()
                for t in schemas.keys()
            )
            join_key = tuple(sorted([table_name, related_table]))
            if related_in_schema and join_key not in seen_joins:
                seen_joins.add(join_key)
                join_lines.append(f"  {table_name} → {related_table}: {condition}")

    if join_lines:
        lines.append("\nJOIN CONDITIONS:")
        lines.extend(join_lines[:10])

    # ── Literal value translations from Track B ─────────────────
    if anchors:
        lines.append("\nLITERAL VALUE TRANSLATIONS (use EXACTLY these in WHERE clauses):")
        for anchor in anchors:
            lines.append(
                f"  '{anchor.get('meaning')}' → "
                f"{anchor.get('table')}.{anchor.get('column')} = '{anchor.get('literal')}'"
            )

    return "\n".join(lines)
