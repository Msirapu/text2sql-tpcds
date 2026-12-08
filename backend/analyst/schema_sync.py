"""
Schema Sync — Introspection + Track A/B Resync
=================================================
After the Analyst flow successfully applies a DDL change, this module
keeps the rest of the system honest about the live schema:

  1. introspect_table()   — reads the REAL structure (columns, PK, FK)
     of a table straight from Postgres via pg_catalog. Structural facts
     always come from here, never from the LLM.
  2. check_inbound_references() — used before allowing a DROP. See the
     note below: this checks BOTH real DB foreign keys AND the curated
     schema_index.json relationships dict, because...
  3. draft_semantic_metadata() — one LLM call that drafts the curated
     prose (summary/grain/column descriptions) in the same style as
     data/generate_page_index.py's hand-written tree, from the
     structural facts introspect_table() already gathered.
  4. sync_schema_tree() / remove_from_schema_tree() — merge or remove
     a table's node in backend/data/schema_index.json (Track A) and
     call track_a.invalidate_schema_cache() so the running backend
     picks it up immediately, no restart needed. Writes are atomic
     (temp file + os.replace()) to avoid a concurrent request reading
     a half-written file.
  5. sync_qdrant_anchors() / remove_qdrant_anchors() — incrementally
     upsert/delete semantic anchors for one table in the SAME Qdrant
     collection Track B already queries (Track B), never a full
     delete+recreate like data/sync_qdrant.py's bulk script does.

IMPORTANT — why check_inbound_references() checks two sources:
This TPC-DS database has ZERO enforced foreign key constraints (bulk-
loaded benchmark data — verified directly: `SELECT count(*) FROM
pg_constraint WHERE contype='f'` returns 0, despite 87 primary keys
existing). The 24 base tables' relationships are documented only in
schema_index.json's curated `relationships` dicts, not in the database
itself. A DROP safety check based on pg_catalog FKs alone would wrongly
say "safe to drop" for a table like date_dim that nearly every fact
table logically depends on. So this checks both: real FK constraints
(relevant for analyst-created tables that declare them) and the
curated tree's relationships (relevant for the original 24 tables).
"""

import json
import logging
import os
import re
import uuid
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TABLE_NAME_PATTERN = re.compile(r'^[a-z_][a-z0-9_]*$')

# Same candidate paths track_a.py's _load_from_file() checks, in the
# same order — we need to write back to whichever one it actually read.
SCHEMA_FILE_CANDIDATES = [
    "/app/backend/data/schema_index.json",
    "/app/data/schema_index.json",
    "data/schema_index.json",
]

ANALYST_DOMAIN_ID = "analyst"  # internal node_id only, never shown in the UI
ANALYST_DOMAIN_TITLE = "Technical-Created Tables"  # shown in the ER diagram legend

QDRANT_ANCHOR_NAMESPACE = uuid.UUID("6f1c6e0a-6a29-4f4e-8c9a-1a6b6a0b7a11")


def is_valid_table_name(name: str) -> bool:
    return bool(TABLE_NAME_PATTERN.match((name or "").strip()))


# ══════════════════════════════════════════════════════════════
# INTROSPECTION — structural facts, straight from Postgres
# ══════════════════════════════════════════════════════════════

