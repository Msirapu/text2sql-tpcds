# Text2SQL TPC-DS — Complete Setup Guide

## What you are building
Natural language → PostgreSQL SQL pipeline for TPC-DS retail analytics.
5 users access it with Microsoft work accounts. Cost: ~$65/month.

---

## Architecture
```
Azure Web App B1 (FastAPI + Streamlit)
    ↕
Azure VM B2S (PostgreSQL TPC-DS + Qdrant + Redis + Langfuse)
    ↕
Azure Cosmos DB (enriched schema / page index)
    ↕
Azure Key Vault (all secrets)
    ↕
Microsoft Entra ID (authentication)
    ↕
Groq API (Llama 3.3 70B — LLM)
```

---

## PHASE 1 — Local Development

### Prerequisites
- Docker Desktop installed
- Python 3.11+
- Git
- A Groq API key (free at console.groq.com)
- An OpenAI API key (for moderation — free endpoint)

### Step 1: Clone and configure
```bash
git clone https://github.com/YOUR_USERNAME/text2sql-tpcds.git
cd text2sql-tpcds
cp .env.example .env.local
```

Edit `.env.local` and fill in:
- `GROQ_API_KEY` — from console.groq.com
- `OPENAI_API_KEY` — from platform.openai.com
- `POSTGRES_PASSWORD` — choose any strong password
- `REDIS_PASSWORD` — choose any strong password
- `QDRANT_API_KEY` — choose any strong password
- `LANGFUSE_POSTGRES_PASSWORD` — choose any strong password
- `LANGFUSE_NEXTAUTH_SECRET` — any 32+ character random string
- `LANGFUSE_SALT` — any random string
- Leave Cosmos DB fields empty for local dev (schema loads from file)

### Step 2: Start services
```bash
make up
# Wait 60 seconds for all services to start
make health   # should show healthy services
```

### Step 3: Load TPC-DS data (takes 10-20 minutes)
```bash
make data-load
```

### Step 4: Generate and upload schema
```bash
make data-index    # generates data/tpcds_page_index.json
# For local dev, Cosmos DB is skipped — schema loads from file
```

### Step 5: Build Qdrant anchor collection
```bash
make data-qdrant
```

### Step 6: Initialize Langfuse prompts
```bash
# First: open http://localhost:3000 and create an account
# Then:
make prompts-init
```

### Step 7: Open the app
- UI: http://localhost:8501
- API docs: http://localhost:8000/docs
- Langfuse: http://localhost:3000

### Step 8: Test a query
In the UI, type: `Total store sales revenue for year 2001`

You should see a result table and the SQL used.
Check Langfuse at http://localhost:3000 to see the full trace.

---

## PHASE 2 — Azure Deployment

### Prerequisites
- Azure account with $200 credit
- Azure CLI installed (`az --version`)
- GitHub account

### GitHub Secrets to add
Go to GitHub repo → Settings → Secrets → Actions → New secret

Add these secrets:
```
AZURE_CREDENTIALS      — JSON from: az ad sp create-for-rbac --sdk-auth
AZURE_KEY_VAULT_URL    — from step 06 output
ACR_LOGIN_SERVER       — from step 05 output
ACR_USERNAME           — from step 05 output
ACR_PASSWORD           — from step 05 output
WEBAPP_NAME            — text2sql-app (or your chosen name)
VM_HOST                — public IP from step 02 output
```

### Step 1: Run Azure infra scripts (in order)
```bash
# From your LOCAL machine:
chmod +x infra/azure/*.sh

bash infra/azure/01_create_resource_group.sh
bash infra/azure/02_create_vm.sh
# Note the VM public IP from the output

# SSH into VM:
ssh azureuser@YOUR_VM_IP
bash infra/azure/03_setup_vm_software.sh
exit  # log out and back in for Docker group

# Back on LOCAL machine:
bash infra/azure/04_create_webapp.sh
bash infra/azure/05_create_container_registry.sh
bash infra/azure/06_create_key_vault.sh
bash infra/azure/07_setup_managed_identity.sh

# Edit 08 with your real values, then:
bash infra/azure/08_load_key_vault_secrets.sh

bash infra/azure/09_create_cosmos_db.sh
# Update Key Vault with Cosmos endpoint and key from output

bash infra/azure/10_setup_entra_id.sh
```

