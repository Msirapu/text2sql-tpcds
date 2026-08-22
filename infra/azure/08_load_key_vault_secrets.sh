#!/bin/bash
# ============================================================
# STEP 8 — Load All Secrets Into Key Vault
# Run this after filling in your actual values below
# ============================================================

set -e

KEY_VAULT_NAME="text2sql-kv"

# ── FILL IN YOUR ACTUAL VALUES ────────────────────────────────
GROQ_API_KEY="your_groq_api_key"
OPENAI_API_KEY="your_openai_api_key"
POSTGRES_PASSWORD="your_strong_postgres_password"
COSMOS_ENDPOINT="https://your-cosmos.documents.azure.com:443/"
COSMOS_KEY="your_cosmos_key"
QDRANT_API_KEY="your_qdrant_api_key"
REDIS_PASSWORD="your_strong_redis_password"
LANGFUSE_PUBLIC_KEY="pk-lf-your-key"
LANGFUSE_SECRET_KEY="sk-lf-your-key"
LANGFUSE_POSTGRES_PASSWORD="your_langfuse_postgres_password"
LANGFUSE_NEXTAUTH_SECRET="your_nextauth_secret_min_32_chars_long"
LANGFUSE_SALT="your_random_salt_here"
AZURE_TENANT_ID="your_tenant_id"
AZURE_CLIENT_ID="your_app_registration_client_id"
VM_HOST="your_vm_public_ip"
VM_USERNAME="azureuser"

echo "Loading secrets into Key Vault: $KEY_VAULT_NAME..."

load_secret() {
    local name=$1
    local value=$2
    echo "  Loading: $name"
    az keyvault secret set \
        --vault-name "$KEY_VAULT_NAME" \
        --name "$name" \
        --value "$value" \
        --output none
}

load_secret "groq-api-key"              "$GROQ_API_KEY"
load_secret "openai-api-key"            "$OPENAI_API_KEY"
load_secret "postgres-password"         "$POSTGRES_PASSWORD"
load_secret "cosmos-endpoint"           "$COSMOS_ENDPOINT"
load_secret "cosmos-key"               "$COSMOS_KEY"
load_secret "qdrant-api-key"           "$QDRANT_API_KEY"
load_secret "redis-password"           "$REDIS_PASSWORD"
load_secret "langfuse-public-key"      "$LANGFUSE_PUBLIC_KEY"
load_secret "langfuse-secret-key"      "$LANGFUSE_SECRET_KEY"
load_secret "langfuse-postgres-password" "$LANGFUSE_POSTGRES_PASSWORD"
load_secret "langfuse-nextauth-secret" "$LANGFUSE_NEXTAUTH_SECRET"
load_secret "langfuse-salt"            "$LANGFUSE_SALT"
load_secret "azure-tenant-id"          "$AZURE_TENANT_ID"
load_secret "azure-client-id"          "$AZURE_CLIENT_ID"
load_secret "vm-host"                  "$VM_HOST"
load_secret "vm-username"              "$VM_USERNAME"

echo ""
echo "✅ All secrets loaded into Key Vault"
echo ""
echo "Next: Run 09_create_cosmos_db.sh"
