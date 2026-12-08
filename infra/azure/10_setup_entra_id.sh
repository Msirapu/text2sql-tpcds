#!/bin/bash
# ============================================================
# STEP 10 — Setup Microsoft Entra ID Authentication
# Enables corporate Microsoft account login for your users, on
# the backend Container App (Container Apps' built-in auth is
# the equivalent of Web App's Easy Auth used previously).
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
BACKEND_APP_NAME="text2sql-backend-production"
APP_DISPLAY_NAME="Text2SQL TPC-DS"

BACKEND_FQDN=$(az containerapp show \
    --name "$BACKEND_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" \
    -o tsv)
BACKEND_URL="https://${BACKEND_FQDN}"

echo "Creating Entra ID App Registration..."

# ── CREATE APP REGISTRATION ──────────────────────────────────
APP_ID=$(az ad app create \
    --display-name "$APP_DISPLAY_NAME" \
    --web-redirect-uris "${BACKEND_URL}/.auth/login/aad/callback" \
    --sign-in-audience AzureADMyOrg \
    --query appId \
    -o tsv)

echo "App Registration ID: $APP_ID"

# ── CREATE CLIENT SECRET ──────────────────────────────────────
CLIENT_SECRET=$(az ad app credential reset \
    --id "$APP_ID" \
    --years 1 \
    --query password \
    -o tsv)

# ── GET TENANT ID ────────────────────────────────────────────
TENANT_ID=$(az account show --query tenantId -o tsv)

echo "Tenant ID: $TENANT_ID"

# ── ENABLE AUTHENTICATION ON THE CONTAINER APP ────────────────
echo "Enabling Entra ID authentication on $BACKEND_APP_NAME..."
az containerapp auth microsoft update \
    --name "$BACKEND_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --client-id "$APP_ID" \
    --client-secret "$CLIENT_SECRET" \
    --tenant-id "$TENANT_ID" \
    --yes

az containerapp auth update \
    --name "$BACKEND_APP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --action RedirectToLoginPage \
    --unauthenticated-client-action RedirectToLoginPage

echo ""
echo "✅ Entra ID authentication configured"
echo "   App ID: $APP_ID"
echo "   Tenant ID: $TENANT_ID"
echo "   Redirect URL: ${BACKEND_URL}/.auth/login/aad/callback"
echo ""
echo "Update Key Vault with:"
echo "  azure-tenant-id: $TENANT_ID"
echo "  azure-client-id: $APP_ID"
echo "  azure-client-secret: $CLIENT_SECRET"
echo ""
echo "All users in your tenant can sign in — no additional per-user"
echo "configuration needed unless you want to restrict to specific users/groups"
echo "(see 'Assignment required' on the app registration's Enterprise"
echo "Application if you need to lock this down further)."
echo ""
echo "✅ All Azure infrastructure is now configured"
echo ""
echo "Next steps:"
echo "  1. Load TPC-DS data: run data/load_tpcds.py against the new"
echo "     PostgreSQL Flexible Server (see SETUP.md)"
echo "  2. Add the required GitHub Secrets (see SETUP.md)"
echo "  3. Trigger .github/workflows/deploy.yml (workflow_dispatch) when ready"
