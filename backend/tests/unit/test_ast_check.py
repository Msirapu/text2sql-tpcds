"""
Unit tests for execution/ast_check.py — the hard SELECT-only + table
allowlist security gate on the read query path.
"""
from backend.execution.ast_check import validate_sql


def test_valid_select_passes():
    is_valid, msg = validate_sql(
        "SELECT s_state FROM store WHERE s_state = 'CA'",
        allowed_tables=["store"],
    )
    assert is_valid is True
    assert msg == "OK"


def test_blocks_drop():
    is_valid, msg = validate_sql("DROP TABLE store", allowed_tables=["store"])
    assert is_valid is False
    assert "DROP" in msg.upper() or "only select" in msg.lower()


def test_blocks_delete():
    is_valid, _ = validate_sql("DELETE FROM store WHERE s_state = 'CA'", allowed_tables=["store"])
    assert is_valid is False


def test_blocks_insert():
    is_valid, _ = validate_sql("INSERT INTO store (s_state) VALUES ('CA')", allowed_tables=["store"])
    assert is_valid is False


def test_blocks_update():
    is_valid, _ = validate_sql("UPDATE store SET s_state = 'CA'", allowed_tables=["store"])
    assert is_valid is False


def test_union_of_selects_allowed():
    is_valid, _ = validate_sql(
        "SELECT s_state FROM store UNION SELECT s_state FROM store",
        allowed_tables=["store"],
    )
    assert is_valid is True


def test_rejects_table_not_in_allowlist():
    is_valid, msg = validate_sql(
        "SELECT * FROM customer",
        allowed_tables=["store"],
    )
    assert is_valid is False
    assert "customer" in msg.lower()


def test_allows_join_across_allowed_tables():
    is_valid, _ = validate_sql(
        "SELECT ss.ss_net_paid FROM store_sales ss JOIN store s ON ss.ss_store_sk = s.s_store_sk",
        allowed_tables=["store_sales", "store"],
    )
    assert is_valid is True


def test_blocks_join_to_table_outside_allowlist():
    is_valid, msg = validate_sql(
        "SELECT ss.ss_net_paid FROM store_sales ss JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk",
        allowed_tables=["store_sales"],
    )
    assert is_valid is False
    assert "customer" in msg.lower()


def test_cte_alias_excluded_from_allowlist_check():
    # The CTE name "recent_sales" is not a real table and must not be
    # required to appear in allowed_tables.
    sql = (
        "WITH recent_sales AS (SELECT ss_net_paid FROM store_sales) "
        "SELECT * FROM recent_sales"
    )
    is_valid, msg = validate_sql(sql, allowed_tables=["store_sales"])
    assert is_valid is True, msg


def test_empty_sql_rejected():
    is_valid, _ = validate_sql("", allowed_tables=["store"])
    assert is_valid is False


def test_empty_allowlist_skips_table_check():
    # allowed_set is empty -> the "unauthorized and allowed_set" guard
    # in ast_check.py only fires when allowed_set is non-empty.
    is_valid, _ = validate_sql("SELECT * FROM store", allowed_tables=[])
    assert is_valid is True
