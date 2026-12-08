#!/bin/bash
# ============================================================
# STEP 8 — Load All Secrets Into Key Vault
# Run this after filling in your actual values below
# ============================================================

set -e

KEY_VAULT_NAME="${KEY_VAULT_NAME:-text2sql-kv}"

required_vars=(
    GROQ_API_KEY OPENAI_API_KEY POSTGRES_PASSWORD COSMOS_ENDPOINT COSMOS_KEY
    QDRANT_API_KEY REDIS_PASSWORD LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY
    LANGFUSE_POSTGRES_PASSWORD LANGFUSE_NEXTAUTH_SECRET LANGFUSE_SALT
    AZURE_TENANT_ID AZURE_CLIENT_ID
)
for name in "${required_vars[@]}"; do
    if [[ -z "${!name:-}" ]]; then
        echo "Missing required environment variable: $name" >&2
        exit 1
    fi
done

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

echo ""
echo "✅ All secrets loaded into Key Vault"
echo ""
echo "Next: Run 09_create_cosmos_db.sh"
