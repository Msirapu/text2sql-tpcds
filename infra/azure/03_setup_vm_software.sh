#!/bin/bash
# ============================================================
# STEP 3 — Install software on Azure VM
# Run this ON THE VM after SSH-ing in:
#   ssh azureuser@YOUR_VM_IP
#   bash 03_setup_vm_software.sh
# ============================================================

set -e

echo "Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y \
    curl \
    wget \
    git \
    unzip \
    python3 \
    python3-pip \
    python3-venv \
    nginx \
    jq \
    htop

# ── DOCKER ───────────────────────────────────────────────────
echo "Installing Docker..."
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
sudo usermod -aG docker $USER
rm get-docker.sh

# ── DOCKER COMPOSE ───────────────────────────────────────────
echo "Installing Docker Compose..."
sudo curl -L \
    "https://github.com/docker/compose/releases/latest/download/docker-compose-$(uname -s)-$(uname -m)" \
    -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose

# ── DUCKDB (for TPC-DS data generation) ─────────────────────
echo "Installing DuckDB..."
pip3 install duckdb --break-system-packages

# ── AZURE CLI ────────────────────────────────────────────────
echo "Installing Azure CLI..."
curl -sL https://aka.ms/InstallAzureCLIDeb | sudo bash

# ── PROJECT DIRECTORY ────────────────────────────────────────
mkdir -p /home/$USER/text2sql
mkdir -p /home/$USER/text2sql/data
mkdir -p /home/$USER/text2sql/logs

echo ""
echo "✅ VM software installed"
echo ""
echo "⚠️  IMPORTANT: Log out and log back in for Docker group to take effect"
echo "   exit"
echo "   ssh azureuser@YOUR_VM_IP"
echo ""
echo "Next: Run 04_load_tpcds.sh on the VM"
