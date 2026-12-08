"""
Azure App Configuration Client
================================
Uses Managed Identity — no credentials stored anywhere.
Holds non-secret, tunable pipeline settings (LLM model/temperature,
reranker top-K, repair attempts, etc.) so they can change in production
without a backend redeploy. Secrets stay in Key Vault (key_vault.py) —
this is deliberately the non-secret half of config.

Keys are stored under a "text2sql:" prefix (e.g. "text2sql:llm_model_name")
and enumerated via a key-filter list call, unlike Key Vault's hardcoded
name list — App Configuration is built for exactly this kind of listing.

Called every 60 seconds by the settings module.
"""

import logging
from typing import Dict

logger = logging.getLogger(__name__)

KEY_PREFIX = "text2sql:"


async def get_all_app_config_settings(endpoint: str) -> Dict[str, str]:
    """
    Fetch all "text2sql:*" key-values from Azure App Configuration
    using Managed Identity. Returns empty dict gracefully if App
    Configuration is unavailable — callers must treat this as
    "no overrides" and fall back to env-var defaults, never as an error.
    """
    if not endpoint:
        logger.debug("AZURE_APP_CONFIG_ENDPOINT not set — skipping App Configuration fetch")
        return {}

    try:
        from azure.appconfiguration.aio import AzureAppConfigurationClient
        from azure.identity.aio import DefaultAzureCredential, ManagedIdentityCredential

        try:
            credential = ManagedIdentityCredential()
        except Exception:
            credential = DefaultAzureCredential()

        client = AzureAppConfigurationClient(base_url=endpoint, credential=credential)

        values: Dict[str, str] = {}
        try:
            async for setting in client.list_configuration_settings(key_filter=f"{KEY_PREFIX}*"):
                field_name = setting.key[len(KEY_PREFIX):]
                if field_name:
                    values[field_name] = setting.value
        finally:
            await client.close()
            await credential.close()

        logger.info(f"Fetched {len(values)} settings from App Configuration")
        return values

    except ImportError:
        logger.warning("azure-appconfiguration not installed — using env vars only")
        return {}
    except Exception as e:
        logger.error(f"App Configuration fetch failed: {e}")
        return {}
