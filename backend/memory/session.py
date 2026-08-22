"""
Session Memory Module
=====================
Stores conversation history in Redis — exactly like ChatGPT/Claude.

Each session is a list of turns:
  [
    {"role": "user", "content": "Total store revenue 2001?", "turn_id": "t1"},
    {"role": "assistant", "content": "...", "sql": "SELECT...", "rows": [...], "turn_id": "t1"},
    {"role": "user", "content": "That seems too high", "turn_id": "t2"},
    {"role": "assistant", "content": "You're right, after excluding returns...", "sql": "...", "turn_id": "t2"}
  ]

The planner reads this full history to:
  - Resolve references ("those customers", "that revenue")
  - Understand corrections ("that seems wrong")
  - Build on previous results for follow-up questions

Session key: session:{user_id}:{session_id}
TTL: 1 hour of inactivity (refreshed on each turn)
"""

import json
import uuid
import logging
from typing import Optional, List, Dict, Any
from backend.memory.cache import get_redis_client

logger = logging.getLogger(__name__)


def make_session_key(user_id: str, session_id: str) -> str:
    return f"session:{user_id}:{session_id}"


async def get_conversation_history(
    user_id: str,
    session_id: str,
    settings,
    max_turns: Optional[int] = None
) -> List[Dict]:
    """
    Get conversation history for a session.
    Returns empty list if no history or Redis unavailable.
    """
    redis = await get_redis_client(settings)
    if not redis:
        return []

    try:
        key = make_session_key(user_id, session_id)
        raw = await redis.get(key)
        if not raw:
            return []

        history = json.loads(raw)

        # Return last N turns if specified
        if max_turns:
            # Each turn = 2 entries (user + assistant)
            history = history[-(max_turns * 2):]

        return history
    except Exception as e:
        logger.warning(f"Session get failed: {e}")
        return []


async def append_turn(
    user_id: str,
    session_id: str,
    question: str,
    answer_text: str,
    sql: Optional[str],
    rows: List[Dict],
    row_count: int,
    turn_id: str,
    settings
) -> bool:
    """
    Append one conversation turn (user + assistant) to session history.
    This is called after every successful pipeline run.
    TTL is refreshed on each append — session expires after 1 hour of inactivity.
    """
    redis = await get_redis_client(settings)
    if not redis:
        return False

    try:
        key = make_session_key(user_id, session_id)

        # Load existing history
        raw = await redis.get(key)
        history = json.loads(raw) if raw else []

        # Append user turn
        history.append({
            "role": "user",
            "content": question,
            "turn_id": turn_id
        })

        # Append assistant turn with full context
        history.append({
            "role": "assistant",
            "content": answer_text,
            "sql": sql,
            "row_count": row_count,
            "rows_preview": rows[:5] if rows else [],  # Store preview only
            "turn_id": turn_id
        })

        # Cap history to prevent Redis key from growing indefinitely
        max_entries = settings.max_conversation_history * 2  # *2 for user+assistant
        if len(history) > max_entries:
            history = history[-max_entries:]

        # Save with refreshed TTL
        await redis.setex(
            key,
            settings.session_ttl_seconds,
            json.dumps(history, default=str)
        )

        logger.debug(f"Appended turn {turn_id} to session {session_id[:8]}...")
        return True

    except Exception as e:
        logger.warning(f"Session append failed: {e}")
        return False


async def get_or_create_session_id(
    user_id: str,
    session_id: Optional[str],
    settings
) -> str:
    """
    Return existing session_id if valid, or create a new one.
    New sessions start with empty history.
    """
    if session_id:
        redis = await get_redis_client(settings)
        if redis:
            try:
                key = make_session_key(user_id, session_id)
                exists = await redis.exists(key)
                if exists:
                    return session_id
            except Exception:
                pass

    # Create new session
    new_session_id = f"{user_id[:8]}-{str(uuid.uuid4())[:8]}"
    logger.info(f"Created new session: {new_session_id}")
    return new_session_id


async def clear_session(user_id: str, session_id: str, settings) -> bool:
    """Clear a specific session's history"""
    redis = await get_redis_client(settings)
    if not redis:
        return False

    try:
        key = make_session_key(user_id, session_id)
        await redis.delete(key)
        return True
    except Exception as e:
        logger.warning(f"Session clear failed: {e}")
        return False


def format_history_for_planner(history: List[Dict]) -> str:
    """
    Format conversation history as a readable string for the planner prompt.
    The planner uses this to understand context and resolve references.
    """
    if not history:
        return "No previous conversation."

    formatted = []
    for turn in history:
        role = turn.get("role", "unknown")
        content = turn.get("content", "")

        if role == "user":
            formatted.append(f"User: {content}")
        elif role == "assistant":
            sql = turn.get("sql", "")
            row_count = turn.get("row_count", 0)
            formatted.append(
                f"Assistant: {content}"
                + (f" [SQL: {sql[:100]}...]" if sql else "")
                + f" [{row_count} rows returned]"
            )

    return "\n".join(formatted)
