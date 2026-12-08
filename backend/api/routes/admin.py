"""
History and Admin Routes
========================

GET /history/{session_id}
  Returns the full conversation history for a session.
  Used by the Streamlit UI to restore conversation on page reload.

POST /admin/cache/clear
  Clears the Redis query cache.
  Useful after schema updates to force fresh SQL generation.

POST /admin/prompts/reload
  Forces prompt cache invalidation so next request fetches
  fresh prompts from Langfuse.
  Useful after updating prompts in Langfuse UI.

POST /admin/schema/reload
  Forces schema cache invalidation so next request fetches
  fresh schema from Cosmos DB.
"""

import logging

from backend.api.models.request import AdminCacheRequest, AdminPromptsRequest
from backend.api.models.response import AdminResponse
from backend.config.settings import get_settings
from fastapi import APIRouter, HTTPException, Request

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/history/{session_id}")
async def get_history(session_id: str, request: Request):
    """
    Get full conversation history for a session.
    Used by Streamlit UI to restore conversation on page reload.
    """
    settings = await get_settings()

    # Extract user ID from Entra ID headers
    from backend.api.routes.query import extract_entra_identity
    user_id, _ = extract_entra_identity(request)

    from backend.memory.session import get_conversation_history
    history = await get_conversation_history(user_id, session_id, settings)

    return {
        "session_id": session_id,
        "user_id": user_id,
        "turn_count": len(history) // 2,
        "history": history
    }


@router.post("/admin/cache/clear", response_model=AdminResponse)
async def clear_cache(body: AdminCacheRequest):
    """Clear the Redis query result cache"""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true")

    settings = await get_settings()

    from backend.memory.cache import clear_cache
    deleted = await clear_cache(settings, pattern=body.pattern)

    logger.info(f"Admin: cache cleared, {deleted} keys deleted")
    return AdminResponse(
        success=True,
        message=f"Cache cleared: {deleted} keys deleted",
        details={"keys_deleted": deleted}
    )


@router.post("/admin/prompts/reload", response_model=AdminResponse)
async def reload_prompts(body: AdminPromptsRequest):
    """Force reload all prompts from Langfuse on next request"""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true")

    from backend.prompts.manager import _prompt_cache
    _prompt_cache.clear()

    logger.info("Admin: prompt cache cleared — next request will fetch from Langfuse")
    return AdminResponse(
        success=True,
        message="Prompt cache cleared. Next request will fetch fresh prompts from Langfuse."
    )


@router.post("/admin/schema/reload", response_model=AdminResponse)
async def reload_schema(body: AdminPromptsRequest):
    """Force reload schema from Cosmos DB on next request"""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true")

    from backend.retrieval.track_a import invalidate_schema_cache
    invalidate_schema_cache()

    logger.info("Admin: schema cache cleared — next request will fetch from Cosmos DB")
    return AdminResponse(
        success=True,
        message="Schema cache cleared. Next request will fetch fresh schema from Cosmos DB."
    )


@router.post("/admin/settings/reload", response_model=AdminResponse)
async def reload_settings(body: AdminPromptsRequest):
    """Force reload settings from Key Vault on next request"""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true")

    from backend.config.settings import invalidate_settings_cache
    invalidate_settings_cache()

    logger.info("Admin: settings cache cleared — next request will fetch from Key Vault")
    return AdminResponse(
        success=True,
        message="Settings cache cleared. Next request will fetch from Key Vault."
    )
