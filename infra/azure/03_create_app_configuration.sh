#!/bin/bash
# ============================================================
# STEP 3 — Create Azure App Configuration
# Holds non-secret, tunable pipeline settings (LLM model/
# temperature, reranker top-K, repair attempts, etc.) so they
# can change in production without a backend redeploy — see
# backend/config/app_config.py. Secrets stay in Key Vault
# (06_create_key_vault.sh); this is deliberately the non-secret
# half of config. Free tier available.
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
APP_CONFIG_NAME="text2sql-appconfig"   # Must be globally unique
APP_CONFIG_SKU="free"                  # 10MB, 1000 requests/day — plenty for config values

echo "Creating App Configuration: $APP_CONFIG_NAME..."
az appconfig create \
    --name "$APP_CONFIG_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --sku "$APP_CONFIG_SKU" \
    --tags project=text2sql

APP_CONFIG_ENDPOINT=$(az appconfig show \
    --name "$APP_CONFIG_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query endpoint \
    -o tsv)

# ── SEED INITIAL VALUES — matches current .env.local defaults ──
# All keys live under the "text2sql:" prefix that
# backend/config/app_config.py filters on. Change any of these
# later via `az appconfig kv set` (or the Portal) and the backend
# picks it up within 60 seconds — no redeploy.
echo "Seeding initial config values..."
set_kv() {
    az appconfig kv set \
        --name "$APP_CONFIG_NAME" \
        --key "text2sql:$1" \
        --value "$2" \
        --yes \
        --output none
}

set_kv "llm_model_name" "llama-3.3-70b-versatile"
set_kv "llm_temperature" "0.0"
set_kv "llm_max_tokens" "4096"
set_kv "max_repair_attempts" "4"
set_kv "reranker_threshold" "-4.0"
set_kv "reranker_schema_top_k" "5"
set_kv "reranker_anchor_top_k" "6"
set_kv "track_b_match_limit" "6"
set_kv "max_conversation_history" "10"

echo ""
echo "✅ App Configuration created and seeded"
echo "   Endpoint: $APP_CONFIG_ENDPOINT"
echo ""
echo "Add to GitHub Secrets / Container App env as:"
echo "  AZURE_APP_CONFIG_ENDPOINT=$APP_CONFIG_ENDPOINT"
echo ""
echo "Next: Run 04_create_container_apps_env.sh"
