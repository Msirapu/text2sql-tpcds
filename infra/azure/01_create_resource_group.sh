#!/bin/bash
# ============================================================
# STEP 1 — Create Azure Resource Group
# Run this FIRST before any other script
# Prerequisites: Azure CLI installed, logged in with az login
# ============================================================

set -e

# ── CONFIGURATION — edit these values ────────────────────────
RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"        # Change to your nearest region
SUBSCRIPTION_ID=""       # Leave empty to use default subscription

# ── LOGIN CHECK ───────────────────────────────────────────────
echo "Checking Azure CLI login..."
az account show > /dev/null 2>&1 || {
    echo "Not logged in. Running az login..."
    az login
}

# ── SET SUBSCRIPTION ─────────────────────────────────────────
if [ -n "$SUBSCRIPTION_ID" ]; then
    az account set --subscription "$SUBSCRIPTION_ID"
    echo "Using subscription: $SUBSCRIPTION_ID"
else
    SUBSCRIPTION_ID=$(az account show --query id -o tsv)
    echo "Using default subscription: $SUBSCRIPTION_ID"
fi

# ── CREATE RESOURCE GROUP ────────────────────────────────────
echo "Creating resource group: $RESOURCE_GROUP in $LOCATION..."
az group create \
    --name "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --tags project=text2sql environment=production

echo ""
echo "✅ Resource group created: $RESOURCE_GROUP"
echo "   Location: $LOCATION"
echo "   Subscription: $SUBSCRIPTION_ID"
echo ""
echo "Next: Run 02_create_postgres_flexible.sh"
