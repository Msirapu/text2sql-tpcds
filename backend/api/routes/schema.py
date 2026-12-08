"""
GET /schema/graph Route
=========================
Returns the current PageIndex schema tree as a diagram-friendly
graph: nodes (tables + their columns), edges (relationships), and
domains (top-level clusters for coloring). Used by the Analyst tab's
ER diagram.

Reuses retrieval/track_a.py's tree loader directly — the exact same
tree Track A retrieval navigates — so the diagram always reflects
what the backend is actually using, including any analyst-created
tables synced in later (Phase 3).
"""

import logging
from typing import Dict, List

from backend.config.settings import get_settings
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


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


@router.get("/schema/graph")
async def schema_graph():
    from backend.retrieval.track_a import fetch_schema_from_cosmos

    settings = await get_settings()
    tree = await fetch_schema_from_cosmos(settings)

    if not tree:
        return {"nodes": [], "edges": [], "domains": []}

    domains = []
    nodes = []
    seen_edges = set()
    edges = []

    for domain_node in tree.get("nodes", []):
        if not isinstance(domain_node, dict):
            continue

        domain_id = domain_node.get("node_id", "")
        domain_title = domain_node.get("title", "")
        domains.append({
            "id": domain_id,
            "title": domain_title,
            "summary": domain_node.get("summary", "")
        })

        for table_node in _collect_leaves(domain_node):
            if not isinstance(table_node, dict):
                continue

            table_title = table_node.get("title", table_node.get("node_id", "unknown"))
            table_name = table_title.split(" ")[0].lower().strip()
            if not table_name:
                continue

            columns = []
            raw_columns = table_node.get("columns", {})
            if isinstance(raw_columns, dict):
                for col_name, col_info in raw_columns.items():
                    if isinstance(col_info, dict):
                        columns.append({
                            "name": col_name,
                            "type": col_info.get("type", ""),
                            "key": col_info.get("key", ""),
                            "description": col_info.get("description", "")
                        })

            nodes.append({
                "id": table_name,
                "title": table_title,
                "domain": domain_id,
                "summary": table_node.get("summary", ""),
                "grain": table_node.get("grain", ""),
                "columns": columns
            })

            # Dedup bidirectional join pairs — same pattern as
            # pipeline/executor.py::_build_sql_blueprint()'s join dedup.
            relationships = table_node.get("relationships", {})
            if isinstance(relationships, dict):
                for related_table, condition in relationships.items():
                    related_name = str(related_table).lower().strip()
                    if not related_name:
                        continue
                    edge_key = tuple(sorted([table_name, related_name]))
                    if edge_key in seen_edges:
                        continue
                    seen_edges.add(edge_key)
                    edges.append({
                        "source": table_name,
                        "target": related_name,
                        "condition": condition
                    })

    logger.info(
        f"Schema graph: {len(nodes)} tables, {len(edges)} relationships, "
        f"{len(domains)} domains"
    )

    return {"nodes": nodes, "edges": edges, "domains": domains}
