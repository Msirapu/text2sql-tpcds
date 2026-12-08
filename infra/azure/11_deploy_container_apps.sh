#!/bin/bash
# ============================================================
# STEP 11 — Deploy Container Apps
# Creates all container apps in the environment from
# 04_create_container_apps_env.sh, in --revision-mode multiple
# so .github/workflows/deploy.yml's zero-downtime revision cutover
# works. Run once per environment (edit ENVIRONMENT below).
#
# Ingress plan:
#   ui        — EXTERNAL   (the user-facing app)
#   backend   — INTERNAL   (UI only ever calls it server-side via
#               ui/app.py's `requests` calls, never browser JS —
#               so it never needs to be internet-facing)
#   langfuse  — EXTERNAL   (has its own built-in login — you need
#               to reach its web UI directly to create/edit/test
#               prompts, which is the whole point of wiring
#               backend/prompts/manager.py up to it)
#   redis, qdrant, langfuse-postgres — INTERNAL (pure backing
#               stores, no human-facing UI, never called from
#               outside the environment)
#
# redis/qdrant/langfuse-postgres need persistent storage, which
# on Container Apps means an Azure Files share mounted as a
# volume — that requires a YAML app definition, not just CLI
# flags, hence the heredocs below.
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
LOCATION="eastus"
ENVIRONMENT="production"    # or "staging" — run this script once per environment
CONTAINERAPPS_ENV_NAME="text2sql-env"
ACR_LOGIN_SERVER=$(az acr show --name text2sqlacr --resource-group "$RESOURCE_GROUP" --query loginServer -o tsv)
KEY_VAULT_NAME="text2sql-kv"
APP_CONFIG_ENDPOINT=$(az appconfig show --name text2sql-appconfig --resource-group "$RESOURCE_GROUP" --query endpoint -o tsv)

echo "Enter the Redis password to use:"
read -rs REDIS_PASSWORD
echo
echo "Enter the Qdrant API key to use:"
read -rs QDRANT_API_KEY
echo
echo "Enter the Langfuse Postgres password to use:"
read -rs LANGFUSE_PG_PASSWORD
echo

# ── STORAGE ACCOUNT + FILE SHARES for persistent volumes ──────
STORAGE_ACCOUNT="text2sqlstorage"   # Must be globally unique, lowercase alphanumeric
echo "Creating storage account: $STORAGE_ACCOUNT..."
az storage account create \
    --name "$STORAGE_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" \
    --sku Standard_LRS \
    --output none

STORAGE_KEY=$(az storage account keys list \
    --account-name "$STORAGE_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" \
    --query "[0].value" -o tsv)

for share in redis-data qdrant-data langfuse-pg-data; do
    az storage share-rm create \
        --storage-account "$STORAGE_ACCOUNT" \
        --name "$share" \
        --output none
    az containerapp env storage set \
        --name "$CONTAINERAPPS_ENV_NAME" \
        --resource-group "$RESOURCE_GROUP" \
        --storage-name "$share" \
        --azure-file-account-name "$STORAGE_ACCOUNT" \
        --azure-file-account-key "$STORAGE_KEY" \
        --azure-file-share-name "$share" \
        --access-mode ReadWrite \
        --output none
done

# ── QDRANT (internal, persistent) ─────────────────────────────
echo "Deploying qdrant..."
az containerapp create \
    --name "text2sql-qdrant-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "qdrant/qdrant:latest" \
    --ingress internal --target-port 6333 \
    --min-replicas 1 --max-replicas 1 \
    --cpu 0.5 --memory 1.0Gi \
    --env-vars "QDRANT__SERVICE__API_KEY=$QDRANT_API_KEY" \
    --revision-mode multiple

az containerapp update \
    --name "text2sql-qdrant-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --yaml <(cat <<EOF
properties:
  template:
    containers:
      - name: qdrant
        volumeMounts:
          - volumeName: qdrant-data
            mountPath: /qdrant/storage
    volumes:
      - name: qdrant-data
        storageType: AzureFile
        storageName: qdrant-data
EOF
)

# ── REDIS (internal, persistent) ──────────────────────────────
echo "Deploying redis..."
az containerapp create \
    --name "text2sql-redis-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "redis:7-alpine" \
    --ingress internal --target-port 6379 --transport tcp \
    --min-replicas 1 --max-replicas 1 \
    --cpu 0.25 --memory 0.5Gi \
    --command "redis-server" \
    --args "--requirepass" "$REDIS_PASSWORD" "--maxmemory" "256mb" "--maxmemory-policy" "allkeys-lru" "--save" "60" "1" \
    --revision-mode multiple

az containerapp update \
    --name "text2sql-redis-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --yaml <(cat <<EOF
properties:
  template:
    containers:
      - name: redis
        volumeMounts:
          - volumeName: redis-data
            mountPath: /data
    volumes:
      - name: redis-data
        storageType: AzureFile
        storageName: redis-data
EOF
)

