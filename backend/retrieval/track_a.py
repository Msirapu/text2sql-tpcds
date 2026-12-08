"""
Track A — PageIndex Schema Retrieval with Relationship Expansion
=================================================================

Schema-agnostic three-phase retrieval. No table names, column names,
or domain keywords are hardcoded anywhere in this file's logic or
prompts.

PHASE 1 — LLM Tree Navigation (~1,150 tokens):
  LLM reads a compact nav summary (titles + summaries only) and
  returns node_ids of the core tables needed. Rate limit retries
  are handled transparently in llm/client.py — the system waits
  and retries rather than falling back to a degraded result.
  If the LLM call ultimately fails, raises an exception so the
  pipeline fails cleanly rather than returning wrong results.

PHASE 2 — Relationship Expansion (0 tokens, instant):
  For each LLM-selected node, follow declared FK relationships
  and add every directly related table as a candidate.
  The original LLM-selected tables are marked as "core" —
  the reranker will not prune them.

PHASE 3 — Reranker filters candidates (reranker.py):
  Cross-encoder scores all candidates. Core tables are protected.
  Relationship-expanded additions are filtered to top-K.
"""

import json
import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_schema_tree: Optional[Dict] = None
_nav_summary: Optional[str] = None


# ══════════════════════════════════════════════════════════════
# TREE LOADING
# ══════════════════════════════════════════════════════════════

async def _load_schema_tree(settings) -> Tuple[Dict, str]:
    global _schema_tree, _nav_summary
    if _schema_tree is not None and _nav_summary is not None:
        return _schema_tree, _nav_summary
    if getattr(settings, 'cosmos_endpoint', '') and getattr(settings, 'cosmos_key', ''):
        tree, nav = await _load_from_cosmos(settings)
        if tree:
            _schema_tree, _nav_summary = tree, nav
            return _schema_tree, _nav_summary
    tree, nav = _load_from_file()
    _schema_tree, _nav_summary = tree, nav
    return _schema_tree, _nav_summary


async def _load_from_cosmos(settings) -> Tuple[Optional[Dict], Optional[str]]:
    try:
        from azure.cosmos import CosmosClient
        client = CosmosClient(url=settings.cosmos_endpoint, credential=settings.cosmos_key)
        db = client.get_database_client(settings.cosmos_database)
        container = db.get_container_client(settings.cosmos_container)
        schema_doc_id = settings.schema_doc_id
        items = list(container.query_items(
            query=f"SELECT * FROM c WHERE c.id = '{schema_doc_id}'",
            enable_cross_partition_query=True
        ))
        if not items:
            return None, None
        doc = items[0]
        tree = doc.get("tree", {})
        nav = doc.get("navigation_summary", "") or _build_nav_summary(tree)
        return tree, nav
    except Exception as e:
        logger.error(f"Cosmos DB load failed: {e}")
        return None, None


def _load_from_file() -> Tuple[Dict, str]:
    import os
    for path in ["/app/backend/data/schema_index.json",
                 "/app/data/schema_index.json",
                 "data/schema_index.json"]:
        if os.path.exists(path):
            try:
                with open(path) as f:
                    data = json.load(f)
                tree = data.get("tree", data)
                nav = data.get("navigation_summary", "") or _build_nav_summary(tree)
                logger.info(f"Schema loaded from: {path}")
                return tree, nav
            except Exception as e:
                logger.error(f"File load failed {path}: {e}")
    logger.error("No schema file found")
    return {}, ""


def _build_nav_summary(tree: Dict) -> str:
    """Navigation summary — titles and summaries only, no column details."""
    lines = []
    def traverse(node, depth=0):
        indent = "  " * depth
        node_id = node.get("node_id", "")
        title = node.get("title", "")
        summary = node.get("summary", "")
        lines.append(f"{indent}[{node_id}] {title}")
        if summary and depth > 0:
            lines.append(f"{indent}    {summary[:60]}")
        for child in node.get("nodes", []):
            traverse(child, depth + 1)
    traverse(tree)
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════
# TREE NAVIGATION UTILITIES
# ══════════════════════════════════════════════════════════════

def _get_node_by_id(tree: Dict, node_id: str) -> Optional[Dict]:
    if tree.get("node_id") == node_id:
        return tree
    for child in tree.get("nodes", []):
        found = _get_node_by_id(child, node_id)
        if found:
            return found
    return None


