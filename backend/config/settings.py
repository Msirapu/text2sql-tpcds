"""
Settings Module
===============
All configuration is loaded at RUNTIME not startup.
Key Vault secrets are cached for 60 seconds.
Changing a secret in Key Vault takes effect within 60 seconds.
No redeployment needed.

Priority:
  1. Azure Key Vault (production/staging)
  2. Environment variables (.env.local for local dev)
"""

import logging
import os
import time
from dataclasses import dataclass, fields
from typing import Optional

logger = logging.getLogger(__name__)

# ── SETTINGS CACHE ────────────────────────────────────────────
# Refreshed every 60 seconds — changes take effect without redeployment
_settings_cache: Optional["Settings"] = None
_settings_cache_time: float = 0
SETTINGS_CACHE_TTL = int(os.getenv("SCHEMA_CACHE_TTL_SECONDS", "60"))


@dataclass
class Settings:
    """All application settings in one place"""

    # Environment
    environment: str = "local"

    # LLM
    groq_api_key: str = ""
    openai_api_key: str = ""
    llm_provider: str = "groq"
    llm_model_name: str = "llama-3.3-70b-versatile"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 4096

    # Database
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "tpcds"
    postgres_user: str = "tpcds_user"
    postgres_password: str = ""

    # Cosmos DB
    cosmos_endpoint: str = ""
    cosmos_key: str = ""
    cosmos_database: str = "text2sqldb"
    cosmos_container: str = "schema_index"

    # Qdrant
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_api_key: str = ""
    qdrant_collection: str = "tpcds_metadata_anchors"

    # Redis
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str = ""
    redis_db: int = 0
    cache_ttl_seconds: int = 300
    session_ttl_seconds: int = 3600

    # Langfuse
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"

    # Entra ID
    azure_tenant_id: str = ""
    azure_client_id: str = ""

    # Pipeline
    max_repair_attempts: int = 4
    reranker_threshold: float = -4.0
    reranker_schema_top_k: int = 5
    reranker_anchor_top_k: int = 6
    track_b_match_limit: int = 6
    max_conversation_history: int = 10
    sql_dialect: str = "SQL"
    domain_description: str = "the connected database"
    schema_doc_id: str = "schema_v1"

    # Azure App Configuration (non-secret tunables, prod/staging only)
    azure_app_config_endpoint: str = ""

    # Rate limiting (commented = disabled by default)
    rate_limit_enabled: bool = False
    rate_limit_requests_per_minute: int = 20
    rate_limit_requests_per_day: int = 500

    # Guardrails
    content_moderation_enabled: bool = True
    pii_detection_enabled: bool = True
    input_max_length: int = 2000

    # App
    app_name: str = "Text2SQL TPC-DS"
    app_version: str = "1.0.0"
    log_level: str = "INFO"


def _load_from_env() -> Settings:
    """Load settings from environment variables"""
    return Settings(
        environment=os.getenv("ENVIRONMENT", "local"),

        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        llm_provider=os.getenv("LLM_PROVIDER", "groq"),
        llm_model_name=os.getenv("LLM_MODEL_NAME", "llama-3.3-70b-versatile"),
        llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.0")),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "4096")),

        postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        postgres_db=os.getenv("POSTGRES_DB", "tpcds"),
        postgres_user=os.getenv("POSTGRES_USER", "tpcds_user"),
        postgres_password=os.getenv("POSTGRES_PASSWORD", ""),

        cosmos_endpoint=os.getenv("COSMOS_ENDPOINT", ""),
        cosmos_key=os.getenv("COSMOS_KEY", ""),
        cosmos_database=os.getenv("COSMOS_DATABASE", "text2sqldb"),
        cosmos_container=os.getenv("COSMOS_CONTAINER", "schema_index"),

        qdrant_host=os.getenv("QDRANT_HOST", "localhost"),
        qdrant_port=int(os.getenv("QDRANT_PORT", "6333")),
        qdrant_api_key=os.getenv("QDRANT_API_KEY", ""),
        qdrant_collection=os.getenv("QDRANT_COLLECTION", "tpcds_metadata_anchors"),

        redis_host=os.getenv("REDIS_HOST", "localhost"),
        redis_port=int(os.getenv("REDIS_PORT", "6379")),
        redis_password=os.getenv("REDIS_PASSWORD", ""),
        redis_db=int(os.getenv("REDIS_DB", "0")),
        cache_ttl_seconds=int(os.getenv("CACHE_TTL_SECONDS", "300")),
        session_ttl_seconds=int(os.getenv("SESSION_TTL_SECONDS", "3600")),

        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", ""),
        langfuse_host=os.getenv("LANGFUSE_HOST", "http://localhost:3000"),

        azure_tenant_id=os.getenv("AZURE_TENANT_ID", ""),
        azure_client_id=os.getenv("AZURE_CLIENT_ID", ""),

        max_repair_attempts=int(os.getenv("MAX_REPAIR_ATTEMPTS", "4")),
        reranker_threshold=float(os.getenv("RERANKER_THRESHOLD", "-4.0")),
        reranker_schema_top_k=int(os.getenv("RERANKER_SCHEMA_TOP_K", "5")),
        reranker_anchor_top_k=int(os.getenv("RERANKER_ANCHOR_TOP_K", "6")),
        track_b_match_limit=int(os.getenv("TRACK_B_MATCH_LIMIT", "6")),
        max_conversation_history=int(os.getenv("MAX_CONVERSATION_HISTORY", "10")),
        sql_dialect=os.getenv("SQL_DIALECT", "SQL"),
        domain_description=os.getenv("DOMAIN_DESCRIPTION", "the connected database"),
        schema_doc_id=os.getenv("SCHEMA_DOC_ID", "schema_v1"),

        azure_app_config_endpoint=os.getenv("AZURE_APP_CONFIG_ENDPOINT", ""),

        rate_limit_enabled=os.getenv("RATE_LIMIT_ENABLED", "false").lower() == "true",
        rate_limit_requests_per_minute=int(os.getenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "20")),
        rate_limit_requests_per_day=int(os.getenv("RATE_LIMIT_REQUESTS_PER_DAY", "500")),

        content_moderation_enabled=os.getenv("CONTENT_MODERATION_ENABLED", "true").lower() == "true",
        pii_detection_enabled=os.getenv("PII_DETECTION_ENABLED", "true").lower() == "true",
        input_max_length=int(os.getenv("INPUT_MAX_LENGTH", "2000")),

        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )


