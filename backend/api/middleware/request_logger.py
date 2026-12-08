"""
Request Logger Middleware
=========================
Logs every request and response as structured JSON.
Makes it easy to search logs by user, session, latency etc.
"""

import json
import logging
import time

from fastapi import Request

logger = logging.getLogger(__name__)


async def request_logger_middleware(request: Request, call_next):
    """Log every request with timing and user context"""
    start_time = time.time()

    # Extract user context from headers
    user_id = request.headers.get("X-User-ID", "anonymous")
    session_id = request.headers.get("X-Session-ID", "")

    # Process request
    response = await call_next(request)

    # Calculate latency
    latency_ms = round((time.time() - start_time) * 1000, 2)

    # Structured log entry
    log_entry = {
        "event": "http_request",
        "method": request.method,
        "path": str(request.url.path),
        "status_code": response.status_code,
        "latency_ms": latency_ms,
        "user_id": user_id,
        "session_id": session_id,
        "user_agent": request.headers.get("user-agent", ""),
    }

    # Log at appropriate level based on status
    if response.status_code >= 500:
        logger.error(json.dumps(log_entry))
    elif response.status_code >= 400:
        logger.warning(json.dumps(log_entry))
    else:
        logger.info(json.dumps(log_entry))

    return response