async def introspect_table(table_name: str, settings) -> Optional[Dict]:
    """
    Returns {"columns": [...], "primary_key": [...], "foreign_keys": [...]}
    for a real, existing table. Returns None if the table doesn't exist
    (expected when introspecting a *proposed* new table during preview —
    not an error).
    """
    if not is_valid_table_name(table_name):
        raise ValueError(f"Invalid table name: {table_name!r}")

    import asyncpg
    from backend.execution.db_executor import get_connection_pool

    pool = await get_connection_pool(settings)
    if not pool:
        raise RuntimeError("Database connection unavailable")

    async with pool.acquire() as conn:
        try:
            await conn.fetchval("SELECT $1::regclass", table_name)
        except asyncpg.UndefinedTableError:
            return None

        column_rows = await conn.fetch(
            """
            SELECT a.attname AS column_name,
                   pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                   a.attnotnull AS not_null
            FROM pg_attribute a
            WHERE a.attrelid = $1::regclass
              AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            table_name,
        )

        pk_rows = await conn.fetch(
            """
            SELECT a.attname AS column_name
            FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
            WHERE i.indrelid = $1::regclass AND i.indisprimary
            ORDER BY array_position(i.indkey, a.attnum)
            """,
            table_name,
        )
        primary_key = {row["column_name"] for row in pk_rows}

        fk_rows = await conn.fetch(
            """
            SELECT src.attname AS source_column,
                   ref_cls.relname AS target_table,
                   ref_att.attname AS target_column
            FROM pg_constraint con
            JOIN pg_class cls ON cls.oid = con.conrelid
            JOIN pg_class ref_cls ON ref_cls.oid = con.confrelid
            JOIN LATERAL unnest(con.conkey, con.confkey) AS cols(srcnum, refnum) ON true
            JOIN pg_attribute src ON src.attrelid = con.conrelid AND src.attnum = cols.srcnum
            JOIN pg_attribute ref_att ON ref_att.attrelid = con.confrelid AND ref_att.attnum = cols.refnum
            WHERE con.contype = 'f' AND cls.oid = $1::regclass
            """,
            table_name,
        )

        # Inbound: other tables whose FK points at this one.
        inbound_fk_rows = await conn.fetch(
            """
            SELECT cls.relname AS source_table
            FROM pg_constraint con
            JOIN pg_class cls ON cls.oid = con.conrelid
            WHERE con.contype = 'f' AND con.confrelid = $1::regclass
            """,
            table_name,
        )

        columns = []
        for row in column_rows:
            col_name = row["column_name"]
            key = "PK" if col_name in primary_key else ""
            columns.append({
                "name": col_name,
                "type": row["data_type"],
                "not_null": row["not_null"],
                "key": key,
            })

        return {
            "columns": columns,
            "primary_key": sorted(primary_key),
            "foreign_keys": [dict(r) for r in fk_rows],
            "inbound_foreign_keys": sorted({r["source_table"] for r in inbound_fk_rows}),
        }


async def check_inbound_references(table_name: str, settings) -> List[str]:
    """
    Tables that reference table_name — checked before allowing a DROP.
    Combines real DB foreign keys (pg_catalog) with the curated
    schema_index.json relationships dict (see module docstring for why
    both are needed on this particular database).
    """
    referencing: set = set()

    info = await introspect_table(table_name, settings)
    if info:
        referencing.update(info.get("inbound_foreign_keys", []))

    from backend.retrieval.track_a import fetch_schema_from_cosmos
    tree = await fetch_schema_from_cosmos(settings)
    for domain_node in (tree or {}).get("nodes", []):
        for leaf in _collect_leaves(domain_node):
            leaf_title = leaf.get("title", "")
            leaf_name = leaf_title.split(" ")[0].lower().strip()
            if leaf_name == table_name.lower():
                continue
            relationships = leaf.get("relationships", {})
            if isinstance(relationships, dict) and table_name.lower() in {
                str(k).lower() for k in relationships.keys()
            }:
                referencing.add(leaf_name)

    return sorted(referencing)


# ══════════════════════════════════════════════════════════════
# LLM-DRAFTED SEMANTIC METADATA — prose only, never structural facts
# ══════════════════════════════════════════════════════════════

async def draft_semantic_metadata(table_name: str, columns: List[Dict], settings, span=None) -> Dict:
    """
    Drafts summary/grain/per-column description prose in the same
    curated style as data/generate_page_index.py's hand-written tree.
    Falls back to plain structural defaults if the LLM call fails —
    never blocks a successful DDL apply on this being perfect.
    """
    from backend.llm.client import call_llm, extract_json
    from backend.prompts.manager import get_prompt

    column_list = "\n".join(
        f"  {c['name']} ({c['type']}){' PRIMARY KEY' if c['key'] == 'PK' else ''}"
        for c in columns
    )

    system_prompt, _ = await get_prompt("schema_metadata_draft_prompt")

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"Table: {table_name}\nColumns:\n{column_list}"}
    ]

    try:
        response_text, input_tokens, output_tokens = await call_llm(
            messages=messages, settings=settings, json_mode=False, max_tokens=800
        )
        if span:
            span.record_llm_call(
                name="analyst_schema_metadata", model=settings.llm_model_name,
                prompt_messages=messages, completion=response_text,
                input_tokens=input_tokens, output_tokens=output_tokens
            )
        parsed = extract_json(response_text)
        if parsed and isinstance(parsed.get("columns"), dict):
            return parsed
    except Exception as e:
        logger.warning(f"draft_semantic_metadata failed for {table_name}: {e}")

    return {
        "summary": f"Table {table_name} (created via Technical tab).",
        "grain": "Unknown — not yet described.",
        "columns": {}
    }


# ══════════════════════════════════════════════════════════════
# SCHEMA TREE — atomic read/merge/write + Track A cache invalidation
# ══════════════════════════════════════════════════════════════

def _collect_leaves(node: Dict) -> List[Dict]:
    # A real table always has a "columns" key — see track_a.py's
    # identical fix for why "has no children" misidentifies an empty
    # domain container as a phantom table.
    if "columns" in node:
        return [node]
    leaves = []
    for child in node.get("nodes", []):
        if isinstance(child, dict):
            leaves.extend(_collect_leaves(child))
    return leaves


def _resolve_schema_file_path() -> Optional[str]:
    for path in SCHEMA_FILE_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def _load_file_data(path: str) -> Dict:
    """
    Load the WHOLE file as generate_page_index.py writes it:
    {schema_id, schema_version, description, tree: {node_id:"root",
    title, summary, nodes:[8 domains]}, navigation_summary, leaf_count,
    business_concepts}. The actual domain/table tree lives under the
    "tree" key — track_a._load_from_file() does `data.get("tree", data)`
    to extract it. Every read/write here must go through that same
    "tree" key, not the file's top level, or Track A will never see
    what gets written (this bit us once already — verified by testing).
    """
    with open(path) as f:
        data = json.load(f)
    data.setdefault("tree", {"node_id": "root", "title": "Schema", "nodes": []})
    return data


def _write_file_data_atomic(file_data: Dict, path: str) -> None:
    """Write via temp file + os.replace() — atomic on POSIX and Windows,
    so a concurrent reader never sees a half-written file. Clears the
    cached navigation_summary so track_a rebuilds it from the current
    (just-mutated) tree instead of serving a stale summary that doesn't
    mention the table that was just added or removed."""
    file_data.pop("navigation_summary", None)
    fd_path = f"{path}.tmp-{uuid.uuid4().hex[:8]}"
    with open(fd_path, "w") as f:
        json.dump(file_data, f, indent=2)
    os.replace(fd_path, path)


def _find_or_create_analyst_domain(root_tree: Dict) -> Dict:
    for domain_node in root_tree.get("nodes", []):
        if domain_node.get("node_id") == ANALYST_DOMAIN_ID:
            return domain_node
    new_domain = {
        "node_id": ANALYST_DOMAIN_ID,
        "title": ANALYST_DOMAIN_TITLE,
        "summary": "Tables and views created through the Technical tab. "
                    "Structure is introspected from the live database; "
                    "descriptions are best-effort LLM-drafted.",
        "nodes": []
    }
    root_tree.setdefault("nodes", []).append(new_domain)
    return new_domain


async def sync_schema_tree(
    table_name: str, settings, span=None, analyst_metadata: Optional[Dict[str, str]] = None
) -> Dict:
    """
    Introspects table_name from the live DB, drafts semantic metadata,
    and merges the resulting node into schema_index.json — under a
    dedicated "Analyst-Created Tables" domain so the 8 curated domains
    stay untouched. Invalidates Track A's cache afterward so the
    running backend picks it up on the very next request.

    analyst_metadata: answers the analyst gave to the metadata
    questions ddl_generator.classify_and_generate() drafted for a
    create_table request — keys "table_summary", "table_grain", and
    "col_description:<column_name>". These are AUTHORITATIVE and
    override whatever this table already has wherever provided.

    Priority for everything else (summary, grain, each column's
    description): a value already curated on this table's EXISTING
    node > a fresh LLM draft. Previously this always re-derived
    everything from a new LLM call, so any add_column (or any apply
    with no matching analyst_metadata key) silently overwrote
    previously-curated descriptions — including ones set through the
    Technical tab's update_metadata intent — with a fresh guess. The
    LLM draft is now only used to fill in what's genuinely missing
    (e.g. a brand-new column from this apply), so coverage is never
    worse than before this existed, but existing curation is never
    clobbered by an unrelated later change.
    """
    info = await introspect_table(table_name, settings)
    if not info:
        raise ValueError(f"Table {table_name!r} does not exist — cannot sync a node for it")

    path = _resolve_schema_file_path()
    if not path:
        raise RuntimeError("schema_index.json not found — cannot sync")

    file_data = _load_file_data(path)
    root_tree = file_data["tree"]

    domain = _find_or_create_analyst_domain(root_tree)
    existing_index = next(
        (i for i, n in enumerate(domain["nodes"]) if n.get("title") == table_name),
        None
    )
    existing_node = domain["nodes"][existing_index] if existing_index is not None else None
    existing_columns = existing_node.get("columns", {}) if existing_node else {}
    existing_columns = existing_columns if isinstance(existing_columns, dict) else {}

    metadata = await draft_semantic_metadata(table_name, info["columns"], settings, span)
    draft_col_descriptions = dict(metadata.get("columns", {})) if isinstance(metadata, dict) else {}
    draft_summary = metadata.get("summary", f"Table {table_name}.")
    draft_grain = metadata.get("grain", "")

    table_summary = (existing_node.get("summary") if existing_node else "") or draft_summary
    table_grain = (existing_node.get("grain") if existing_node else "") or draft_grain

    col_descriptions = {}
    for col_name, col_info in existing_columns.items():
        if isinstance(col_info, dict) and col_info.get("description"):
            col_descriptions[col_name] = col_info["description"]
    for col_name, desc in draft_col_descriptions.items():
        col_descriptions.setdefault(col_name, desc)

    analyst_metadata = analyst_metadata or {}
    for key, answer in analyst_metadata.items():
        answer = (answer or "").strip()
        if not answer:
            continue
        if key == "table_summary":
            table_summary = answer
        elif key == "table_grain":
            table_grain = answer
        elif key.startswith("col_description:"):
            col_descriptions[key.split(":", 1)[1]] = answer

    columns_dict = {}
    for col in info["columns"]:
        key = col["key"]
        if not key and col["name"] in info["primary_key"]:
            key = "PK"
        columns_dict[col["name"]] = {
            "type": col["type"],
            "key": key,
            "description": col_descriptions.get(col["name"], "")
        }

    relationships = {}
    for fk in info["foreign_keys"]:
        relationships[fk["target_table"]] = f"{fk['source_column']} = {fk['target_column']}"

    node = {
        "node_id": f"{ANALYST_DOMAIN_ID}.{table_name}",
        "title": table_name,
        "summary": table_summary,
        "grain": table_grain,
        "columns": columns_dict,
        "relationships": relationships,
    }

    if existing_index is not None:
        domain["nodes"][existing_index] = node
    else:
        domain["nodes"].append(node)

    _write_file_data_atomic(file_data, path)

    from backend.retrieval.track_a import invalidate_schema_cache
    invalidate_schema_cache()

    logger.info(f"Schema tree synced for table: {table_name}")
    return node


async def remove_from_schema_tree(table_name: str, settings) -> bool:
    """DROP's counterpart — removes the node so Track A stops navigating
    toward a table that no longer exists. Returns True if a node was
    actually removed."""
    path = _resolve_schema_file_path()
    if not path:
        raise RuntimeError("schema_index.json not found — cannot sync")

    file_data = _load_file_data(path)
    root_tree = file_data["tree"]

    removed = False
    for domain_node in root_tree.get("nodes", []):
        nodes = domain_node.get("nodes", [])
        before = len(nodes)
        domain_node["nodes"] = [n for n in nodes if n.get("title") != table_name]
        if len(domain_node["nodes"]) != before:
            removed = True

    if removed:
        _write_file_data_atomic(file_data, path)
        from backend.retrieval.track_a import invalidate_schema_cache
        invalidate_schema_cache()
        logger.info(f"Schema tree node removed for table: {table_name}")

    return removed


def find_table_node(table_name: str) -> Optional[Dict]:
    """Read-only lookup of a table's current PageIndex node, in ANY
    domain (not just analyst-created) — used to preview an
    update_metadata edit before it's applied."""
    path = _resolve_schema_file_path()
    if not path:
        return None
    file_data = _load_file_data(path)
    for domain_node in file_data["tree"].get("nodes", []):
        for leaf in _collect_leaves(domain_node):
            if leaf.get("title") == table_name:
                return leaf
    return None


def update_metadata_field(
    table_name: str, field: str, value: str, column_name: Optional[str] = None
) -> Tuple[bool, str]:
    """
    Surgically patch ONE field of an existing table's PageIndex node —
    table_summary, table_grain, or one column's description — leaving
    everything else untouched. Deliberately NOT sync_schema_tree(),
    which re-derives every column description from a fresh LLM call
    and would silently clobber previously-curated descriptions that
    weren't part of THIS edit.
    """
    path = _resolve_schema_file_path()
    if not path:
        return False, "schema_index.json not found — cannot update"

    file_data = _load_file_data(path)
    root_tree = file_data["tree"]

    target_node = None
    for domain_node in root_tree.get("nodes", []):
        for leaf in _collect_leaves(domain_node):
            if leaf.get("title") == table_name:
                target_node = leaf
                break
        if target_node:
            break

    if target_node is None:
        return False, f"No PageIndex node found for table '{table_name}'"

    if field == "table_summary":
        target_node["summary"] = value
    elif field == "table_grain":
        target_node["grain"] = value
    elif field == "col_description":
        columns = target_node.setdefault("columns", {})
        match_key = next((k for k in columns if k.lower() == (column_name or "").lower()), None)
        if not match_key:
            return False, f"Column '{column_name}' not found on '{table_name}'"
        if not isinstance(columns[match_key], dict):
            columns[match_key] = {"type": "", "key": "", "description": ""}
        columns[match_key]["description"] = value
    else:
        return False, f"Unknown metadata field: {field}"

    _write_file_data_atomic(file_data, path)

    from backend.retrieval.track_a import invalidate_schema_cache
    invalidate_schema_cache()

    logger.info(f"Metadata field '{field}' updated for table '{table_name}'")
    return True, "OK"


# ══════════════════════════════════════════════════════════════
# QDRANT — incremental anchor sync (upsert-only, never recreate)
# ══════════════════════════════════════════════════════════════

def _anchor_point_id(table: str, column: str, literal: str) -> str:
    # Deterministic UUID — data/sync_qdrant.py's bulk script uses small
    # sequential integer IDs (0..N-1) for the curated anchors; reusing
    # that scheme here risks silently overwriting a curated anchor via
    # upsert-by-same-ID. UUIDs avoid collision and make re-syncing the
    # same table idempotent (update in place, no duplicates).
    return str(uuid.uuid5(QDRANT_ANCHOR_NAMESPACE, f"{table}.{column}.{literal}"))


async def sync_qdrant_anchors(table_name: str, settings, sample_limit: int = 20) -> int:
    """
    Best-effort: for low-cardinality text columns with existing data,
    sample distinct values and upsert them as semantic anchors into the
    same collection Track B queries. Returns the number of anchors
    written. Never raises — logs and returns 0 on any failure, since
    this must never block a successful DDL apply.
    """
    try:
        info = await introspect_table(table_name, settings)
        if not info:
            return 0

        text_columns = [
            c["name"] for c in info["columns"]
            if any(t in c["type"] for t in ("character", "text"))
        ]
        if not text_columns:
            return 0

        from backend.execution.db_executor import get_connection_pool
        pool = await get_connection_pool(settings)
        if not pool:
            return 0

        candidates = []
        async with pool.acquire() as conn:
            for col in text_columns:
                try:
                    rows = await conn.fetch(
                        f'SELECT DISTINCT "{col}" AS v FROM "{table_name}" '
                        f'WHERE "{col}" IS NOT NULL LIMIT {sample_limit + 1}'
                    )
                except Exception:
                    continue
                if len(rows) == 0 or len(rows) > sample_limit:
                    continue  # empty or too high-cardinality to be a useful anchor
                for row in rows:
                    candidates.append((col, str(row["v"])))

        if not candidates:
            return 0

        from backend.llm.client import call_llm, extract_json
        from backend.prompts.manager import get_prompt
        system_prompt, _ = await get_prompt("qdrant_anchor_prompt")
        pairs_text = "\n".join(f"  {col}: {val}" for col, val in candidates[:40])
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Table: {table_name}\nPairs:\n{pairs_text}"}
        ]
        response_text, _, _ = await call_llm(
            messages=messages, settings=settings, json_mode=False, max_tokens=800
        )
        parsed = extract_json(response_text) or {}
        descriptions = parsed.get("descriptions", []) if isinstance(parsed, dict) else []

        from backend.retrieval.track_b import _get_dense_model, _get_sparse_model
        from qdrant_client import QdrantClient, models

        client = QdrantClient(
            host=settings.qdrant_host, port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None
        )
        dense_model = _get_dense_model()
        sparse_model = _get_sparse_model()

        texts = []
        payloads = []
        for i, (col, val) in enumerate(candidates[:40]):
            desc = descriptions[i] if i < len(descriptions) else f"{val} value for {col}"
            texts.append(desc)
            payloads.append({
                "resolved_description": desc,
                "db_literal": val,
                "target_table": table_name,
                "target_column": col,
                "anchor_type": "analyst_created"
            })

        dense_vectors = list(dense_model.embed(texts))
        sparse_vectors = list(sparse_model.embed(texts))

        points = []
        for (col, val), payload, dv, sv in zip(candidates[:40], payloads, dense_vectors, sparse_vectors):
            points.append(models.PointStruct(
                id=_anchor_point_id(table_name, col, val),
                vector={
                    "": dv.tolist(),
                    "text-sparse": models.SparseVector(
                        indices=sv.indices.tolist(), values=sv.values.tolist()
                    )
                },
                payload=payload
            ))

        client.upsert(collection_name=settings.qdrant_collection, points=points)
        logger.info(f"Qdrant anchors synced for {table_name}: {len(points)} anchors")
        return len(points)

    except Exception as e:
        logger.warning(f"Qdrant anchor sync failed for {table_name} (non-blocking): {e}")
        return 0


