"""
Phase 2.5 — Combined Context Reranker
=======================================
Scores Track A candidate schemas and Track B anchors against the
question using a cross-encoder, then filters to the most relevant.

FILTERING STRATEGY — top-K with core table protection:

  Cross-encoders trained on natural language (e.g. ms-marco-MiniLM)
  produce scores on a query-specific scale — scores can range from
  -12 to +2 or -2 to +8 depending on query phrasing and document
  structure. For structured schema metadata the scores are typically
  compressed into a narrow 1-2 point band, making ANY margin-based
  or threshold-based approach unreliable.

  Instead we use:

  1. TOP-K SELECTION — keep the N highest-scoring schemas, regardless
     of absolute score values. K is configurable; DEFAULT_SCHEMA_TOP_K=8
     gives enough tables for complex multi-join queries without flooding
     the blueprint.

  2. CORE TABLE PROTECTION — tables explicitly selected by the LLM
     navigator in Phase 1 are always kept, even if the cross-encoder
     scores them below top-K. The LLM understood the question's semantic
     intent; the cross-encoder may score schema metadata poorly for
     certain query phrasings. We trust the LLM's table selection and
     only use the reranker to prune the relationship-expanded additions.

  3. ANCHORS — filtered separately with their own top-K.

This combination is robust against:
  - Compressed score distributions (all candidates within 2 points)
  - Cross-encoder miscalibration for schema metadata
  - Navigation fallback scenarios (when LLM navigation fails and all
    domain tables are candidates, top-K still limits the output)
"""

import logging
from typing import Dict, List, Set, Tuple

logger = logging.getLogger(__name__)

# Fallback defaults, used only when no settings object is passed in.
# In normal operation these are overridden by settings.reranker_schema_top_k
# / settings.reranker_anchor_top_k, which are hot-reloadable via Azure App
# Configuration — see backend/config/app_config.py.
DEFAULT_SCHEMA_TOP_K = 5
DEFAULT_ANCHOR_TOP_K = 6


def _build_schema_context_string(table_name: str, node: Dict) -> str:
    """
    Build a rich context string for the cross-encoder from a full schema node.
    Includes: title, summary, grain, column names + descriptions, relationships.
    """
    parts = [f"[TABLE] {table_name}"]

    summary = node.get("summary", "")
    if summary:
        parts.append(f"Summary: {summary}")

    grain = node.get("grain", "")
    if grain:
        parts.append(f"Grain: {grain}")

    columns = node.get("columns", {})
    if isinstance(columns, dict):
        col_parts = []
        for col_name, col_info in list(columns.items())[:15]:
            if isinstance(col_info, dict):
                desc = col_info.get("description", "")
                key = col_info.get("key", "")
                col_parts.append(f"{col_name}[{key}]: {desc}")
            else:
                col_parts.append(col_name)
        if col_parts:
            parts.append("Columns: " + " | ".join(col_parts))

    relationships = node.get("relationships", {})
    if relationships:
        rel_parts = [f"JOIN {t}: {cond}" for t, cond in list(relationships.items())[:5]]
        parts.append("Joins: " + " | ".join(rel_parts))

    return " | ".join(parts)


