"""
DDL Security Guard
===================
Validates analyst-generated DDL before it is ever executed against
the live database.

Deliberately NOT a reuse of execution/ast_check.py — that file is
intentionally SELECT-only and iterates over every statement it is
given, validating each independently. DDL is different and more
dangerous: this guard requires EXACTLY ONE statement (rejecting
"CREATE TABLE ...; DROP TABLE users;" outright, rather than
validating each half separately and letting both through), and
allowlists only the specific DDL shapes the Analyst flow needs.

Two hard rules:
  1. Exactly one statement — no statement stacking.
  2. Only CREATE TABLE, CREATE VIEW, ALTER TABLE ADD/DROP COLUMN,
     DROP TABLE, DROP VIEW are allowed. CASCADE is never allowed.
     Nothing touching roles, permissions, extensions, or other
     databases is ever allowed.

GENERATED ALWAYS AS (expr) STORED columns get special handling:
sqlglot's postgres dialect cannot parse the trailing STORED keyword
(it collides with Hive-style "STORED AS <format>" table properties
and raises a ParseError before the statement can even be inspected).
Verified directly against the pinned sqlglot version. So a generated-
column ALTER is matched structurally with a regex first, then only
the expression inside the parentheses — which parses fine on its own
— is handed to sqlglot to check it contains no subqueries, no
aggregate/window functions, and no cross-table column references.
"""

import logging
import re
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

ALLOWED_CREATE_KINDS = {"TABLE", "VIEW"}

GENERATED_COLUMN_PATTERN = re.compile(
    r'^ALTER\s+TABLE\s+(?P<table>\w+)\s+ADD\s+COLUMN\s+(?P<column>\w+)\s+'
    r'(?P<type>[A-Za-z][\w\s\(\),]*?)\s+GENERATED\s+ALWAYS\s+AS\s*\((?P<expr>.*)\)\s*STORED\s*$',
    re.IGNORECASE | re.DOTALL
)


def validate_ddl(sql: str, allowed_tables: Optional[List[str]] = None) -> Tuple[bool, str]:
    """
    Validate a single DDL statement.
    Returns (is_valid, error_message).

    allowed_tables: for ALTER/DROP, restrict to tables already known
    to the analyst flow (e.g. tables the diagram/preview referenced).
    None means no restriction (used for CREATE TABLE, where the
    table doesn't exist yet).
    """
    stripped = (sql or "").strip()
    if not stripped:
        return False, "Empty DDL — no statement found"

    if "GENERATED" in stripped.upper() and "ALTER" in stripped.upper():
        return _validate_generated_column_alter(stripped, allowed_tables)

    try:
        import sqlglot

        try:
            statements = [s for s in sqlglot.parse(stripped, dialect="postgres") if s is not None]
        except Exception as e:
            return False, f"DDL parsing failed: {str(e)}"

        if not statements:
            return False, "Empty DDL — no statement found"

        if len(statements) != 1:
            logger.warning(
                f"DDL guard BLOCKED: multi-statement submission "
                f"({len(statements)} statements) in: {stripped[:200]}"
            )
            return False, (
                "Only a single DDL statement is allowed per operation. "
                "Multiple statements in one submission are rejected."
            )

        statement = statements[0]
        statement_type = type(statement).__name__

        if statement_type == "Create":
            return _validate_create(statement, stripped)
        if statement_type == "Alter":
            return _validate_alter(statement, stripped, allowed_tables)
        if statement_type == "Drop":
            return _validate_drop(statement, stripped, allowed_tables)

        logger.warning(f"DDL guard BLOCKED: statement type={statement_type} in: {stripped[:200]}")
        return False, (
            f"Only CREATE TABLE, CREATE VIEW, ALTER TABLE, and DROP statements "
            f"are allowed. Detected: {statement_type.upper()}"
        )

    except ImportError:
        logger.error("sqlglot not installed — DDL guard cannot validate (SECURITY RISK)")
        return False, "DDL validation unavailable — refusing to execute unvalidated DDL"
    except Exception as e:
        logger.error(f"DDL guard error: {e}")
        return False, f"DDL validation error: {str(e)}"