### Step 2: Start VM services
```bash
ssh azureuser@YOUR_VM_IP

# Copy VM docker-compose file
scp infra/vm/docker-compose.services.yml azureuser@YOUR_VM_IP:~/text2sql/

# Create .env file on VM
ssh azureuser@YOUR_VM_IP
cat > ~/text2sql/.env << 'EOF'
POSTGRES_PASSWORD=your_password
REDIS_PASSWORD=your_password
QDRANT_API_KEY=your_key
LANGFUSE_POSTGRES_PASSWORD=your_password
LANGFUSE_NEXTAUTH_SECRET=your_secret_32_chars
LANGFUSE_SALT=your_salt
VM_PUBLIC_IP=YOUR_VM_IP
EOF

cd ~/text2sql
docker compose -f docker-compose.services.yml up -d
docker compose -f docker-compose.services.yml ps
```

### Step 3: Load TPC-DS data on VM
```bash
ssh azureuser@YOUR_VM_IP

pip3 install duckdb psycopg2-binary --break-system-packages

# Copy load script
scp data/load_tpcds.py azureuser@YOUR_VM_IP:~/text2sql/data/

cd ~/text2sql
POSTGRES_PASSWORD=your_password python3 data/load_tpcds.py
```

### Step 4: Upload page index to Cosmos DB
```bash
pip3 install azure-cosmos --break-system-packages

scp data/generate_page_index.py azureuser@YOUR_VM_IP:~/text2sql/data/
scp data/upload_page_index.py azureuser@YOUR_VM_IP:~/text2sql/data/

python3 data/generate_page_index.py
COSMOS_ENDPOINT=... COSMOS_KEY=... python3 data/upload_page_index.py
```

### Step 5: Build Qdrant collection on VM
```bash
pip3 install qdrant-client fastembed --break-system-packages

scp data/sync_qdrant.py azureuser@YOUR_VM_IP:~/text2sql/data/

QDRANT_HOST=localhost QDRANT_API_KEY=your_key python3 data/sync_qdrant.py
```

### Step 6: Deploy via GitHub Actions
```bash
# On your local machine:
git add .
git commit -m "Initial deployment"
git push origin develop   # triggers staging deployment

# After verifying staging works:
git checkout main
git merge develop
git push origin main      # triggers production deployment
```

### Step 7: Initialize Langfuse prompts in production
```bash
# Open Langfuse at http://YOUR_VM_IP:3000
# Create an account and get API keys
# Add to Key Vault:
az keyvault secret set --vault-name text2sql-kv \
  --name langfuse-public-key --value pk-lf-your-key
az keyvault secret set --vault-name text2sql-kv \
  --name langfuse-secret-key --value sk-lf-your-key

# Then from VM, initialize prompts:
# (Once backend container is running on Web App)
curl -X POST https://text2sql-app.azurewebsites.net/admin/prompts/reload \
  -H "Content-Type: application/json" \
  -d '{"confirm": true}'
```

### Step 8: Share with your 5 users
Send them the URL: `https://text2sql-app.azurewebsites.net`

They click it, sign in with their Microsoft work account, and start querying.

---

## Modifying things without redeployment

| What you want to change | How |
|---|---|
| Change a prompt | Edit in Langfuse UI → effective immediately |
| Switch LLM model | Update `LLM_MODEL_NAME` in Web App config |
| Switch LLM provider | Update `LLM_PROVIDER` in Key Vault → 60s |
| Enable rate limiting | Set `RATE_LIMIT_ENABLED=true` in Web App config |
| Update a secret | Update in Key Vault → 60s refresh |
| Clear query cache | POST /admin/cache/clear |
| Refresh schema | POST /admin/schema/reload |

---

## Cost Summary (monthly)
```
Azure VM B2S:                    ~$36
Azure Web App B1:                ~$13
Azure Container Registry Basic:  ~$5
Azure Key Vault:                 ~$0
Azure Cosmos DB (free tier):     ~$0
Groq API (paid tier, 100q/day):  ~$15
OpenAI moderation:               $0
Total:                           ~$69/month
```

All within $200 credit for 30 days.

---

## Troubleshooting

**Backend won't start**
Check: `docker compose logs backend`
Usually: missing env var or Redis/PostgreSQL not ready

**SQL always returns 0 rows**
Check Qdrant anchors: run `make data-qdrant` again
Check Cosmos DB schema: run `make data-cosmos`

**Groq rate limit hit**
Check Groq console for usage. Upgrade to paid tier ($10/month adds ~10x quota)

**Langfuse shows no traces**
Check LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in `.env.local`
Check Langfuse is running: `docker compose ps langfuse`

**Entra ID login fails**
Verify redirect URI in App Registration matches exactly:
`https://text2sql-app.azurewebsites.net/.auth/login/aad/callback`