# ── LANGFUSE POSTGRES (internal, persistent) ──────────────────
echo "Deploying langfuse-postgres..."
az containerapp create \
    --name "text2sql-langfuse-pg-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "postgres:15-alpine" \
    --ingress internal --target-port 5432 --transport tcp \
    --min-replicas 1 --max-replicas 1 \
    --cpu 0.5 --memory 1.0Gi \
    --env-vars "POSTGRES_DB=langfuse" "POSTGRES_USER=langfuse_user" "POSTGRES_PASSWORD=$LANGFUSE_PG_PASSWORD" \
    --revision-mode multiple

az containerapp update \
    --name "text2sql-langfuse-pg-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --yaml <(cat <<EOF
properties:
  template:
    containers:
      - name: langfuse-postgres
        volumeMounts:
          - volumeName: langfuse-pg-data
            mountPath: /var/lib/postgresql/data
    volumes:
      - name: langfuse-pg-data
        storageType: AzureFile
        storageName: langfuse-pg-data
EOF
)

LANGFUSE_PG_FQDN=$(az containerapp show \
    --name "text2sql-langfuse-pg-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" -o tsv)

# ── LANGFUSE (external — you log into this to manage prompts) ──
echo "Deploying langfuse..."
az containerapp create \
    --name "text2sql-langfuse-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "langfuse/langfuse:2" \
    --ingress external --target-port 3000 \
    --min-replicas 1 --max-replicas 2 \
    --cpu 1.0 --memory 2.0Gi \
    --env-vars \
        "DATABASE_URL=postgresql://langfuse_user:${LANGFUSE_PG_PASSWORD}@${LANGFUSE_PG_FQDN}:5432/langfuse" \
        "NEXTAUTH_SECRET=secretref:langfuse-nextauth-secret" \
        "SALT=secretref:langfuse-salt" \
    --secrets \
        "langfuse-nextauth-secret=keyvaultref:https://${KEY_VAULT_NAME}.vault.azure.net/secrets/langfuse-nextauth-secret" \
        "langfuse-salt=keyvaultref:https://${KEY_VAULT_NAME}.vault.azure.net/secrets/langfuse-salt" \
    --revision-mode multiple

LANGFUSE_FQDN=$(az containerapp show \
    --name "text2sql-langfuse-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" -o tsv)

# ── BACKEND (internal, autoscales for concurrent users) ────────
echo "Deploying backend..."
az containerapp create \
    --name "text2sql-backend-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "${ACR_LOGIN_SERVER}/backend:latest" \
    --registry-server "$ACR_LOGIN_SERVER" \
    --ingress internal --target-port 8000 \
    --min-replicas 1 --max-replicas 10 \
    --scale-rule-name http-concurrency \
    --scale-rule-type http \
    --scale-rule-http-concurrency 20 \
    --cpu 1.0 --memory 2.0Gi \
    --env-vars \
        "ENVIRONMENT=${ENVIRONMENT}" \
        "REDIS_HOST=text2sql-redis-${ENVIRONMENT}" \
        "QDRANT_HOST=text2sql-qdrant-${ENVIRONMENT}" \
        "LANGFUSE_HOST=https://${LANGFUSE_FQDN}" \
        "AZURE_KEY_VAULT_URL=https://${KEY_VAULT_NAME}.vault.azure.net/" \
        "AZURE_APP_CONFIG_ENDPOINT=${APP_CONFIG_ENDPOINT}" \
    --revision-mode multiple

BACKEND_FQDN=$(az containerapp show \
    --name "text2sql-backend-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" -o tsv)

# ── UI (external — this is what your users hit) ────────────────
echo "Deploying ui..."
az containerapp create \
    --name "text2sql-ui-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$CONTAINERAPPS_ENV_NAME" \
    --image "${ACR_LOGIN_SERVER}/ui:latest" \
    --registry-server "$ACR_LOGIN_SERVER" \
    --ingress external --target-port 8501 \
    --min-replicas 1 --max-replicas 5 \
    --scale-rule-name http-concurrency \
    --scale-rule-type http \
    --scale-rule-http-concurrency 20 \
    --cpu 0.5 --memory 1.0Gi \
    --env-vars "BACKEND_URL=https://${BACKEND_FQDN}" "ENVIRONMENT=${ENVIRONMENT}" \
    --revision-mode multiple

UI_FQDN=$(az containerapp show \
    --name "text2sql-ui-${ENVIRONMENT}" \
    --resource-group "$RESOURCE_GROUP" \
    --query "properties.configuration.ingress.fqdn" -o tsv)

echo ""
echo "✅ All container apps deployed to environment: $ENVIRONMENT"
echo "   UI (user-facing):        https://$UI_FQDN"
echo "   Langfuse (prompt admin): https://$LANGFUSE_FQDN"
echo "   Backend (internal only): $BACKEND_FQDN"
echo ""
echo "Next: run 07_setup_managed_identity.sh, then load TPC-DS data and"
echo "run data/sync_qdrant.py / data/upload_page_index.py against the new"
echo "services (see SETUP.md), then create the Langfuse prompts:"
echo "  python -c \"import asyncio; from backend.prompts.manager import create_prompts_in_langfuse; asyncio.run(create_prompts_in_langfuse())\""
