"""
AST Security Check
==================
Validates generated SQL before execution against PostgreSQL.

Two hard security checks:
  1. Statement type — only SELECT allowed, blocks all DDL/DML
  2. Table allowlist — only tables selected by Track A are permitted

CTE names (WITH clause aliases) are excluded from the table allowlist
check because they are not real database tables — they are named
subexpressions defined within the query itself. Without this exclusion,
any query using CTEs would be incorrectly blocked.

Uses sqlglot for cross-dialect SQL parsing — handles PostgreSQL
syntax edge cases reliably.
"""

import logging
from typing import Tuple, List, Set

logger = logging.getLogger(__name__)

BLOCKED_STATEMENT_TYPES = {
    "Drop", "Delete", "Update", "Insert", "Create",
    "Truncate", "Alter", "Grant", "Revoke", "Execute",
    "Call", "Merge", "Replace", "Load", "Copy"
}


def validate_sql(
    sql: str,
    allowed_tables: List[str]
) -> Tuple[bool, str]:
    """
    Validate SQL against security rules.
    Returns (is_valid, error_message)

    Checks:
      1. SQL must contain only SELECT statements
      2. All referenced real tables must be in the allowed_tables list
         (CTE names are excluded — they are not real database tables)
    """
    try:
        import sqlglot
        from sqlglot import exp

        try:
            statements = sqlglot.parse(sql, dialect="postgres")
        except Exception as e:
            return False, f"SQL parsing failed: {str(e)}"

        if not statements:
            return False, "Empty SQL — no statements found"

        allowed_set: Set[str] = {t.lower() for t in allowed_tables}

        for statement in statements:
            if statement is None:
                continue

            # ── Check 1: Statement type ───────────────────────
            statement_type = type(statement).__name__
            if statement_type not in ("Select", "Union", "Intersect", "Except"):
                logger.warning(
                    f"AST check BLOCKED: statement type={statement_type} "
                    f"in SQL: {sql[:100]}"
                )
                return (
                    False,
                    f"Only SELECT, UNION, INTERSECT, and EXCEPT statements are allowed. "
                    f"Detected: {statement_type.upper()}"
                )

            # ── Check 2: Table allowlist ──────────────────────
            # Extract CTE names first — these are locally defined
            # subexpressions, not real database tables, and must be
            # excluded from the allowlist check.
            cte_names: Set[str] = set()
            for cte in statement.find_all(exp.CTE):
                if cte.alias:
                    cte_names.add(cte.alias.lower())

            # Extract all table references in the statement
            referenced_tables: Set[str] = set()
            for table in statement.find_all(exp.Table):
                table_name = table.name.lower() if table.name else ""
                if table_name:
                    referenced_tables.add(table_name)

            # Only check real tables — remove CTE names from the set
            real_tables = referenced_tables - cte_names

            unauthorized = real_tables - allowed_set
            if unauthorized and allowed_set:
                logger.warning(
                    f"AST check BLOCKED: unauthorized tables={unauthorized} "
                    f"(CTE names excluded: {cte_names}) "
                    f"allowed={allowed_set}"
                )
                return (
                    False,
                    f"SQL references unauthorized tables: {unauthorized}. "
                    f"Allowed tables: {allowed_set}"
                )

        logger.debug(f"AST check PASSED: {len(statements)} statement(s)")
        return True, "OK"

    except ImportError:
        logger.error("sqlglot not installed — AST check skipped (SECURITY RISK)")
        return True, "sqlglot not available"
    except Exception as e:
        logger.error(f"AST check error: {e}")
        return False, f"AST validation error: {str(e)}"


def clean_sql(sql: str) -> str:
    """
    Clean SQL before execution:
    - Remove trailing semicolons
    - Strip whitespace
    - Remove SQL comments
    """
    import re
    sql = re.sub(r'--[^\n]*', '', sql)
    sql = re.sub(r'/\*.*?\*/', '', sql, flags=re.DOTALL)
    sql = sql.rstrip('; \t\n')
    sql = ' '.join(sql.split())
    return sql