# Text2SQL TPC-DS — Complete Setup Guide

## What you are building
Natural language → PostgreSQL SQL pipeline for TPC-DS retail analytics,
sized for up to 100 concurrent users with no single point of failure.
Users sign in with Microsoft work accounts.

**Groq rate limits, not Azure compute, are the real ceiling on
concurrent throughput** — the orchestrator deliberately serializes
sub-question LLM calls to stay under Groq's TPM/RPM limits
(`pipeline/orchestrator.py`). Autoscaling the backend does not lift
that ceiling. Genuinely supporting 100 concurrent users end-to-end
will likely need a higher Groq tier (or provisioned throughput /
another LLM provider) — a separate, necessary step from anything
below.

---

## Architecture
```
Azure Container Apps Environment
  ├─ ui         (external ingress — user-facing)
  ├─ backend    (internal ingress only — ui calls it server-side,
  │              never from browser JS; autoscales on HTTP concurrency)
  ├─ langfuse   (external ingress — you log in here to create/edit/
  │              test prompts, which the backend then picks up
  │              automatically within 60s, no redeploy)
  ├─ redis      (internal ingress, persistent Azure Files volume)
  ├─ qdrant     (internal ingress, persistent Azure Files volume)
  └─ langfuse-postgres (internal ingress, persistent Azure Files volume)
    ↕
Azure Database for PostgreSQL Flexible Server (zone-redundant HA)
  — the one hard dependency everything else fails without, so it's
    the one component that gets a real managed HA tier
    ↕
Azure Cosmos DB (enriched schema / page index)
    ↕
Azure Key Vault (secrets) + Azure App Configuration (non-secret,
  hot-reloadable tunables: LLM model/temperature, reranker top-K,
  repair attempts, etc. — see backend/config/app_config.py)
    ↕
Microsoft Entra ID (authentication, on the backend Container App)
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

Nothing in this phase costs money or touches Azure until you actually
run these scripts / trigger the deploy workflow — this is all prepared
in advance so that when you're ready, it's a single command.

**This deployment is funded by the $200 / 30-day Azure free trial
credit**, not an always-free tier — see the Cost Summary below for
why that distinction matters here: at this sizing, the credit likely
runs out before day 30 if the app runs continuously.

### Prerequisites
- Azure **free trial** subscription (not just any subscription — the
  $200/30-day credit specifically)
- Azure CLI installed (`az --version`)
- GitHub account

### GitHub Secrets to add
Go to GitHub repo → Settings → Secrets and variables → Actions → New secret

```
AZURE_CREDENTIALS          — JSON from: az ad sp create-for-rbac --sdk-auth
AZURE_KEY_VAULT_URL        — from step 06 output
AZURE_APP_CONFIG_ENDPOINT  — from step 03 output
ACR_LOGIN_SERVER           — from step 05 output
ACR_USERNAME               — from step 05 output
ACR_PASSWORD               — from step 05 output
GROQ_API_KEY                — used by the live-e2e CI job and deploy smoke tests
STAGING_BACKEND_URL         — the staging backend's FQDN, once deployed (used by CI's live-e2e job)
```

### Step 1: Run Azure infra scripts (in order, from your local machine)
```bash
chmod +x infra/azure/*.sh

# Set up spending alerts FIRST — see the trial math in the Cost
# Summary below before running anything else.
bash infra/azure/00_setup_budget_alert.sh

bash infra/azure/01_create_resource_group.sh
bash infra/azure/02_create_postgres_flexible.sh
# Note the Postgres host from the output

bash infra/azure/03_create_app_configuration.sh
bash infra/azure/04_create_container_apps_env.sh
bash infra/azure/05_create_container_registry.sh
bash infra/azure/06_create_key_vault.sh

# Edit 08 with your real values, then:
bash infra/azure/08_load_key_vault_secrets.sh

bash infra/azure/09_create_cosmos_db.sh
# Update Key Vault with Cosmos endpoint and key from output

# Build and push the first images so 11 has something to deploy:
docker build -t $ACR_LOGIN_SERVER/backend:latest ./backend
docker build -t $ACR_LOGIN_SERVER/ui:latest ./ui
az acr login --name text2sqlacr
docker push $ACR_LOGIN_SERVER/backend:latest
docker push $ACR_LOGIN_SERVER/ui:latest

bash infra/azure/11_deploy_container_apps.sh
# Note the UI, Langfuse, and backend URLs from the output

bash infra/azure/07_setup_managed_identity.sh
bash infra/azure/10_setup_entra_id.sh
```

### Step 2: Load TPC-DS data into the new Postgres Flexible Server
```bash
POSTGRES_HOST=<from step 02 output> \
POSTGRES_PASSWORD=<the password you set> \
python3 data/load_tpcds.py
```

### Step 3: Upload the page index to Cosmos DB
```bash
python3 data/generate_page_index.py
COSMOS_ENDPOINT=<from 09 output> COSMOS_KEY=<from 09 output> \
  python3 data/upload_page_index.py
```

### Step 4: Build the Qdrant anchor collection
```bash
QDRANT_HOST=<qdrant internal FQDN from 11 output> \
QDRANT_API_KEY=<the key you set in 11> \
python3 data/sync_qdrant.py
```

### Step 5: Initialize Langfuse prompts
```bash
# Open the Langfuse URL from 11's output, create an account, get API keys
az keyvault secret set --vault-name text2sql-kv \
  --name langfuse-public-key --value pk-lf-your-key
az keyvault secret set --vault-name text2sql-kv \
  --name langfuse-secret-key --value sk-lf-your-key

python3 -c "import asyncio; from backend.prompts.manager import create_prompts_in_langfuse; asyncio.run(create_prompts_in_langfuse())"
```
This seeds Langfuse with today's real prompts (not stale drafts) as the
starting point — edit them there going forward, and the backend picks
up changes within `PROMPT_CACHE_TTL_SECONDS` (60s), no redeploy. Force
an immediate refresh with `POST /admin/prompts/reload`.

### Step 6: Deploy via GitHub Actions
This only runs on your explicit command — nothing auto-deploys on push.

Go to GitHub repo → Actions → **Deploy** → Run workflow → choose
`staging` or `production`.

This builds+pushes both images, creates a new Container App revision at
0% traffic, smoke-tests that new revision directly, and only then shifts
100% of traffic to it. If the smoke test fails, traffic never moves and
nothing about the live app changes.

### Step 7: Share the URL
Send users the UI URL from step 1's `11_deploy_container_apps.sh` output.
They sign in with their Microsoft work account and start querying.

---

## Modifying things without redeployment

| What you want to change | How |
|---|---|
| Change a prompt | Edit in Langfuse UI → picked up within 60s (or force it: `POST /admin/prompts/reload`) |
| Switch LLM model, temperature, max tokens | Set `text2sql:llm_model_name` etc. in App Configuration → 60s |
| Reranker top-K, repair attempts, track B match limit | Set the matching `text2sql:*` key in App Configuration → 60s |
| Switch LLM provider | Update `LLM_PROVIDER` in Key Vault → 60s |
| Enable rate limiting | Set `text2sql:rate_limit_enabled=true` in App Configuration → 60s |
| Update a secret | Update in Key Vault → 60s refresh |
| Force an immediate settings refresh instead of waiting 60s | `POST /admin/settings/reload` |
| Clear query cache | `POST /admin/cache/clear` |
| Refresh schema | `POST /admin/schema/reload` |

Any `Settings` dataclass field (`backend/config/settings.py`) can be
made hot-reloadable this way — `_merge_app_config_settings()` is
generic and reflection-based, so a new tunable only needs the
dataclass field added, not a code change to the merge logic itself.

---

## Cost Summary (monthly, rough — verify current Azure pricing for your region)
```
PostgreSQL Flexible Server (D2ds_v4, zone-redundant HA): ~$140
Container Apps (backend/ui/langfuse + 3 internal services,
  actual cost scales with usage — this assumes light/moderate
  steady load, not peak 100-concurrent-user load):            ~$60-120
Azure Files (3 small persistent volumes):                     ~$5
Azure Container Registry Basic:                                ~$5
Azure Key Vault:                                                ~$0
Azure App Configuration (free tier):                            ~$0
Azure Cosmos DB (free tier):                                     ~$0
Groq API (paid tier, scales with real usage):                  varies — see the
                                                                  rate-limit note
                                                                  at the top of
                                                                  this doc
OpenAI moderation:                                                $0
Total (excluding Groq):                                    ~$210-270/month
```

This is a materially different cost profile from a single-VM demo
setup — you're paying for zone-redundant HA on the database and
autoscaling compute. If cost matters more than surviving a VM loss,
the "minimum change / lowest cost" option discussed earlier in this
project (keep everything on one VM, just add backups + alerting) is
cheaper; this setup trades that for real resilience and headroom for
100 concurrent users.

### The $200/30-day trial math, explicitly

This deployment is meant to run on the Azure free trial's $200 credit,
**not** an always-free tier. At ~$210-270/month (excluding Groq), that
works out to roughly **$7-9/day** — so the $200 credit realistically
covers **~22-28 days** of continuous operation, not the full 30-day
trial window. `00_setup_budget_alert.sh` sets alerts at 50/80/100% of
$180 so you find out before the credit runs out, not after.

Two ways to handle this:
1. **Accept it** — plan to make a decision (upgrade to pay-as-you-go,
   or tear the deployment down) around day 20-25, once you've had
   enough runway to actually evaluate the app.
2. **Stretch the credit** — run `02_create_postgres_flexible.sh`
   without `--high-availability` (roughly halves the Postgres cost —
   you're trading back some of the VM-down resilience for the trial
   period only) and lower `11_deploy_container_apps.sh`'s
   `--max-replicas` (e.g. backend `10` → `3`, since a trial evaluation
   isn't actually serving 100 concurrent users). Upgrade both back up
   once you're past the trial and on normal billing, if you proceed.

Either way: when the trial subscription's 30 days or $200 elapses
(whichever first), Azure disables billing on the subscription rather
than silently charging a card — resources stop working until you
either upgrade to pay-as-you-go or the trial period resets, so this
fails safe, not into a surprise bill.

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
Verify redirect URI in App Registration matches exactly the backend
Container App's FQDN from `11_deploy_container_apps.sh`'s output:
`https://<backend-fqdn>/.auth/login/aad/callback`
