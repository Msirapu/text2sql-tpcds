"""
GET /usage/tokens Route
========================
Returns aggregated LLM token usage (today / this week / this month /
average per query) for the Business tab's usage dashboard.

"Last query" tokens are not served here — they come free on the
QueryResponse itself (total_tokens field) so the UI doesn't need an
extra round trip for that stat.
"""

import logging

from backend.config.settings import get_settings
from backend.memory.token_usage import get_token_usage_summary
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/usage/tokens")
async def usage_tokens():
    settings = await get_settings()
    summary = await get_token_usage_summary(settings)
    return summary
