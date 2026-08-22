"""
POST /query Route
=================
Main endpoint — receives natural language questions and
returns SQL results with full audit trail.

Entra ID user identity is extracted automatically from
the X-MS-CLIENT-PRINCIPAL header that Azure Web App
injects after authentication. No auth code needed here.

For local development (no Entra ID), user_id defaults
to "local-dev-user" so the pipeline still works.
"""

import base64
import json
import logging
from fastapi import APIRouter, Request, HTTPException
from backend.api.models.request import QueryRequest
from backend.api.models.response import QueryResponse
from backend.config.settings import get_settings
from backend.pipeline.orchestrator import run_pipeline

router = APIRouter()
logger = logging.getLogger(__name__)


def extract_entra_identity(request: Request) -> tuple[str, str]:
    """
    Extract user identity from Azure App Service authentication headers.

    Azure Web App built-in auth injects these headers after login:
      X-MS-CLIENT-PRINCIPAL — Base64-encoded JSON with user claims
      X-MS-CLIENT-PRINCIPAL-NAME — User's email/UPN directly

    Returns (user_id, display_name)
    """
    # Try direct header first (simpler)
    principal_name = request.headers.get("X-MS-CLIENT-PRINCIPAL-NAME", "")
    principal_id = request.headers.get("X-MS-CLIENT-PRINCIPAL-ID", "")

    if principal_id:
        return principal_id, principal_name

    # Try the full claims token
    principal_token = request.headers.get("X-MS-CLIENT-PRINCIPAL", "")
    if principal_token:
        try:
            decoded = base64.b64decode(principal_token).decode("utf-8")
            claims = json.loads(decoded)

            user_id = ""
            display_name = ""

            for claim in claims.get("claims", []):
                claim_type = claim.get("typ", "")
                claim_value = claim.get("val", "")

                if claim_type in ("oid", "sub", "http://schemas.microsoft.com/identity/claims/objectidentifier"):
                    user_id = claim_value
                elif claim_type in ("name", "preferred_username", "upn"):
                    display_name = claim_value

            if user_id:
                return user_id, display_name

        except Exception as e:
            logger.warning(f"Failed to parse Entra ID principal token: {e}")

    # Local development fallback
    return "local-dev-user", "Local Developer"


@router.post("/query", response_model=QueryResponse)
async def query(request: Request, body: QueryRequest):
    """
    Main query endpoint.

    Accepts a natural language question and returns:
    - The SQL query that was generated
    - The result rows
    - Full pipeline audit trail
    - Session context for conversation continuity

    Authentication: Handled by Azure Web App built-in auth.
    User identity is extracted from Entra ID headers.
    """
    settings = await get_settings()

    # ── Extract user identity from Entra ID ──────────────────
    user_id, display_name = extract_entra_identity(request)

    # Allow user_id override from request body (for testing)
    if body.user_id:
        user_id = body.user_id

    logger.info(
        f"Query received: user={user_id} "
        f"session={body.session_id or 'new'} "
        f"question_len={len(body.question)}"
    )

    # ── Run the pipeline ──────────────────────────────────────
    result = await run_pipeline(
        question=body.question,
        session_id=body.session_id or "",
        user_id=user_id,
        max_results=body.max_results,
        bypass_cache=body.bypass_cache,
        settings=settings
    )

    return QueryResponse(**result)
