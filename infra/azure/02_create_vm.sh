#!/bin/bash
# ============================================================
# STEP 2 — Create Azure VM B2S
# Hosts: PostgreSQL, Qdrant, Redis, Langfuse
# ============================================================

set -e

RESOURCE_GROUP="text2sql-rg"
VM_NAME="text2sql-vm"
VM_SIZE="Standard_B2s"          # 2 vCPU, 4GB RAM ~$36/month
LOCATION="eastus"
ADMIN_USERNAME="azureuser"
OS_DISK_SIZE=64                  # GB — enough for TPC-DS SF=1 + services

echo "Creating VM: $VM_NAME ($VM_SIZE)..."

# ── CREATE VM ────────────────────────────────────────────────
az vm create \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --image Ubuntu2204 \
    --size "$VM_SIZE" \
    --admin-username "$ADMIN_USERNAME" \
    --generate-ssh-keys \
    --os-disk-size-gb "$OS_DISK_SIZE" \
    --public-ip-sku Standard \
    --tags project=text2sql role=services

# ── GET PUBLIC IP ────────────────────────────────────────────
VM_PUBLIC_IP=$(az vm show \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --show-details \
    --query publicIps \
    -o tsv)

echo "VM Public IP: $VM_PUBLIC_IP"

# ── OPEN NECESSARY PORTS ─────────────────────────────────────
echo "Opening ports..."

# PostgreSQL — accessed by Web App
az vm open-port \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --port 5432 \
    --priority 1001

# Qdrant
az vm open-port \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --port 6333 \
    --priority 1002

# Redis
az vm open-port \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --port 6379 \
    --priority 1003

# Langfuse UI
az vm open-port \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --port 3000 \
    --priority 1004

# SSH (already open by default but explicit)
az vm open-port \
    --resource-group "$RESOURCE_GROUP" \
    --name "$VM_NAME" \
    --port 22 \
    --priority 1000

echo ""
echo "✅ VM created successfully"
echo "   Name: $VM_NAME"
echo "   Size: $VM_SIZE"
echo "   Public IP: $VM_PUBLIC_IP"
echo "   SSH: ssh $ADMIN_USERNAME@$VM_PUBLIC_IP"
echo ""
echo "⚠️  IMPORTANT: Save this IP address — you will need it for other scripts"
echo "   Add to GitHub Secrets as: VM_HOST=$VM_PUBLIC_IP"
echo ""
echo "Next steps:"
echo "  1. SSH into VM: ssh $ADMIN_USERNAME@$VM_PUBLIC_IP"
echo "  2. Run: 03_setup_vm_software.sh on the VM"
echo "  3. Then run: 04_create_webapp.sh from your local machine"
