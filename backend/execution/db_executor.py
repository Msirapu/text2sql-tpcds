"""
PostgreSQL Query Executor
==========================
Executes validated SQL against TPC-DS PostgreSQL database.
Uses connection pooling for efficiency with concurrent users.

Returns results as list of dicts (column_name → value).
Enforces row limit to prevent accidentally returning millions of rows.
"""

import logging
import time
from typing import List, Dict, Any, Tuple, Optional
import asyncpg

logger = logging.getLogger(__name__)

# Module-level connection pool
_pool: Optional[asyncpg.Pool] = None


async def get_connection_pool(settings) -> Optional[asyncpg.Pool]:
    """Get or create PostgreSQL connection pool"""
    global _pool

    if _pool is not None:
        return _pool

    try:
        _pool = await asyncpg.create_pool(
            host=settings.postgres_host,
            port=settings.postgres_port,
            database=settings.postgres_db,
            user=settings.postgres_user,
            password=settings.postgres_password,
            min_size=2,
            max_size=10,
            command_timeout=60  # 60s query timeout
        )
        logger.info(
            f"PostgreSQL pool created: "
            f"{settings.postgres_host}:{settings.postgres_port}/{settings.postgres_db}"
        )
        return _pool
    except Exception as e:
        logger.error(f"PostgreSQL connection pool creation failed: {e}")
        return None


async def execute_query(
    sql: str,
    settings,
    max_rows: int = 1000
) -> Tuple[List[Dict[str, Any]], str, float]:
    """
    Execute SQL against PostgreSQL.
    Returns (rows, error_message, execution_time_ms)

    rows: list of dicts, empty on error
    error_message: empty string on success
    execution_time_ms: wall clock time for the query
    """
    pool = await get_connection_pool(settings)
    if not pool:
        return [], "Database connection unavailable", 0.0

    start = time.time()

    try:
        async with pool.acquire() as conn:
            # Add LIMIT if not present to prevent runaway queries
            limited_sql = _add_limit_if_missing(sql, max_rows)

            records = await conn.fetch(limited_sql)
            execution_time = (time.time() - start) * 1000

            # Convert asyncpg Record objects to plain dicts
            rows = [dict(record) for record in records]

            logger.info(
                f"Query executed: {len(rows)} rows in {execution_time:.0f}ms"
            )
            return rows, "", execution_time

    except asyncpg.PostgresSyntaxError as e:
        error_msg = f"SYNTAX_ERROR: {str(e)}"
        logger.warning(f"PostgreSQL syntax error: {error_msg}")
        return [], error_msg, (time.time() - start) * 1000

    except asyncpg.UndefinedTableError as e:
        error_msg = f"UNDEFINED_TABLE: {str(e)}"
        logger.warning(f"PostgreSQL undefined table: {error_msg}")
        return [], error_msg, (time.time() - start) * 1000

    except asyncpg.UndefinedColumnError as e:
        error_msg = f"UNDEFINED_COLUMN: {str(e)}"
        logger.warning(f"PostgreSQL undefined column: {error_msg}")
        return [], error_msg, (time.time() - start) * 1000

    except asyncpg.TooManyConnectionsError as e:
        error_msg = f"CONNECTION_LIMIT: {str(e)}"
        logger.error(f"PostgreSQL connection limit: {error_msg}")
        return [], error_msg, (time.time() - start) * 1000

    except Exception as e:
        error_msg = f"EXECUTION_ERROR: {str(e)}"
        logger.error(f"PostgreSQL execution error: {error_msg}")
        return [], error_msg, (time.time() - start) * 1000


def _add_limit_if_missing(sql: str, max_rows: int) -> str:
    """Add LIMIT clause if not present in SELECT query"""
    sql_upper = sql.upper().strip()
    # Only add LIMIT if it's a SELECT and no LIMIT exists
    if sql_upper.startswith("SELECT") and "LIMIT" not in sql_upper:
        return f"{sql} LIMIT {max_rows}"
    return sql


async def test_connection(settings) -> Tuple[bool, str]:
    """Test database connectivity — used by health check endpoint"""
    try:
        pool = await get_connection_pool(settings)
        if not pool:
            return False, "Connection pool unavailable"

        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return True, "OK"
    except Exception as e:
        return False, str(e)