def _merge_key_vault_secrets(settings: Settings, kv_secrets: dict) -> Settings:
    """Override settings with Key Vault secrets"""

    # Map Key Vault secret names to Settings fields
    kv_mapping = {
        "groq-api-key":              "groq_api_key",
        "openai-api-key":            "openai_api_key",
        "postgres-password":         "postgres_password",
        "cosmos-endpoint":           "cosmos_endpoint",
        "cosmos-key":               "cosmos_key",
        "qdrant-api-key":           "qdrant_api_key",
        "redis-password":           "redis_password",
        "langfuse-public-key":      "langfuse_public_key",
        "langfuse-secret-key":      "langfuse_secret_key",
        "azure-tenant-id":          "azure_tenant_id",
        "azure-client-id":          "azure_client_id",
    }

    for kv_name, settings_field in kv_mapping.items():
        if kv_name in kv_secrets and kv_secrets[kv_name]:
            setattr(settings, settings_field, kv_secrets[kv_name])

    return settings


def _merge_app_config_settings(settings: Settings, app_config_values: dict) -> Settings:
    """
    Override settings with Azure App Configuration values.

    Generic and reflection-based (unlike the Key Vault merge's explicit
    name mapping) — any string key matching a real Settings field name
    is applied, coerced to that field's declared type. This means adding
    a new tunable later only requires adding the dataclass field, not
    touching this function.
    """
    field_types = {f.name: f.type for f in fields(Settings)}

    for field_name, raw_value in app_config_values.items():
        if field_name not in field_types or raw_value is None or raw_value == "":
            continue

        field_type = field_types[field_name]
        try:
            if field_type is bool:
                value = str(raw_value).strip().lower() == "true"
            elif field_type is int:
                value = int(raw_value)
            elif field_type is float:
                value = float(raw_value)
            else:
                value = raw_value
            setattr(settings, field_name, value)
        except (TypeError, ValueError) as e:
            logger.warning(f"App Configuration: skipping '{field_name}' — bad value {raw_value!r}: {e}")

    return settings


async def get_settings() -> Settings:
    """
    Get current settings with 60-second TTL cache.
    In production: merges env vars with Key Vault secrets.
    In local: reads from environment variables only.
    Changes take effect within 60 seconds — no redeployment needed.
    """
    global _settings_cache, _settings_cache_time

    now = time.time()
    if _settings_cache is not None and (now - _settings_cache_time) < SETTINGS_CACHE_TTL:
        return _settings_cache

    # Load base settings from environment
    settings = _load_from_env()

    # In production/staging, override with Key Vault secrets
    if settings.environment in ("production", "staging"):
        try:
            from backend.config.key_vault import get_all_secrets
            kv_secrets = await get_all_secrets()
            settings = _merge_key_vault_secrets(settings, kv_secrets)
            logger.debug("Settings refreshed from Key Vault")
        except Exception as e:
            logger.warning(f"Key Vault fetch failed, using env vars: {e}")

        # Non-secret tunables (model, reranker, pipeline knobs) —
        # same refresh cycle, same fail-open-to-env-vars behavior.
        try:
            from backend.config.app_config import get_all_app_config_settings
            app_config_values = await get_all_app_config_settings(settings.azure_app_config_endpoint)
            settings = _merge_app_config_settings(settings, app_config_values)
            logger.debug("Settings refreshed from App Configuration")
        except Exception as e:
            logger.warning(f"App Configuration fetch failed, using env vars: {e}")

    _settings_cache = settings
    _settings_cache_time = now
    return settings


def invalidate_settings_cache():
    """Force settings refresh on next request"""
    global _settings_cache, _settings_cache_time
    _settings_cache = None
    _settings_cache_time = 0
    logger.info("Settings cache invalidated")
