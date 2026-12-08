"""
Unit tests for pipeline/merger.py — deterministic (no-LLM) packaging
of PARALLEL_MERGE sub-results. Rows must never be flattened together,
and the truncated flag must survive the merge per sub-result.
"""
import pytest
from backend.pipeline.merger import merge_results


@pytest.mark.asyncio
async def test_keeps_sub_results_separate_not_flattened():
    sub_results = {
        1: {"rows": [{"total_store_revenue": 100}], "row_count": 1, "sql": "SELECT 1", "repair_attempts": 0},
        2: {"rows": [{"total_web_revenue": 200}], "row_count": 1, "sql": "SELECT 2", "repair_attempts": 0},
    }
    result = await merge_results("q1) x q2) y", sub_results)

    assert result["rows"] == []  # top-level rows intentionally empty
    assert result["row_count"] == 2
    assert len(result["sub_results"]) == 2
    assert result["sub_results"][0]["rows"] == [{"total_store_revenue": 100}]
    assert result["sub_results"][1]["rows"] == [{"total_web_revenue": 200}]


@pytest.mark.asyncio
async def test_sub_results_ordered_by_id():
    sub_results = {
        2: {"rows": [], "row_count": 0, "sql": "", "repair_attempts": 0},
        1: {"rows": [], "row_count": 0, "sql": "", "repair_attempts": 0},
    }
    result = await merge_results("q", sub_results)
    ids = [sr["id"] for sr in result["sub_results"]]
    assert ids == [1, 2]


@pytest.mark.asyncio
async def test_truncated_flag_carried_through_per_sub_result():
    sub_results = {
        1: {"rows": [{"a": 1}] * 5, "row_count": 5, "sql": "SELECT a", "repair_attempts": 0, "truncated": True},
        2: {"rows": [{"b": 1}], "row_count": 1, "sql": "SELECT b", "repair_attempts": 0, "truncated": False},
    }
    result = await merge_results("q", sub_results)
    assert result["sub_results"][0]["truncated"] is True
    assert result["sub_results"][1]["truncated"] is False


@pytest.mark.asyncio
async def test_missing_truncated_field_defaults_false():
    sub_results = {1: {"rows": [], "row_count": 0, "sql": "", "repair_attempts": 0}}
    result = await merge_results("q", sub_results)
    assert result["sub_results"][0]["truncated"] is False


@pytest.mark.asyncio
async def test_empty_sub_results_returns_error_shape():
    result = await merge_results("q", {})
    assert result["sub_results"] == []
    assert result["row_count"] == 0
    assert result["error"]


@pytest.mark.asyncio
async def test_repair_attempts_summed_across_sub_results():
    sub_results = {
        1: {"rows": [], "row_count": 0, "sql": "", "repair_attempts": 2},
        2: {"rows": [], "row_count": 0, "sql": "", "repair_attempts": 3},
    }
    result = await merge_results("q", sub_results)
    assert result["repair_attempts"] == 5


@pytest.mark.asyncio
async def test_combined_sql_includes_both_sub_question_queries():
    sub_results = {
        1: {"rows": [], "row_count": 0, "sql": "SELECT 1", "repair_attempts": 0},
        2: {"rows": [], "row_count": 0, "sql": "SELECT 2", "repair_attempts": 0},
    }
    result = await merge_results("q", sub_results)
    assert "SELECT 1" in result["sql"]
    assert "SELECT 2" in result["sql"]