def _validate_generated_column_alter(
    sql: str, allowed_tables: Optional[List[str]]
) -> Tuple[bool, str]:
    import sqlglot
    from sqlglot import exp

    match = GENERATED_COLUMN_PATTERN.match(sql)
    if not match:
        logger.warning(f"DDL guard BLOCKED: unrecognized GENERATED column shape: {sql[:200]}")
        return False, (
            "Only a single ADD COLUMN ... GENERATED ALWAYS AS (expression) STORED "
            "is supported for computed columns."
        )

    table_name = match.group("table").lower()
    expr_text = match.group("expr")

    if allowed_tables is not None and table_name not in {t.lower() for t in allowed_tables}:
        return False, f"ALTER TABLE on unrecognized table: {table_name}"

    try:
        expr_ast = sqlglot.parse_one(expr_text, dialect="postgres")
    except Exception as e:
        return False, f"Generated column expression failed to parse: {str(e)}"

    if expr_ast.find(exp.Subquery) is not None or expr_ast.find(exp.Select) is not None:
        return False, (
            "Generated column expressions cannot contain subqueries — "
            "Postgres doesn't support this and it would also break the "
            "single-table guarantee this guard enforces."
        )

    if expr_ast.find(exp.AggFunc) is not None:
        return False, (
            "Generated column expressions cannot use aggregate functions "
            "(SUM, COUNT, AVG, etc). An aggregated value needs a VIEW, not "
            "a row-level column — ask to create it as a view instead."
        )

    if expr_ast.find(exp.Window) is not None:
        return False, "Generated column expressions cannot use window functions."

    for col in expr_ast.find_all(exp.Column):
        col_table = (col.table or "").lower()
        if col_table and col_table != table_name:
            logger.warning(
                f"DDL guard BLOCKED: generated column references other table "
                f"'{col_table}' in: {sql[:200]}"
            )
            return False, (
                f"Generated column expressions can only reference columns of "
                f"the same table ({table_name}), not {col_table}."
            )

    return True, "OK"


def _validate_create(statement, sql: str) -> Tuple[bool, str]:
    from sqlglot import exp

    kind = (statement.args.get("kind") or "").upper()
    if kind not in ALLOWED_CREATE_KINDS:
        logger.warning(f"DDL guard BLOCKED: CREATE kind={kind} in: {sql[:200]}")
        return False, f"CREATE {kind} is not allowed. Only CREATE TABLE and CREATE VIEW are permitted."

    if kind == "VIEW" and statement.find(exp.Select) is None:
        return False, "CREATE VIEW must be defined by a SELECT statement."

    return True, "OK"


def _validate_alter(statement, sql: str, allowed_tables: Optional[List[str]]) -> Tuple[bool, str]:
    actions = statement.args.get("actions") or []
    if not actions:
        return False, "ALTER TABLE with no recognized action."

    for action in actions:
        action_type = type(action).__name__
        if action_type not in ("ColumnDef", "Drop"):
            logger.warning(
                f"DDL guard BLOCKED: ALTER action={action_type} in: {sql[:200]}"
            )
            return False, (
                f"Only ADD COLUMN and DROP COLUMN are allowed in ALTER TABLE. "
                f"Detected action: {action_type}"
            )

    from sqlglot import exp
    table = statement.find(exp.Table)
    if allowed_tables is not None and table is not None:
        table_name = (table.name or "").lower()
        if table_name not in {t.lower() for t in allowed_tables}:
            return False, f"ALTER TABLE on unrecognized table: {table_name}"

    return True, "OK"


def _validate_drop(statement, sql: str, allowed_tables: Optional[List[str]]) -> Tuple[bool, str]:
    from sqlglot import exp

    kind = (statement.args.get("kind") or "").upper()
    if kind not in ("TABLE", "VIEW"):
        logger.warning(f"DDL guard BLOCKED: DROP kind={kind} in: {sql[:200]}")
        return False, f"DROP {kind} is not allowed. Only DROP TABLE and DROP VIEW are permitted."

    if statement.args.get("cascade"):
        logger.warning(f"DDL guard BLOCKED: CASCADE drop attempted: {sql[:200]}")
        return False, "DROP ... CASCADE is never allowed — dependent objects must be handled explicitly."

    table = statement.find(exp.Table)
    if allowed_tables is not None and table is not None:
        table_name = (table.name or "").lower()
        if table_name not in {t.lower() for t in allowed_tables}:
            return False, f"DROP on unrecognized table: {table_name}"

    return True, "OK"