async def remove_qdrant_anchors(table_name: str, settings) -> int:
    """DROP's counterpart — deletes this table's anchors by payload
    filter (scoped, not a full collection recreate). Best-effort."""
    try:
        from qdrant_client import QdrantClient, models

        client = QdrantClient(
            host=settings.qdrant_host, port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None
        )
        client.delete(
            collection_name=settings.qdrant_collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[models.FieldCondition(
                        key="target_table", match=models.MatchValue(value=table_name)
                    )]
                )
            )
        )
        logger.info(f"Qdrant anchors removed for {table_name}")
        return 1
    except Exception as e:
        logger.warning(f"Qdrant anchor removal failed for {table_name} (non-blocking): {e}")
        return 0


async def get_qdrant_anchor(
    table_name: str, column_name: str, literal_value: str, settings
) -> Optional[Dict]:
    """Read-only lookup of one anchor's current payload by its
    deterministic ID — used to preview an update_metadata edit
    (show current meaning vs. proposed new one) before it's applied."""
    try:
        from qdrant_client import QdrantClient

        client = QdrantClient(
            host=settings.qdrant_host, port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None
        )
        point_id = _anchor_point_id(table_name, column_name, literal_value)
        points = client.retrieve(
            collection_name=settings.qdrant_collection, ids=[point_id], with_payload=True
        )
        return points[0].payload if points else None
    except Exception as e:
        logger.warning(f"Qdrant anchor lookup failed for {table_name}.{column_name}={literal_value!r}: {e}")
        return None


