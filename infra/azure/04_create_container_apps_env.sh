#!/bin/bash
# ============================================================
# STEP 4 — Create Container Apps Environment
# Replaces the old single Web App + single VM topology. All six
# services (backend, ui, redis, qdrant, langfuse, langfuse-postgres)
# run as separate Container Apps inside this one environment —
# each gets Azure's own health-check/auto-restart instead of you
# babysitting a VM, and it's the platform the zero-downtime
# multi-revision deploy (.github/workflows/deploy.yml) depends on.
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
LOG_ANALYTICS_NAME="text2sql-logs"
CONTAINERAPPS_ENV_NAME="text2sql-env"

echo "Registering Microsoft.App / Microsoft.OperationalInsights providers (idempotent)..."
az provider register --namespace Microsoft.App --wait
az provider register --namespace Microsoft.OperationalInsights --wait

echo "Creating Log Analytics workspace: $LOG_ANALYTICS_NAME..."
az monitor log-analytics workspace create \
    --resource-group "$RESOURCE_GROUP" \
    --workspace-name "$LOG_ANALYTICS_NAME" \
    --location "$LOCATION" \
    --output none

LOG_ANALYTICS_CLIENT_ID=$(az monitor log-analytics workspace show \
    --resource-group "$RESOURCE_GROUP" \
    --workspace-name "$LOG_ANALYTICS_NAME" \
    --query customerId -o tsv)

LOG_ANALYTICS_CLIENT_SECRET=$(az monitor log-analytics workspace get-shared-keys \
    --resource-group "$RESOURCE_GROUP" \
    --workspace-name "$LOG_ANALYTICS_NAME" \
    --query primarySharedKey -o tsv)

echo "Creating Container Apps Environment: $CONTAINERAPPS_ENV_NAME..."
az containerapp env create \
    --name "$CONTAINERAPPS_ENV_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --logs-workspace-id "$LOG_ANALYTICS_CLIENT_ID" \
    --logs-workspace-key "$LOG_ANALYTICS_CLIENT_SECRET" \
    --tags project=text2sql

# ── OUTBOUND IP — use this to tighten 02's Postgres firewall rule ──
OUTBOUND_IPS=$(az containerapp env show \
    --name "$CONTAINERAPPS_ENV_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.staticIp" -o tsv)

echo ""
echo "✅ Container Apps Environment created"
echo "   Name: $CONTAINERAPPS_ENV_NAME"
echo "   Static outbound IP: $OUTBOUND_IPS"
echo ""
echo "Optional hardening: go back to 02_create_postgres_flexible.sh's"
echo "firewall rule and scope it to $OUTBOUND_IPS instead of 0.0.0.0."
echo ""
echo "Next: Run 05_create_container_registry.sh"