async def rerank_combined_context(
    question: str,
    selected_schemas: Dict[str, Dict],
    semantic_anchors: List[Dict],
    settings=None,
    span=None
) -> Tuple[Dict, List[Dict]]:
    """
    Rerank Track A schemas and Track B anchors.

    selected_schemas may contain a special '_core_tables' entry injected
    by track_a.get_relevant_schema() — this holds the list of table titles
    the LLM navigator explicitly selected. These are always kept regardless
    of cross-encoder score.

    schema_top_k/anchor_top_k come from settings.reranker_schema_top_k /
    settings.reranker_anchor_top_k when settings is provided (hot-reloadable
    via Azure App Configuration), else fall back to the module defaults below.

    Returns: (reranked_schemas, reranked_anchors)
    """
    schema_top_k = getattr(settings, "reranker_schema_top_k", DEFAULT_SCHEMA_TOP_K)
    anchor_top_k = getattr(settings, "reranker_anchor_top_k", DEFAULT_ANCHOR_TOP_K)
    from backend.retrieval.track_b import _get_reranker

    # Extract and remove the core table tracking metadata
    core_meta = selected_schemas.pop("_core_tables", {})
    core_titles: Set[str] = set(core_meta.get("_core_titles", []))

    # Separate real schemas from the metadata sentinel
    real_schemas = {k: v for k, v in selected_schemas.items() if not k.startswith("_")}

    if not real_schemas and not semantic_anchors:
        logger.warning("No candidates for reranking")
        return real_schemas, semantic_anchors

    schema_candidates = []
    for table_name, node in real_schemas.items():
        if not isinstance(node, dict):
            continue
        schema_candidates.append({
            "key": table_name,
            "context_string": _build_schema_context_string(table_name, node),
            "original": node,
            "is_core": table_name in core_titles
        })

    anchor_candidates = []
    for anchor in semantic_anchors:
        context_string = (
            f"[ANCHOR] Table: {anchor.get('table')} | "
            f"Column: {anchor.get('column')} | "
            f"Literal value: {anchor.get('literal')} | "
            f"Business meaning: {anchor.get('meaning')}"
        )
        anchor_candidates.append({
            "key": f"{anchor.get('table')}.{anchor.get('column')}",
            "context_string": context_string,
            "original": anchor
        })

    try:
        reranker = _get_reranker()

        if schema_candidates:
            schema_docs = [c["context_string"] for c in schema_candidates]
            schema_scores = list(reranker.rerank(question, schema_docs))
            for idx, score in enumerate(schema_scores):
                schema_candidates[idx]["rerank_score"] = float(score)
            schema_candidates.sort(key=lambda x: x["rerank_score"], reverse=True)

        if anchor_candidates:
            anchor_docs = [c["context_string"] for c in anchor_candidates]
            anchor_scores = list(reranker.rerank(question, anchor_docs))
            for idx, score in enumerate(anchor_scores):
                anchor_candidates[idx]["rerank_score"] = float(score)
            anchor_candidates.sort(key=lambda x: x["rerank_score"], reverse=True)

        top3 = [(c["key"], round(c["rerank_score"], 2)) for c in schema_candidates[:3]]
        logger.info(f"Reranker top-3 schemas: {top3}")

    except Exception as e:
        logger.error(f"Reranking failed: {e} — returning originals unchanged")
        return real_schemas, semantic_anchors

    # ── Top-K selection with core table protection ────────────
    # Core tables (LLM-selected) always survive.
    # Non-core tables are ranked by score; top-K of them survive.
    core_schemas = {c["key"]: c["original"] for c in schema_candidates if c["is_core"]}
    non_core_sorted = [c for c in schema_candidates if not c["is_core"]]

    # How many non-core slots remain after protecting core tables
    remaining_slots = max(0, schema_top_k - len(core_schemas))
    top_non_core = non_core_sorted[:remaining_slots]

    reranked_schemas = {**core_schemas, **{c["key"]: c["original"] for c in top_non_core}}
    reranked_anchors = [c["original"] for c in anchor_candidates[:anchor_top_k]]

    logger.info(
        f"Reranking: {len(real_schemas)} → {len(reranked_schemas)} tables "
        f"({len(core_schemas)} core protected + {len(top_non_core)} top non-core), "
        f"{len(semantic_anchors)} → {len(reranked_anchors)} anchors"
    )

    if span:
        span.add_event("rerank_result", {
            "schemas_before": len(real_schemas),
            "schemas_after": len(reranked_schemas),
            "core_protected": list(core_titles),
            "anchors_before": len(semantic_anchors),
            "anchors_after": len(reranked_anchors),
            "top_scores": [(c["key"], round(c.get("rerank_score", 0), 2))
                           for c in schema_candidates[:5]]
        })

    return reranked_schemas, reranked_anchors
