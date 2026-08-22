#!/bin/bash
# ============================================================
# STEP 4 — Create Azure Web App (B1 Plan)
# Hosts: FastAPI backend + Streamlit UI
# Run from your LOCAL machine
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
APP_SERVICE_PLAN="text2sql-plan"
WEBAPP_NAME="text2sql-app"       # Must be globally unique — change this
APP_SERVICE_SKU="B1"             # ~$13/month

echo "Creating App Service Plan: $APP_SERVICE_PLAN..."
az appservice plan create \
    --name "$APP_SERVICE_PLAN" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --sku "$APP_SERVICE_SKU" \
    --is-linux

echo "Creating Web App: $WEBAPP_NAME..."
az webapp create \
    --name "$WEBAPP_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --plan "$APP_SERVICE_PLAN" \
    --runtime "PYTHON:3.11" \
    --tags project=text2sql role=application

# ── GET WEBAPP URL ───────────────────────────────────────────
WEBAPP_URL="https://${WEBAPP_NAME}.azurewebsites.net"

echo ""
echo "✅ Web App created"
echo "   URL: $WEBAPP_URL"
echo "   Name: $WEBAPP_NAME"
echo ""
echo "Add to GitHub Secrets as: WEBAPP_NAME=$WEBAPP_NAME"
echo ""
echo "Next: Run 05_create_container_registry.sh"