def _collect_leaf_nodes(node: Dict) -> List[Dict]:
    """
    A real table/leaf node always carries a "columns" key (see
    generate_page_index.py / schema_sync.py — every leaf this tree
    ever produces has one). Testing for that, rather than "has no
    children", is what actually distinguishes a table from a domain
    container — an EMPTY domain (no children left, e.g. after all its
    analyst-created tables were dropped) has neither, and the old
    "no children" test misidentified it as a phantom table with no
    columns. Verified this miscounted a real /schema/graph and an
    intent-classifier table count by exactly one before the fix.
    """
    if "columns" in node:
        return [node]
    leaves = []
    for child in node.get("nodes", []):
        if isinstance(child, dict):
            leaves.extend(_collect_leaf_nodes(child))
    return leaves


def _get_all_leaf_nodes(tree: Dict) -> Dict[str, Dict]:
    """Flat index of all leaf nodes keyed by table name (first word of title)."""
    index = {}
    def traverse(node):
        if "columns" in node:
            title = node.get("title", "").split(" ")[0].lower()
            if title:
                index[title] = node
            return
        for child in node.get("nodes", []):
            if isinstance(child, dict):
                traverse(child)
    traverse(tree)
    return index


def get_table_node(tree: Dict, table_name: str) -> Optional[Dict]:
    """Look up a single leaf/table node by name (case-insensitive), e.g. for the analyst's 'describe' intent."""
    if not table_name:
        return None
    return _get_all_leaf_nodes(tree).get(table_name.lower().strip())


def fetch_full_schemas(tree: Dict, node_ids: List[str]) -> Dict[str, Dict]:
    """Fetch complete column definitions for the given node_ids. Zero tokens."""
    result = {}
    for node_id in node_ids:
        node = _get_node_by_id(tree, node_id)
        if not node:
            continue
        for leaf in _collect_leaf_nodes(node):
            title = leaf.get("title", leaf.get("node_id", "unknown"))
            result[title] = leaf
    return result


def extract_table_names(schemas: Dict[str, Dict]) -> List[str]:
    return [
        title.split(" ")[0].lower().strip()
        for title in schemas.keys()
        if title and not title.startswith("_")
    ]


# ══════════════════════════════════════════════════════════════
# PHASE 2: RELATIONSHIP EXPANSION
# ══════════════════════════════════════════════════════════════

def expand_by_relationships(
    selected_schemas: Dict[str, Dict],
    all_leaf_nodes: Dict[str, Dict]
) -> Dict[str, Dict]:
    """
    For each selected table, follow declared FK relationships and add
    all directly related tables as candidates for the reranker.
    """
    expanded = dict(selected_schemas)
    added = []

    for table_name, node in selected_schemas.items():
        if not isinstance(node, dict):
            continue
        relationships = node.get("relationships", {})
        if not isinstance(relationships, dict):
            continue
        for related_table_name in relationships.keys():
            related_node = all_leaf_nodes.get(related_table_name.lower())
            if related_node:
                original_title = related_node.get("title", related_table_name)
                if original_title not in expanded:
                    expanded[original_title] = related_node
                    added.append(related_table_name)

    if added:
        logger.info(f"Relationship expansion added: {added}")

    return expanded


# ══════════════════════════════════════════════════════════════
# PHASE 1: LLM TREE NAVIGATION
# ══════════════════════════════════════════════════════════════

