#!/bin/bash
# ============================================================
# STEP 5 — Create Azure Container Registry
# Stores Docker images for backend and UI
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
ACR_NAME="text2sqlacr"          # Must be globally unique, alphanumeric only
ACR_SKU="Basic"                 # ~$5/month

echo "Creating Container Registry: $ACR_NAME..."
az acr create \
    --name "$ACR_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --sku "$ACR_SKU" \
    --admin-enabled true \
    --tags project=text2sql

ACR_LOGIN_SERVER=$(az acr show \
    --name "$ACR_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query loginServer \
    -o tsv)

ACR_USERNAME=$(az acr credential show \
    --name "$ACR_NAME" \
    --query username \
    -o tsv)

ACR_PASSWORD=$(az acr credential show \
    --name "$ACR_NAME" \
    --query "passwords[0].value" \
    -o tsv)

echo ""
echo "✅ Container Registry created"
echo "   Login Server: $ACR_LOGIN_SERVER"
echo "   Username: $ACR_USERNAME"
echo ""
echo "Add these to GitHub Secrets:"
echo "  ACR_LOGIN_SERVER=$ACR_LOGIN_SERVER"
echo "  ACR_USERNAME=$ACR_USERNAME"
echo "  ACR_PASSWORD=$ACR_PASSWORD (keep this secret!)"
echo ""
echo "Next: Run 06_create_key_vault.sh"
