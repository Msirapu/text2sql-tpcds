"""
Redis Cache Module
==================
Two separate functions:
  1. Query result cache — 5 minute TTL
     Key: SHA256(question + schema_version)
     Value: full QueryResponse JSON

  2. Session conversation history — 1 hour TTL
     Key: session:{user_id}:{session_id}
     Value: list of conversation turns (ChatGPT style)

Both use the same Redis instance, different key prefixes.
"""

import json
import hashlib
import logging
from typing import Optional, List, Dict, Any
import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

# Module-level Redis client
_redis_client: Optional[aioredis.Redis] = None


async def get_redis_client(settings) -> Optional[aioredis.Redis]:
    """Get or create Redis client"""
    global _redis_client

    if _redis_client is not None:
        try:
            await _redis_client.ping()
            return _redis_client
        except Exception:
            _redis_client = None

    try:
        _redis_client = aioredis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password or None,
            db=settings.redis_db,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5
        )
        await _redis_client.ping()
        logger.info(f"Redis connected at {settings.redis_host}:{settings.redis_port}")
        return _redis_client
    except Exception as e:
        logger.warning(f"Redis connection failed: {e} — caching disabled")
        return None


def make_cache_key(question: str, schema_version: str = "v1") -> str:
    """Generate deterministic cache key from question"""
    content = f"{question.lower().strip()}:{schema_version}"
    return f"query:{hashlib.sha256(content.encode()).hexdigest()[:16]}"


async def get_cached_result(
    question: str,
    settings,
    schema_version: str = "v1"
) -> Optional[Dict]:
    """Get cached query result. Returns None on miss or Redis unavailability."""
    redis = await get_redis_client(settings)
    if not redis:
        return None

    try:
        key = make_cache_key(question, schema_version)
        cached = await redis.get(key)
        if cached:
            logger.info(f"Cache HIT for key: {key[:20]}...")
            return json.loads(cached)
        logger.debug(f"Cache MISS for key: {key[:20]}...")
        return None
    except Exception as e:
        logger.warning(f"Cache get failed: {e}")
        return None


async def set_cached_result(
    question: str,
    result: Dict,
    settings,
    schema_version: str = "v1"
) -> bool:
    """Cache a query result with TTL. Returns True on success."""
    redis = await get_redis_client(settings)
    if not redis:
        return False

    try:
        key = make_cache_key(question, schema_version)
        await redis.setex(
            key,
            settings.cache_ttl_seconds,
            json.dumps(result, default=str)
        )
        logger.debug(f"Cached result for key: {key[:20]}... TTL={settings.cache_ttl_seconds}s")
        return True
    except Exception as e:
        logger.warning(f"Cache set failed: {e}")
        return False


async def clear_cache(settings, pattern: Optional[str] = None) -> int:
    """Clear cached query results. Returns number of keys deleted."""
    redis = await get_redis_client(settings)
    if not redis:
        return 0

    try:
        search_pattern = pattern or "query:*"
        keys = await redis.keys(search_pattern)
        if keys:
            deleted = await redis.delete(*keys)
            logger.info(f"Cleared {deleted} cache keys matching '{search_pattern}'")
            return deleted
        return 0
    except Exception as e:
        logger.warning(f"Cache clear failed: {e}")
        return 0
