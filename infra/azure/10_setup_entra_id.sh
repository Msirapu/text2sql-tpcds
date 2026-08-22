#!/bin/bash
# ============================================================
# STEP 10 — Setup Microsoft Entra ID Authentication
# Enables corporate Microsoft account login for your 5 users
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
WEBAPP_NAME="text2sql-app"
APP_DISPLAY_NAME="Text2SQL TPC-DS"
WEBAPP_URL="https://${WEBAPP_NAME}.azurewebsites.net"

echo "Creating Entra ID App Registration..."

# ── CREATE APP REGISTRATION ──────────────────────────────────
APP_ID=$(az ad app create \
    --display-name "$APP_DISPLAY_NAME" \
    --web-redirect-uris "${WEBAPP_URL}/.auth/login/aad/callback" \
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

# ── ENABLE AUTHENTICATION ON WEB APP ─────────────────────────
echo "Enabling Entra ID authentication on Web App..."
az webapp auth microsoft update \
    --name "$WEBAPP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --client-id "$APP_ID" \
    --client-secret "$CLIENT_SECRET" \
    --tenant-id "$TENANT_ID" \
    --yes

# ── SET AUTHENTICATION TO REQUIRE LOGIN ──────────────────────
az webapp auth update \
    --name "$WEBAPP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --enabled true \
    --action LoginWithAzureActiveDirectory

echo ""
echo "✅ Entra ID authentication configured"
echo "   App ID: $APP_ID"
echo "   Tenant ID: $TENANT_ID"
echo "   Redirect URL: ${WEBAPP_URL}/.auth/login/aad/callback"
echo ""
echo "Update Key Vault with:"
echo "  azure-tenant-id: $TENANT_ID"
echo "  azure-client-id: $APP_ID"
echo "  azure-client-secret: $CLIENT_SECRET"
echo ""
echo "To add your 5 users:"
echo "  az ad user list --filter \"userPrincipalName eq 'user@yourdomain.com'\""
echo "  No additional configuration needed — all users in your tenant can access"
echo ""
echo "✅ All Azure infrastructure is now configured"
echo ""
echo "Next steps:"
echo "  1. SSH to VM and run: 04_load_tpcds.sh"
echo "  2. Start VM services: docker compose -f docker-compose.services.yml up -d"
echo "  3. Add GitHub Secrets"
echo "  4. Push code to GitHub"
