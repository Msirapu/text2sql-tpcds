"""
Track B — Hybrid Semantic Search (Qdrant)
==========================================
Resolves natural language terms to database literal values.

Example: "Paint Shop" → DEPT_CODE = '1111'
Example: "electronics category" → i_category = 'Electronics'
Example: "store revenue" → ss_net_paid column in store_sales

Search pipeline:
  1. Dense vector (FastEmbed local — BAAI/bge-small-en-v1.5)
  2. BM25 sparse vector (FastEmbed local)
  3. Both run against Qdrant simultaneously
  4. RRF fusion merges the two ranked lists
  5. Cross-encoder reranker re-scores top 12 candidates
  6. Top match_limit anchors returned

Optional metadata filtering:
  If Track A already selected tables, restrict Track B search
  to only anchors from those tables — reduces noise.
"""

import logging
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

# Module-level model instances — loaded once at startup
_dense_model = None
_sparse_model = None
_reranker_model = None


def _get_dense_model():
    """Lazy-load FastEmbed dense embedding model"""
    global _dense_model
    if _dense_model is None:
        from fastembed import TextEmbedding
        _dense_model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
        logger.info("Dense embedding model loaded: BAAI/bge-small-en-v1.5")
    return _dense_model


def _get_sparse_model():
    """Lazy-load FastEmbed BM25 sparse model"""
    global _sparse_model
    if _sparse_model is None:
        from fastembed import SparseTextEmbedding
        _sparse_model = SparseTextEmbedding(model_name="Qdrant/bm25")
        logger.info("BM25 sparse model loaded")
    return _sparse_model


def _get_reranker():
    """Lazy-load cross-encoder reranker"""
    global _reranker_model
    if _reranker_model is None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        _reranker_model = TextCrossEncoder(model_name="Xenova/ms-marco-MiniLM-L-6-v2")
        logger.info("Cross-encoder reranker loaded")
    return _reranker_model


async def resolve_semantic_anchors(
    question: str,
    settings,
    relevant_tables: Optional[List[str]] = None,
    span=None
) -> List[Dict]:
    """
    Run hybrid search to find semantic anchors for the question.
    Returns list of {table, column, literal, meaning, confidence} dicts.

    relevant_tables: If provided, filters Qdrant to only these tables.
    This uses Track A's output to narrow Track B's search scope.
    """
    try:
        from qdrant_client import QdrantClient
        from qdrant_client import models

        client = QdrantClient(
            host=settings.qdrant_host,
            port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None
        )

        # ── 1. Generate vectors ───────────────────────────────
        dense_model = _get_dense_model()
        sparse_model = _get_sparse_model()

        dense_vector = list(dense_model.embed([question]))[0].tolist()
        sparse_raw = list(sparse_model.embed([question]))[0]
        sparse_vector = models.SparseVector(
            indices=sparse_raw.indices.tolist(),
            values=sparse_raw.values.tolist()
        )

        # ── 2. Build metadata filter (optional) ──────────────
        search_filter = None
        if relevant_tables and len(relevant_tables) > 0:
            search_filter = models.Filter(
                should=[
                    models.FieldCondition(
                        key="target_table",
                        match=models.MatchValue(value=table)
                    )
                    for table in relevant_tables
                ]
            )
            logger.debug(f"Track B filtering to tables: {relevant_tables}")

        # ── 3. Hybrid search via Qdrant prefetch + RRF ────────
        pool_size = 12

        # Try filtered search first
        hybrid_pool = client.query_points(
            collection_name=settings.qdrant_collection,
            prefetch=[
                models.Prefetch(
                    query=dense_vector,
                    using="",
                    limit=pool_size,
                    filter=search_filter
                ),
                models.Prefetch(
                    query=sparse_vector,
                    using="text-sparse",
                    limit=pool_size,
                    filter=search_filter
                )
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=pool_size
        )

        # Fallback to full collection if filtered search too sparse
        if len(hybrid_pool.points) < 3 and search_filter:
            logger.debug("Filtered search returned too few results — falling back to full collection")
            hybrid_pool = client.query_points(
                collection_name=settings.qdrant_collection,
                prefetch=[
                    models.Prefetch(query=dense_vector, using="", limit=pool_size),
                    models.Prefetch(query=sparse_vector, using="text-sparse", limit=pool_size)
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                limit=pool_size
            )

        if not hybrid_pool.points:
            logger.info("Track B: No candidates found in Qdrant")
            return []

        # ── 4. Cross-encoder reranking ────────────────────────
        candidates = []
        for point in hybrid_pool.points:
            p = point.payload
            context_str = (
                f"Table: {p.get('target_table')} | "
                f"Column: {p.get('target_column')} | "
                f"Literal: {p.get('db_literal')} | "
                f"Meaning: {p.get('resolved_description')}"
            )
            candidates.append({
                "context_string": context_str,
                "payload": p,
                "initial_score": point.score
            })

        reranker = _get_reranker()
        documents = [c["context_string"] for c in candidates]
        rerank_scores = list(reranker.rerank(question, documents))

        for idx, score in enumerate(rerank_scores):
            candidates[idx]["rerank_score"] = float(score)

        candidates.sort(key=lambda x: x["rerank_score"], reverse=True)

        # ── 5. Filter and format results ──────────────────────
        anchors = []
        for c in candidates[:settings.track_b_match_limit]:
            if c["rerank_score"] < settings.reranker_threshold:
                continue
            p = c["payload"]
            anchors.append({
                "table": p.get("target_table"),
                "column": p.get("target_column"),
                "literal": p.get("db_literal"),
                "meaning": p.get("resolved_description"),
                "confidence": round(c["rerank_score"], 3)
            })

        logger.info(f"Track B found {len(anchors)} semantic anchors")

        if span:
            span.add_event("track_b_results", {
                "pool_size": len(hybrid_pool.points),
                "anchors_after_reranking": len(anchors),
                "anchors": anchors
            })

        return anchors

    except Exception as e:
        logger.error(f"Track B search failed: {e}")
        return []
