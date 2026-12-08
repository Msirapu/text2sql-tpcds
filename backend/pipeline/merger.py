"""
Deterministic Result Merger
===========================

Handles PARALLEL_MERGE results without an LLM.

IMPORTANT:
Each independent sub-question remains a separate result.
The merger does NOT combine rows into one dataframe.

Example:

Sub-question 1:
    [{"total_store_revenue": 917918948.37}]

Sub-question 2:
    [{"total_cataloge_revenue": 655792117.71}]

Final:
    sub_results = [
        {
            "id": 1,
            "rows": [{"total_store_revenue": 917918948.37}]
        },
        {
            "id": 2,
            "rows": [{"total_cataloge_revenue": 655792117.71}]
        }
    ]

The Streamlit UI can then render two independent tables.
"""

import logging
from typing import Dict

logger = logging.getLogger(__name__)


async def merge_results(
    original_question: str,
    sub_results: Dict[int, Dict],
    settings=None,
    span=None
) -> Dict:
    """
    Deterministically package PARALLEL_MERGE results.

    There is intentionally NO LLM call here.
    """

    if not sub_results:
        logger.warning("Merger received no sub-results")

        return {
            "sql": "",
            "rows": [],
            "row_count": 0,
            "repair_attempts": 0,
            "error": "No results from any sub-question",
            "selected_tables": [],
            "anchor_count": 0,
            "sub_results": []
        }

    ui_results = []

    total_rows = 0
    total_repairs = 0
    all_sql = []

    for sq_id in sorted(sub_results.keys()):

        result = sub_results[sq_id] or {}

        rows = result.get("rows", []) or []
        row_count = result.get("row_count", len(rows))
        sql = result.get("sql", "") or ""
        repair_attempts = result.get("repair_attempts", 0) or 0
        error = result.get("error", "") or ""
        truncated = result.get("truncated", False)

        total_rows += row_count
        total_repairs += repair_attempts

        if sql:
            all_sql.append(
                f"-- Sub-question {sq_id}\n{sql}"
            )

        # Keep this result completely separate.
        ui_results.append({
            "id": sq_id,
            "rows": rows,
            "row_count": row_count,
            "sql": sql,
            "error": error,
            "truncated": truncated
        })

        logger.info(
            f"Merger: sub-question {sq_id}: "
            f"rows={row_count}"
        )

    logger.info(
        f"Deterministic merger: "
        f"combined {len(ui_results)} sub-results "
        f"without combining their rows"
    )

    return {
        # Combined SQL is useful for the API/debugging,
        # but rows are intentionally NOT combined.
        "sql": "\n\n".join(all_sql),

        # IMPORTANT:
        # Keep top-level rows empty for PARALLEL_MERGE.
        # The real results are inside sub_results.
        "rows": [],

        # Total number of rows across all independent results.
        "row_count": total_rows,

        "repair_attempts": total_repairs,

        "error": "",

        "selected_tables": [],

        "anchor_count": 0,

        # This is consumed by app.py.
        "sub_results": ui_results
    }