async def navigate_tree(
    question: str,
    nav_summary: str,
    settings,
    span=None
) -> List[str]:
    """
    Phase 1: LLM reads compact nav summary and selects core node_ids.

    Rate limit retries are handled in llm/client.py — the call blocks
    and retries transparently. If all retries are exhausted the exception
    propagates up and the pipeline fails cleanly with an error message
    to the user, rather than silently returning wrong results from a
    degraded fallback.
    """
    from backend.llm.client import call_llm, extract_json

    system_prompt = (
        "You are a schema navigator. You will be given a hierarchical schema "
        "tree (node_ids with titles and short summaries) and a question.\n\n"
        "Select the node_ids of the CORE tables most directly needed to answer "
        "the question — typically the primary fact/event table(s) the question "
        "is about, plus any table explicitly needed for a filter mentioned in "
        "the question (e.g. a time period, a specific attribute named in the "
        "question).\n\n"
        "Do not try to anticipate every dimension or lookup table the query "
        "might eventually need — related tables are automatically added later "
        "from the schema's own declared relationships. Focus only on picking "
        "the right starting point(s) in the tree.\n\n"
        "Prefer specific leaf node_ids over broad parent/domain node_ids when "
        "the tree distinguishes between them.\n\n"
        "Return JSON only: {\"node_ids\": [\"<id1>\", \"<id2>\"]}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": (
            f"Question: {question}\n\n"
            f"Schema Tree:\n{nav_summary}\n\n"
            f"Return core node_ids JSON."
        )}
    ]

    # max_tokens=500 — enough for a list of ~10 node_ids with formatting
    # client.py handles rate limit retries transparently
    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages,
        settings=settings,
        json_mode=False,
        max_tokens=500
    )

    if span:
        span.record_llm_call(
            name="pageindex_tree_navigation",
            model=settings.llm_model_name,
            prompt_messages=messages,
            completion=response_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens
        )

    parsed = extract_json(response_text)
    node_ids = parsed.get("node_ids", []) if parsed else []

    # Handle truncated JSON — extract any node_ids already written
    # e.g. response was {"node_ids": ["01.01", "04. (truncated)
    if not node_ids and response_text:
        import re
        partial = re.findall(r'"(\d+\.\d+)"', response_text)
        if partial:
            node_ids = partial
            logger.warning(f"Truncated nav response — extracted partial: {node_ids}")

    # If still empty, retry once
    if not node_ids:
        logger.warning(
            f"Tree navigation returned empty node_ids "
            f"(raw={repr(response_text[:100])}) — retrying"
        )
        response_text2, input_tokens2, output_tokens2 = await call_llm(
            messages=messages,
            settings=settings,
            json_mode=False,
            max_tokens=500
        )
        parsed2 = extract_json(response_text2)
        node_ids = parsed2.get("node_ids", []) if parsed2 else []
        input_tokens += input_tokens2
        output_tokens += output_tokens2

        if not node_ids:
            raise ValueError(
                f"Tree navigation returned no node_ids after retry. "
                f"Raw: {response_text2[:200]}"
            )

    logger.info(
        f"Tree navigation: {node_ids} "
        f"(in={input_tokens} out={output_tokens} "
        f"TPM={input_tokens + output_tokens})"
    )
    return node_ids


# ══════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════

async def get_relevant_schema(
    question: str,
    settings,
    span=None
) -> Tuple[Dict[str, Dict], List[str]]:
    """
    Full three-phase PageIndex schema retrieval.

    Phase 1: LLM navigates tree → selects core node_ids
    Phase 2: Fetch full schemas + expand by FK relationships
    Phase 3: Inject core table tracking → reranker filters

    The '_core_tables' sentinel in the returned dict tells the
    reranker which tables to protect from pruning. It is stripped
    before blueprint building.
    """
    tree, nav_summary = await _load_schema_tree(settings)
    if not tree:
        logger.error("Schema tree unavailable")
        return {}, []

    if span:
        span.set_input({"question": question, "phase": "pageindex_three_phase"})

    all_leaf_nodes = _get_all_leaf_nodes(tree)

    # Phase 1: LLM navigation — raises on failure, no silent fallback
    node_ids = await navigate_tree(question, nav_summary, settings, span)

    # Phase 2a: Fetch full schemas for LLM-selected nodes
    selected_schemas = fetch_full_schemas(tree, node_ids)

    if not selected_schemas:
        raise ValueError(
            f"fetch_full_schemas returned empty for node_ids={node_ids}. "
            f"Check that node_ids exist in the schema tree."
        )

    # Remember which tables the LLM deliberately selected
    core_table_titles = set(selected_schemas.keys())

    # Phase 2b: Expand by FK relationships
    expanded_schemas = expand_by_relationships(selected_schemas, all_leaf_nodes)

    # Inject core tracking for reranker
    expanded_schemas["_core_tables"] = {"_core_titles": list(core_table_titles)}

    table_names = extract_table_names(expanded_schemas)

    logger.info(
        f"Track A: {len(selected_schemas)} core → "
        f"{len(expanded_schemas) - 1} after expansion → "
        f"core protected: {core_table_titles}"
    )

    if span:
        span.set_output({
            "core_nodes": node_ids,
            "core_tables": list(core_table_titles),
            "expanded_tables": table_names,
            "expansion_added": len(expanded_schemas) - 1 - len(selected_schemas)
        })

    return expanded_schemas, table_names


# ══════════════════════════════════════════════════════════════
# CACHE MANAGEMENT
# ══════════════════════════════════════════════════════════════

def invalidate_schema_cache():
    global _schema_tree, _nav_summary
    _schema_tree = None
    _nav_summary = None
    logger.info("Schema tree cache invalidated")


# ══════════════════════════════════════════════════════════════
# LEGACY COMPATIBILITY
# ══════════════════════════════════════════════════════════════

async def fetch_schema_from_cosmos(settings) -> Dict:
    tree, _ = await _load_schema_tree(settings)
    return tree


async def prune_schema(question, full_schema, settings, span=None):
    return await get_relevant_schema(question, settings, span)
