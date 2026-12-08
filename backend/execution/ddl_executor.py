"""
DDL Executor
============
Executes analyst DDL that has already passed backend/analyst/ddl_guard.py
against the live database. Reuses the SAME connection pool as the
read-only query path (db_executor.py::get_connection_pool) — same
database, same pool, just a different statement kind.

The pool is created with command_timeout=60 (see get_connection_pool),
which is asyncpg's own CLIENT-side timeout — right for SELECT queries,
but too short for a generated-column ADD COLUMN that rewrites a large
table under an ACCESS EXCLUSIVE lock. DDL calls pass an explicit
longer `timeout=` to asyncpg per-call instead of changing the shared
pool default for everyone (Postgres's own server-side statement_timeout
defaults to disabled here, so there's nothing to raise on that side —
asyncpg's client-side timeout is the only real constraint to override).
"""

import logging
import time
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

DDL_TIMEOUT_SECONDS = 600  # 10 minutes — generated-column backfills on large tables can be slow


async def execute_ddl(sql: str, settings) -> Tuple[bool, str]:
    """
    Executes one DDL statement inside its own transaction.
    Returns (success, error_message). Never raises.
    """
    from backend.execution.db_executor import get_connection_pool

    pool = await get_connection_pool(settings)
    if not pool:
        return False, "Database connection unavailable"

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(sql, timeout=DDL_TIMEOUT_SECONDS)
        logger.info(f"DDL executed successfully: {sql[:200]}")
        return True, ""
    except Exception as e:
        logger.error(f"DDL execution failed: {e}\nSQL: {sql[:200]}")
        return False, str(e)


async def execute_drop_with_backup(
    drop_sql: str, table_name: str, settings
) -> Tuple[bool, str, Optional[str]]:
    """
    For DROP TABLE specifically: snapshots the table's data into a
    timestamped backup table inside the SAME transaction as the drop,
    so a mistaken drop is recoverable without a full pg_dump/restore
    round trip. Returns (success, error_message, backup_table_name).
    """
    from backend.analyst.schema_sync import is_valid_table_name
    from backend.execution.db_executor import get_connection_pool

    if not is_valid_table_name(table_name):
        return False, f"Invalid table name: {table_name!r}", None

    pool = await get_connection_pool(settings)
    if not pool:
        return False, "Database connection unavailable", None

    backup_name = f"_dropped_backup_{table_name}_{int(time.time())}"

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    f'CREATE TABLE "{backup_name}" AS SELECT * FROM "{table_name}"',
                    timeout=DDL_TIMEOUT_SECONDS
                )
                await conn.execute(drop_sql, timeout=DDL_TIMEOUT_SECONDS)
        logger.info(f"DROP executed with backup: {table_name} -> {backup_name}")
        return True, "", backup_name
    except Exception as e:
        logger.error(f"DROP with backup failed: {e}\nSQL: {drop_sql[:200]}")
        return False, str(e), None