async def update_qdrant_anchor_meaning(
    table_name: str, column_name: str, literal_value: str, new_description: str, settings
) -> Tuple[bool, str]:
    """
    Re-embeds and upserts the SAME deterministic point ID with an
    updated resolved_description, so the search vector actually
    reflects the new wording (not just the payload text) — an anchor
    is found by vector similarity to its description, so leaving the
    old vector in place would make the new wording unsearchable.
    """
    try:
        from qdrant_client import QdrantClient, models
        from backend.retrieval.track_b import _get_dense_model, _get_sparse_model

        client = QdrantClient(
            host=settings.qdrant_host, port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None
        )
        point_id = _anchor_point_id(table_name, column_name, literal_value)

        existing = client.retrieve(
            collection_name=settings.qdrant_collection, ids=[point_id], with_payload=True
        )
        if not existing:
            return False, (
                f"No existing Qdrant anchor found for {table_name}.{column_name} "
                f"= '{literal_value}'"
            )

        dense_model = _get_dense_model()
        sparse_model = _get_sparse_model()
        dv = list(dense_model.embed([new_description]))[0]
        sv = list(sparse_model.embed([new_description]))[0]

        payload = dict(existing[0].payload)
        payload["resolved_description"] = new_description

        client.upsert(
            collection_name=settings.qdrant_collection,
            points=[models.PointStruct(
                id=point_id,
                vector={
                    "": dv.tolist(),
                    "text-sparse": models.SparseVector(
                        indices=sv.indices.tolist(), values=sv.values.tolist()
                    )
                },
                payload=payload
            )]
        )
        logger.info(
            f"Qdrant anchor updated: {table_name}.{column_name}='{literal_value}' -> '{new_description}'"
        )
        return True, "OK"
    except Exception as e:
        logger.error(f"Qdrant anchor update failed: {e}")
        return False, str(e)
