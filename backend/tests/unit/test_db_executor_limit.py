"""
Unit tests for execution/db_executor.py's _add_limit_if_missing() —
appends LIMIT max_rows + 1 (not max_rows) so callers can detect
truncation by checking for the extra row, without a separate COUNT(*).
"""
from backend.execution.db_executor import _add_limit_if_missing


def test_adds_limit_plus_one_when_missing():
    sql = _add_limit_if_missing("SELECT * FROM store_sales", max_rows=200)
    assert sql == "SELECT * FROM store_sales LIMIT 201"


def test_leaves_existing_limit_untouched():
    sql = _add_limit_if_missing("SELECT * FROM store_sales LIMIT 10", max_rows=200)
    assert sql == "SELECT * FROM store_sales LIMIT 10"


def test_non_select_untouched():
    sql = _add_limit_if_missing("WITH x AS (SELECT 1) SELECT * FROM x", max_rows=5)
    # Doesn't start with SELECT -> untouched by design (CTEs start with WITH).
    assert "LIMIT" not in sql


def test_case_insensitive_limit_detection():
    sql = _add_limit_if_missing("select * from store_sales limit 10", max_rows=200)
    assert sql == "select * from store_sales limit 10"


def test_max_rows_zero_still_appends_one():
    sql = _add_limit_if_missing("SELECT 1", max_rows=0)
    assert sql == "SELECT 1 LIMIT 1"
