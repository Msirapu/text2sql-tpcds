#!/bin/bash
# ============================================================
# STEP 7 — Setup Managed Identity
# The backend and ui Container Apps get Azure AD identities to
# read Key Vault secrets + App Configuration values. No
# credentials stored anywhere — Azure handles auth.
#
# Run this AFTER 11_deploy_container_apps.sh has created the
# Container Apps at least once (identity assignment needs the
# apps to already exist) — despite the step number, this is
# meant to be re-run after 11 on first-time setup.
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
KEY_VAULT_NAME="text2sql-kv"
APP_CONFIG_NAME="text2sql-appconfig"
BACKEND_APP_NAME="text2sql-backend-production"
UI_APP_NAME="text2sql-ui-production"

grant_identity() {
    local app_name=$1

    echo "Enabling System-Assigned Managed Identity on $app_name..."
    az containerapp identity assign \
        --name "$app_name" \
        --resource-group "$RESOURCE_GROUP" \
        --system-assigned

    PRINCIPAL_ID=$(az containerapp identity show \
        --name "$app_name" \
        --resource-group "$RESOURCE_GROUP" \
        --query principalId \
        -o tsv)

    echo "  Principal ID: $PRINCIPAL_ID"

    echo "  Granting Key Vault read access..."
    az keyvault set-policy \
        --name "$KEY_VAULT_NAME" \
        --object-id "$PRINCIPAL_ID" \
        --secret-permissions get list \
        --output none

    echo "  Granting App Configuration read access..."
    APP_CONFIG_ID=$(az appconfig show \
        --name "$APP_CONFIG_NAME" \
        --resource-group "$RESOURCE_GROUP" \
        --query id -o tsv)
    az role assignment create \
        --assignee "$PRINCIPAL_ID" \
        --role "App Configuration Data Reader" \
        --scope "$APP_CONFIG_ID" \
        --output none
}

# Only the backend actually reads Key Vault/App Configuration
# (see backend/config/settings.py) — the UI has no direct Azure
# resource dependency, so it's skipped here.
grant_identity "$BACKEND_APP_NAME"

echo ""
echo "✅ Managed Identity configured"
echo "   $BACKEND_APP_NAME can now read Key Vault secrets and App Configuration"
echo "   No credentials stored in code or environment"
echo ""
echo "Repeat this script (with BACKEND_APP_NAME edited) for the staging"
echo "Container App too, if you're setting up both environments."
echo ""
echo "Next: Run 08_load_key_vault_secrets.sh"
