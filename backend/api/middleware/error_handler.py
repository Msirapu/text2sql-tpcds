"""
Global Error Handler
====================
Catches ALL unhandled exceptions before they reach the user.

Without this:
  - User sees raw Python traceback (security risk)
  - Internal system details are exposed
  - Errors are not logged to Langfuse

With this:
  - User sees clean JSON error message
  - All errors are logged with full context
  - Langfuse receives the error trace
  - Error IDs allow correlation with logs
"""

import logging
import traceback
import uuid

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Handle FastAPI HTTP exceptions (404, 401, 403, 422 etc.)"""
    error_id = str(uuid.uuid4())[:8]
    logger.warning(
        f"HTTP {exc.status_code} | error_id={error_id} | "
        f"path={request.url.path} | detail={exc.detail}"
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "error_id": error_id,
            "error_message": exc.detail,
            "status_code": exc.status_code
        }
    )


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError
) -> JSONResponse:
    """Handle Pydantic validation errors (wrong request format)"""
    error_id = str(uuid.uuid4())[:8]
    errors = exc.errors()
    logger.warning(
        f"Validation error | error_id={error_id} | "
        f"path={request.url.path} | errors={errors}"
    )
    return JSONResponse(
        status_code=422,
        content={
            "status": "error",
            "error_id": error_id,
            "error_message": "Request validation failed",
            "validation_errors": [
                {
                    "field": " → ".join(str(loc) for loc in err["loc"]),
                    "message": err["msg"],
                    "type": err["type"]
                }
                for err in errors
            ]
        }
    )


async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """
    Catch-all handler for unexpected exceptions.
    Logs full traceback internally but returns safe message to user.
    """
    error_id = str(uuid.uuid4())[:8]

    # Log full traceback for debugging
    logger.error(
        f"Unhandled exception | error_id={error_id} | "
        f"path={request.url.path} | "
        f"exception={type(exc).__name__}: {str(exc)}\n"
        f"{traceback.format_exc()}"
    )

    # Log to Langfuse if available
    try:
        from backend.observability.langfuse_client import get_langfuse_client
        lf = get_langfuse_client()
        if lf:
            lf.event(
                name="unhandled_exception",
                metadata={
                    "error_id": error_id,
                    "path": str(request.url.path),
                    "exception_type": type(exc).__name__,
                    "exception_message": str(exc)
                }
            )
    except Exception:
        pass

    return JSONResponse(
        status_code=500,
        content={
            "status": "error",
            "error_id": error_id,
            "error_message": (
                f"An internal error occurred. "
                f"Please try again or contact support with error ID: {error_id}"
            )
        }
    )
