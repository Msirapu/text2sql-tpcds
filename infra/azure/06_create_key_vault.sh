#!/bin/bash
# ============================================================
# STEP 6 — Create Azure Key Vault (Standard)
# Stores all secrets — fetched at runtime via Managed Identity
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
KEY_VAULT_NAME="text2sql-kv"    # Must be globally unique, 3-24 chars

echo "Creating Key Vault: $KEY_VAULT_NAME..."
az keyvault create \
    --name "$KEY_VAULT_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --sku standard \
    --enable-rbac-authorization false \
    --tags project=text2sql

echo ""
echo "✅ Key Vault created: $KEY_VAULT_NAME"
echo "   URL: https://${KEY_VAULT_NAME}.vault.azure.net/"
echo ""
echo "Add to GitHub Secrets as:"
echo "  AZURE_KEY_VAULT_URL=https://${KEY_VAULT_NAME}.vault.azure.net/"
echo ""
echo "Next: Run 07_setup_managed_identity.sh"
