#!/bin/bash
# ============================================================
# STEP 2 — Create Azure Database for PostgreSQL Flexible Server
# Replaces the old VM-hosted Postgres — this is the one hard
# dependency the whole app fails without, so it gets a managed,
# zone-redundant HA server instead of living on a single VM.
#
# General Purpose D2ds_v4 (2 vCore/8GB) is a starting point sized
# for ~100 concurrent users against the ~2.75M-row store_sales
# table. If actual load turns out lighter, a Burstable B-series
# tier is a cheaper downgrade — change POSTGRES_SKU below.
#
# Public access + a firewall rule scoped to the Container Apps
# Environment's outbound IP is simpler than private VNet
# integration; VNet integration is the stronger (and costlier)
# upgrade path if you need it later.
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
POSTGRES_SERVER_NAME="text2sql-pg"     # Must be globally unique
POSTGRES_SKU="Standard_D2ds_v4"        # General Purpose, 2 vCore/8GB — see note above
POSTGRES_STORAGE_GB=64
POSTGRES_VERSION="15"
POSTGRES_ADMIN_USER="tpcds_user"        # matches Settings.postgres_user default
POSTGRES_DB="tpcds"

echo "Enter the Postgres admin password (min 8 chars, mixed case + digit + symbol):"
read -rs POSTGRES_ADMIN_PASSWORD
echo

echo "Creating PostgreSQL Flexible Server: $POSTGRES_SERVER_NAME (this takes 5-10 minutes)..."
az postgres flexible-server create \
    --name "$POSTGRES_SERVER_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --sku-name "$POSTGRES_SKU" \
    --tier GeneralPurpose \
    --storage-size "$POSTGRES_STORAGE_GB" \
    --version "$POSTGRES_VERSION" \
    --admin-user "$POSTGRES_ADMIN_USER" \
    --admin-password "$POSTGRES_ADMIN_PASSWORD" \
    --high-availability ZoneRedundant \
    --tags project=text2sql

echo "Creating database: $POSTGRES_DB..."
az postgres flexible-server db create \
    --resource-group "$RESOURCE_GROUP" \
    --server-name "$POSTGRES_SERVER_NAME" \
    --database-name "$POSTGRES_DB"

# ── FIREWALL — allow Azure services (Container Apps outbound) ──
# Tighten this to the Container Apps Environment's specific
# outbound IP once 04_create_container_apps_env.sh has run and
# you know it — see that script's output.
echo "Allowing Azure services to connect (tighten later to Container Apps outbound IP)..."
az postgres flexible-server firewall-rule create \
    --resource-group "$RESOURCE_GROUP" \
    --name "$POSTGRES_SERVER_NAME" \
    --rule-name AllowAzureServices \
    --start-ip-address 0.0.0.0 \
    --end-ip-address 0.0.0.0

POSTGRES_HOST=$(az postgres flexible-server show \
    --name "$POSTGRES_SERVER_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query fullyQualifiedDomainName \
    -o tsv)

echo ""
echo "✅ PostgreSQL Flexible Server created (zone-redundant HA)"
echo "   Host: $POSTGRES_HOST"
echo "   Database: $POSTGRES_DB"
echo "   Admin user: $POSTGRES_ADMIN_USER"
echo ""
echo "Add to GitHub Secrets / Key Vault as:"
echo "  postgres-password: <the password you entered above>"
echo ""
echo "Update .env.local / App Configuration with:"
echo "  POSTGRES_HOST=$POSTGRES_HOST"
echo "  POSTGRES_USER=$POSTGRES_ADMIN_USER"
echo ""
echo "Next: run data/load_tpcds.py against this server to load TPC-DS data"
echo "      (see SETUP.md), then run 03_create_app_configuration.sh"
