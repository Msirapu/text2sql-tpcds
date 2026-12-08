"""
GET /health Route
=================
Health check endpoint — verifies all dependent services.

Used by:
  - Azure Web App health probe (must return 200 to keep app running)
  - Docker healthcheck in docker-compose.yml
  - Monitoring dashboards
  - GitHub Actions deployment verification

Returns status of: PostgreSQL, Qdrant, Redis, Langfuse, Cosmos DB
"""

import logging

from backend.api.models.response import HealthResponse
from backend.config.settings import get_settings
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health", response_model=HealthResponse)
async def health():
    """
    Health check — tests connectivity to all dependent services.
    Returns 200 if backend is operational (even if some services degraded).
    """
    settings = await get_settings()
    service_statuses = {}

    # ── PostgreSQL ────────────────────────────────────────────
    try:
        from backend.execution.db_executor import test_connection
        ok, msg = await test_connection(settings)
        service_statuses["postgresql"] = "healthy" if ok else f"unhealthy: {msg}"
    except Exception as e:
        service_statuses["postgresql"] = f"error: {str(e)}"

    # ── Redis ─────────────────────────────────────────────────
    try:
        from backend.memory.cache import get_redis_client
        redis = await get_redis_client(settings)
        if redis:
            await redis.ping()
            service_statuses["redis"] = "healthy"
        else:
            service_statuses["redis"] = "unhealthy: connection failed"
    except Exception as e:
        service_statuses["redis"] = f"error: {str(e)}"

    # ── Qdrant ────────────────────────────────────────────────
    try:
        from qdrant_client import QdrantClient
        client = QdrantClient(
            host=settings.qdrant_host,
            port=settings.qdrant_port,
            api_key=settings.qdrant_api_key or None,
            timeout=3
        )
        collections = client.get_collections()
        collection_names = [c.name for c in collections.collections]
        qdrant_has_collection = settings.qdrant_collection in collection_names
        service_statuses["qdrant"] = (
            "healthy" if qdrant_has_collection
            else f"healthy (collection '{settings.qdrant_collection}' not yet created)"
        )
    except Exception as e:
        service_statuses["qdrant"] = f"error: {str(e)}"

    # ── Langfuse ─────────────────────────────────────────────
    try:
        from backend.observability.langfuse_client import get_langfuse_client
        lf = get_langfuse_client()
        service_statuses["langfuse"] = "healthy" if lf else "not initialized"
    except Exception as e:
        service_statuses["langfuse"] = f"error: {str(e)}"

    # ── Cosmos DB ─────────────────────────────────────────────
    try:
        from azure.cosmos import CosmosClient
        client = CosmosClient(
            url=settings.cosmos_endpoint,
            credential=settings.cosmos_key
        )
        db = client.get_database_client(settings.cosmos_database)
        db.read()
        service_statuses["cosmos_db"] = "healthy"
    except Exception as e:
        if "local" in settings.environment:
            service_statuses["cosmos_db"] = "skipped (local environment)"
        else:
            service_statuses["cosmos_db"] = f"error: {str(e)}"

    logger.info(f"Health check: {service_statuses}")

    return HealthResponse(
        status="healthy",
        environment=settings.environment,
        version=settings.app_version,
        services=service_statuses
    )
