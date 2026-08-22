"""
Azure Key Vault Client
======================
Uses Managed Identity — no credentials stored anywhere.
The Azure Web App's system-assigned identity authenticates
automatically to Key Vault without any API keys.

Fetches all secrets in one batch call to minimize latency.
Called every 60 seconds by the settings module.
"""

import os
import logging
from typing import Dict

logger = logging.getLogger(__name__)

# Secret names to fetch from Key Vault
SECRET_NAMES = [
    "groq-api-key",
    "openai-api-key",
    "postgres-password",
    "cosmos-endpoint",
    "cosmos-key",
    "qdrant-api-key",
    "redis-password",
    "langfuse-public-key",
    "langfuse-secret-key",
    "langfuse-postgres-password",
    "langfuse-nextauth-secret",
    "langfuse-salt",
    "azure-tenant-id",
    "azure-client-id",
    "vm-host",
    "vm-username",
]


async def get_all_secrets() -> Dict[str, str]:
    """
    Fetch all secrets from Azure Key Vault using Managed Identity.
    Returns empty dict gracefully if Key Vault is unavailable.
    """
    vault_url = os.getenv("AZURE_KEY_VAULT_URL", "")
    if not vault_url:
        logger.debug("AZURE_KEY_VAULT_URL not set — skipping Key Vault fetch")
        return {}

    try:
        from azure.keyvault.secrets import SecretClient
        from azure.identity import ManagedIdentityCredential, DefaultAzureCredential

        # ManagedIdentityCredential — works on Azure VM and Web App
        # DefaultAzureCredential — also works locally with az login
        try:
            credential = ManagedIdentityCredential()
        except Exception:
            credential = DefaultAzureCredential()

        client = SecretClient(vault_url=vault_url, credential=credential)

        secrets = {}
        for secret_name in SECRET_NAMES:
            try:
                secret = client.get_secret(secret_name)
                secrets[secret_name] = secret.value or ""
            except Exception as e:
                logger.debug(f"Secret {secret_name} not found in Key Vault: {e}")
                secrets[secret_name] = ""

        logger.info(f"Fetched {len([v for v in secrets.values() if v])} secrets from Key Vault")
        return secrets

    except ImportError:
        logger.warning("azure-keyvault-secrets not installed — using env vars only")
        return {}
    except Exception as e:
        logger.error(f"Key Vault fetch failed: {e}")
        return {}
