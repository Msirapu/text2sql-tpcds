"""
Token Usage Tracking
====================
Persists per-query LLM token usage into Redis with calendar-boundary
keys (daily/weekly/monthly) so the Business tab can show intuitive
usage stats: last query, today, this week, this month, average.

Uses the same Redis client as memory/cache.py. Best-effort only —
never blocks or fails a query response if Redis is unavailable.

TTLs are set with EXPIRE ... NX (only applied if the key has no TTL
yet) so incrementing a counter mid-period never resets its expiry.
"""

import logging
from datetime import date
from typing import Dict, Optional

from backend.memory.cache import get_redis_client

logger = logging.getLogger(__name__)

DAILY_TTL_SECONDS = 2 * 24 * 3600      # 2 days — covers "yesterday" lookups
WEEKLY_TTL_SECONDS = 9 * 24 * 3600     # 9 days
MONTHLY_TTL_SECONDS = 35 * 24 * 3600   # 35 days


def _period_keys(today: Optional[date] = None) -> Dict[str, str]:
    d = today or date.today()
    iso_year, iso_week, _ = d.isocalendar()
    return {
        "daily": f"token:daily:{d.isoformat()}",
        "weekly": f"token:weekly:{iso_year}-W{iso_week:02d}",
        "monthly": f"token:monthly:{d.strftime('%Y-%m')}",
    }


async def record_query_tokens(input_tokens: int, output_tokens: int, settings) -> None:
    """Record one query's token usage into daily/weekly/monthly counters."""
    total_tokens = input_tokens + output_tokens
    if total_tokens <= 0:
        return

    redis = await get_redis_client(settings)
    if not redis:
        return

    try:
        keys = _period_keys()
        ttls = {
            "daily": DAILY_TTL_SECONDS,
            "weekly": WEEKLY_TTL_SECONDS,
            "monthly": MONTHLY_TTL_SECONDS,
        }
        pipe = redis.pipeline()
        for period, key in keys.items():
            pipe.hincrby(key, "input", input_tokens)
            pipe.hincrby(key, "output", output_tokens)
            pipe.hincrby(key, "total", total_tokens)
            pipe.hincrby(key, "queries", 1)
            pipe.expire(key, ttls[period], nx=True)
        await pipe.execute()
    except Exception as e:
        logger.warning(f"Token usage recording failed: {e}")


async def _read_period(redis, key: str) -> Dict[str, int]:
    try:
        raw = await redis.hgetall(key)
    except Exception as e:
        logger.warning(f"Token usage read failed for {key}: {e}")
        raw = None

    if not raw:
        return {"input": 0, "output": 0, "total": 0, "queries": 0}

    return {
        "input": int(raw.get("input", 0)),
        "output": int(raw.get("output", 0)),
        "total": int(raw.get("total", 0)),
        "queries": int(raw.get("queries", 0)),
    }


async def get_token_usage_summary(settings) -> Dict[str, int]:
    """
    Returns {today, this_week, this_month, avg_per_query} in tokens.
    Returns zeros gracefully if Redis is unavailable — never raises.
    """
    redis = await get_redis_client(settings)
    if not redis:
        return {"today": 0, "this_week": 0, "this_month": 0, "avg_per_query": 0}

    keys = _period_keys()
    daily = await _read_period(redis, keys["daily"])
    weekly = await _read_period(redis, keys["weekly"])
    monthly = await _read_period(redis, keys["monthly"])

    avg_per_query = (
        monthly["total"] // monthly["queries"] if monthly["queries"] > 0 else 0
    )

    return {
        "today": daily["total"],
        "this_week": weekly["total"],
        "this_month": monthly["total"],
        "avg_per_query": avg_per_query,
    }
