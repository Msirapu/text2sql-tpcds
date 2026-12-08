"""
Unit tests for analyst/ddl_guard.py — the stricter, separate DDL
validator (allowlist, single-statement rule, GENERATED ALWAYS handling).
"""
from backend.analyst.ddl_guard import validate_ddl


def test_create_table_allowed():
    is_valid, msg = validate_ddl("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, status VARCHAR)")
    assert is_valid is True, msg


def test_create_view_requires_select():
    is_valid, msg = validate_ddl("CREATE VIEW bad_view (x INTEGER)")
    assert is_valid is False


def test_create_view_with_select_allowed():
    is_valid, msg = validate_ddl(
        "CREATE VIEW store_revenue AS SELECT s_state, SUM(ss_net_paid) FROM store_sales "
        "JOIN store ON ss_store_sk = s_store_sk GROUP BY s_state"
    )
    assert is_valid is True, msg


def test_rejects_statement_stacking():
    is_valid, msg = validate_ddl("CREATE TABLE orders (id INTEGER); DROP TABLE customer;")
    assert is_valid is False
    assert "single" in msg.lower() or "one" in msg.lower()


def test_rejects_drop_cascade():
    is_valid, msg = validate_ddl("DROP TABLE orders CASCADE")
    assert is_valid is False
    assert "cascade" in msg.lower()


def test_drop_table_allowed_when_no_restriction():
    is_valid, msg = validate_ddl("DROP TABLE orders")
    assert is_valid is True, msg


def test_drop_restricted_to_allowed_tables():
    is_valid, msg = validate_ddl("DROP TABLE customer", allowed_tables=["orders"])
    assert is_valid is False
    assert "customer" in msg.lower()


def test_rejects_alter_with_disallowed_action():
    # RENAME is not in the ADD/DROP COLUMN allowlist.
    is_valid, msg = validate_ddl("ALTER TABLE orders RENAME TO purchase_orders")
    assert is_valid is False


def test_alter_add_column_allowed():
    is_valid, msg = validate_ddl("ALTER TABLE orders ADD COLUMN notes VARCHAR")
    assert is_valid is True, msg


def test_alter_drop_column_allowed():
    is_valid, msg = validate_ddl("ALTER TABLE orders DROP COLUMN notes")
    assert is_valid is True, msg


def test_rejects_grant():
    is_valid, msg = validate_ddl("GRANT ALL ON orders TO some_role")
    assert is_valid is False


def test_generated_column_simple_expression_allowed():
    sql = (
        "ALTER TABLE orders ADD COLUMN days_open INTEGER "
        "GENERATED ALWAYS AS (placed_on - CURRENT_DATE) STORED"
    )
    is_valid, msg = validate_ddl(sql)
    assert is_valid is True, msg


def test_generated_column_with_aggregate_rejected():
    sql = (
        "ALTER TABLE orders ADD COLUMN total INTEGER "
        "GENERATED ALWAYS AS (SUM(order_amount)) STORED"
    )
    is_valid, msg = validate_ddl(sql)
    assert is_valid is False
    assert "aggregate" in msg.lower()


def test_generated_column_with_subquery_rejected():
    sql = (
        "ALTER TABLE orders ADD COLUMN flag INTEGER "
        "GENERATED ALWAYS AS ((SELECT 1)) STORED"
    )
    is_valid, msg = validate_ddl(sql)
    assert is_valid is False
    assert "subquer" in msg.lower()


def test_generated_column_cross_table_reference_rejected():
    sql = (
        "ALTER TABLE orders ADD COLUMN customer_name VARCHAR "
        "GENERATED ALWAYS AS (customer.c_first_name) STORED"
    )
    is_valid, msg = validate_ddl(sql)
    assert is_valid is False
    assert "same table" in msg.lower()


def test_empty_ddl_rejected():
    is_valid, _ = validate_ddl("")
    assert is_valid is False
