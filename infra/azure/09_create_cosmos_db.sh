#!/bin/bash
# ============================================================
# STEP 9 — Create Azure Cosmos DB (NoSQL)
# Stores enriched TPC-DS page index
# Free tier: 1000 RU/s + 25GB storage forever
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
COSMOS_ACCOUNT="text2sql-cosmos"   # Must be globally unique
COSMOS_DATABASE="text2sqldb"
COSMOS_CONTAINER="schema_index"

echo "Creating Cosmos DB account (this takes 5-10 minutes)..."
az cosmosdb create \
    --name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --locations regionName="$LOCATION" failoverPriority=0 isZoneRedundant=False \
    --enable-free-tier true \
    --default-consistency-level Session \
    --tags project=text2sql

echo "Creating database: $COSMOS_DATABASE..."
az cosmosdb sql database create \
    --account-name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --name "$COSMOS_DATABASE"

echo "Creating container: $COSMOS_CONTAINER..."
az cosmosdb sql container create \
    --account-name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --database-name "$COSMOS_DATABASE" \
    --name "$COSMOS_CONTAINER" \
    --partition-key-path "/schemaId" \
    --throughput 400

# ── GET ENDPOINT AND KEY ──────────────────────────────────────
COSMOS_ENDPOINT=$(az cosmosdb show \
    --name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --query documentEndpoint \
    -o tsv)

COSMOS_KEY=$(az cosmosdb keys list \
    --name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --query primaryMasterKey \
    -o tsv)

echo ""
echo "✅ Cosmos DB created"
echo "   Endpoint: $COSMOS_ENDPOINT"
echo "   Database: $COSMOS_DATABASE"
echo "   Container: $COSMOS_CONTAINER"
echo ""
echo "Update Key Vault with these values:"
echo "  cosmos-endpoint: $COSMOS_ENDPOINT"
echo "  cosmos-key: $COSMOS_KEY"
echo ""
echo "Update your .env.local too"
echo ""
echo "Next: Run 10_setup_entra_id.sh"
