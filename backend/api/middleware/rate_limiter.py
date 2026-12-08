"""
Rate Limiter Middleware
=======================
Redis-backed rate limiting per user (by Entra ID user_id).

DISABLED BY DEFAULT — set RATE_LIMIT_ENABLED=true to activate.
No redeployment needed — just change the environment variable.

Two limits enforced simultaneously:
  - Per minute: prevents burst abuse
  - Per day: prevents sustained high usage

Uses Redis sliding window counters with TTL.
"""

import logging

from backend.config.settings import get_settings
from backend.memory.cache import get_redis_client
from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)


async def rate_limit_middleware(request: Request, call_next):
    """
    FastAPI middleware for rate limiting.
    Skips rate limiting for health checks and admin endpoints.
    """
    settings = await get_settings()

    # ── TOGGLE: Enable/disable without redeployment ───────────
    if not settings.rate_limit_enabled:
        return await call_next(request)

    # ── Skip rate limiting for health checks ──────────────────
    if request.url.path in ("/health", "/docs", "/openapi.json"):
        return await call_next(request)

    # ── Get user identity ─────────────────────────────────────
    user_id = (
        request.headers.get("X-User-ID") or          # Set by auth middleware
        request.client.host or                         # Fallback to IP
        "anonymous"
    )

    # ── Check rate limits ─────────────────────────────────────
    redis = await get_redis_client(settings)
    if redis is None:
        # If Redis is down, skip rate limiting gracefully
        logger.warning("Redis unavailable — rate limiting disabled")
        return await call_next(request)

    try:
        import time
        now = int(time.time())

        # Per-minute limit
        minute_key = f"rate:minute:{user_id}:{now // 60}"
        minute_count = await redis.incr(minute_key)
        if minute_count == 1:
            await redis.expire(minute_key, 60)

        if minute_count > settings.rate_limit_requests_per_minute:
            logger.warning(f"Rate limit exceeded (per minute) for user: {user_id}")
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Rate limit exceeded. Maximum {settings.rate_limit_requests_per_minute} "
                    f"requests per minute. Please wait before trying again."
                )
            )

        # Per-day limit
        day_key = f"rate:day:{user_id}:{now // 86400}"
        day_count = await redis.incr(day_key)
        if day_count == 1:
            await redis.expire(day_key, 86400)

        if day_count > settings.rate_limit_requests_per_day:
            logger.warning(f"Rate limit exceeded (per day) for user: {user_id}")
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Daily rate limit exceeded. Maximum {settings.rate_limit_requests_per_day} "
                    f"requests per day."
                )
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Rate limiter error: {e} — allowing request")

    return await call_next(request)
