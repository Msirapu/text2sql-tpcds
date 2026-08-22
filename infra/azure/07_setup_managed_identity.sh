#!/bin/bash
# ============================================================
# STEP 7 — Setup Managed Identity
# Web App gets Azure AD identity to read Key Vault secrets
# No credentials stored anywhere — Azure handles auth
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
WEBAPP_NAME="text2sql-app"
KEY_VAULT_NAME="text2sql-kv"

echo "Enabling System-Assigned Managed Identity on Web App..."
az webapp identity assign \
    --name "$WEBAPP_NAME" \
    --resource-group "$RESOURCE_GROUP"

# ── GET MANAGED IDENTITY PRINCIPAL ID ───────────────────────
PRINCIPAL_ID=$(az webapp identity show \
    --name "$WEBAPP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query principalId \
    -o tsv)

echo "Managed Identity Principal ID: $PRINCIPAL_ID"

# ── GRANT KEY VAULT ACCESS ───────────────────────────────────
echo "Granting Key Vault read access to Web App identity..."
az keyvault set-policy \
    --name "$KEY_VAULT_NAME" \
    --object-id "$PRINCIPAL_ID" \
    --secret-permissions get list

echo ""
echo "✅ Managed Identity configured"
echo "   Web App can now read all Key Vault secrets"
echo "   No credentials stored in code or environment"
echo ""
echo "Next: Run 08_load_key_vault_secrets.sh"
