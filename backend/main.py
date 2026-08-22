"""
FastAPI Application Entry Point
================================
Wires together all middleware, routes, and startup tasks.

Startup sequence:
  1. Load settings (env vars + Key Vault)
  2. Initialize Langfuse client
  3. Warm prompt cache from Langfuse
  4. Initialize PostgreSQL connection pool
  5. App ready to serve requests

Middleware stack (applied in order):
  1. CORS — allow Streamlit UI origin
  2. Request logger — structured JSON logs for every request
  3. Rate limiter — Redis-backed, disabled by default
  4. Error handler — catch-all for unhandled exceptions

Routes:
  POST /query          — main query endpoint
  GET  /health         — health check
  GET  /history/{id}   — conversation history
  POST /admin/*        — cache/prompt/schema management
"""

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError

from backend.config.settings import get_settings
from backend.api.routes import query, health, admin
from backend.api.middleware.error_handler import (
    http_exception_handler,
    validation_exception_handler,
    general_exception_handler
)
from backend.api.middleware.request_logger import request_logger_middleware
from backend.api.middleware.rate_limiter import rate_limit_middleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown"""
    # ── STARTUP ───────────────────────────────────────────────
    logger.info("Starting Text2SQL TPC-DS backend...")

    settings = await get_settings()

    # Setup logging level
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )

    # Initialize Langfuse
    from backend.observability.langfuse_client import init_langfuse
    langfuse_ok = await init_langfuse(settings)
    if langfuse_ok:
        logger.info("Langfuse initialized")
        # Warm prompt cache
        try:
            from backend.prompts.manager import get_all_prompts
            prompts = await get_all_prompts()
            logger.info(f"Prompt cache warmed: {len(prompts)} prompts loaded")
        except Exception as e:
            logger.warning(f"Prompt cache warming failed: {e}")

    # Initialize PostgreSQL connection pool
    try:
        from backend.execution.db_executor import get_connection_pool
        pool = await get_connection_pool(settings)
        if pool:
            logger.info("PostgreSQL connection pool initialized")
    except Exception as e:
        logger.warning(f"PostgreSQL pool initialization failed: {e}")

    logger.info(
        f"Backend ready: environment={settings.environment} "
        f"llm={settings.llm_provider}/{settings.llm_model_name}"
    )

    yield  # App runs here

    # ── SHUTDOWN ──────────────────────────────────────────────
    logger.info("Shutting down backend...")
    try:
        from backend.observability.langfuse_client import get_langfuse_client
        lf = get_langfuse_client()
        if lf:
            lf.flush()
    except Exception:
        pass


# ── CREATE APP ────────────────────────────────────────────────
app = FastAPI(
    title="Text2SQL TPC-DS",
    description="Natural language to SQL for TPC-DS retail analytics",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc"
)

# ── CORS ──────────────────────────────────────────────────────
# Allow Streamlit UI to call the backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Tighten in production if needed
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── MIDDLEWARE ────────────────────────────────────────────────
app.middleware("http")(request_logger_middleware)
app.middleware("http")(rate_limit_middleware)

# ── EXCEPTION HANDLERS ────────────────────────────────────────
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, general_exception_handler)

# ── ROUTES ────────────────────────────────────────────────────
app.include_router(query.router, tags=["query"])
app.include_router(health.router, tags=["health"])
app.include_router(admin.router, tags=["admin"])
