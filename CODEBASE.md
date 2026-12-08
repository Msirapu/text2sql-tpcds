# Text2SQL TPC-DS — Codebase Reference

This document explains the entire codebase for someone who has never seen it: what it does, how the pieces fit together, and the actual logic inside each module (verified against source, not inferred from names).

---

## 1. Project Overview

This is a natural-language-to-SQL application over a TPC-DS retail data warehouse (PostgreSQL, ~2.75M store sales line items, ~1.4M catalog sales, ~720K web sales, 100K customers, 18K items, 12 stores, years 1998–2003). A user types a plain-English question in a Streamlit chat UI; a FastAPI backend runs it through a multi-phase retrieval-and-generation pipeline (schema navigation → semantic anchor resolution → reranking → SQL generation → self-healing execution) and returns the SQL, the result rows, and a natural-language answer.

There are two personas/tabs in the UI:
- **Business tab** — read-only analytical questions ("total store revenue in 2001"). Never mutates data.
- **Technical (Analyst) tab** — natural-language schema editing: create tables/columns/views, preview aggregate queries as candidate views, drop tables. Every DDL change is shown as literal SQL and requires explicit confirmation before executing.

The system is designed to be schema-agnostic in its retrieval/generation logic (no table names hardcoded in prompts or code — everything is driven by a JSON schema tree) even though it currently only points at the 24-table TPC-DS schema plus whatever tables an analyst adds at runtime.

---

## 2. Architecture

### 2.1 Request flow (Business /query)

```mermaid
sequenceDiagram
    participant UI as Streamlit UI
    participant API as FastAPI /query
    participant PIPE as orchestrator.run_pipeline
    participant GUARD as input_guard
    participant INTENT as intent_classifier
    participant PLAN as planner
    participant EXEC as executor.execute_sub_question
    participant TA as Track A (schema)
    participant TB as Track B (Qdrant anchors)
    participant RR as reranker
    participant GEN as sql_generator
    participant HEAL as repair (self-healing loop)
    participant DB as PostgreSQL

    UI->>API: POST /query {question, session_id}
    API->>PIPE: run_pipeline(...)
    PIPE->>GUARD: validate_input (sanitize, injection, moderation)
    PIPE->>INTENT: classify_intent (SQL_RETRIEVAL / METADATA_DISCOVERY / CHITCHAT / UNCLEAR)
    Note over INTENT: non-SQL intents answered directly, pipeline stops here
    PIPE->>PIPE: cache lookup (Redis, skip if bypass_cache)
    PIPE->>PLAN: plan_query (SIMPLE / SEQUENTIAL / PARALLEL_MERGE / MIXED)
    loop each sub-question
        PIPE->>EXEC: execute_sub_question
        EXEC->>TA: get_relevant_schema (LLM tree nav + FK expansion)
        EXEC->>TB: resolve_semantic_anchors (hybrid BM25+dense search)
        EXEC->>RR: rerank_combined_context (cross-encoder top-K)
        EXEC->>GEN: generate_sql (blueprint -> SQL)
        EXEC->>HEAL: execute_with_healing
        HEAL->>DB: AST-checked SELECT
        DB-->>HEAL: rows or error
        HEAL->>HEAL: critic + repair loop (up to max_repair_attempts)
        HEAL-->>EXEC: final rows/sql/error
    end
    PIPE->>PIPE: merge_results (deterministic, no LLM) if PARALLEL_MERGE
    PIPE->>PIPE: output guardrails (PII masking)
    PIPE-->>API: QueryResponse
    API-->>UI: JSON
```

### 2.2 Docker services (`docker-compose.yml`)

| Service | Image | Purpose |
|---|---|---|
| `postgres` | postgres:15-alpine | TPC-DS data (24 base tables + analyst-created tables) |
| `qdrant` | qdrant/qdrant | Track B semantic anchor vector store |
| `redis` | redis:7-alpine | Query cache (5 min TTL) + session/conversation history (1 hr TTL) + token usage counters |
| `langfuse_postgres` + `langfuse` | postgres:15-alpine / langfuse/langfuse:2 | Observability/tracing platform (self-hosted) |
| `backend` | built from `backend/Dockerfile` | FastAPI app, port 8000 |
| `ui` | built from `ui/Dockerfile` | Streamlit app, port 8501 |

Backend and UI containers load environment variables from **`.env.local`**, not `.env` (see `docker-compose.yml:134,165` — `env_file: .env.local`). Editing `.env` has no effect on the running containers; only `.env.local` is read. After changing `.env.local`, a plain `docker compose restart <svc>` does **not** re-read env files — you must run `docker compose up -d <svc>` to force a recreate.

`infra/vm/docker-compose.services.yml` is a parallel compose file for deploying just the stateful services (postgres/qdrant/redis/langfuse) on a standalone Azure VM, separate from the backend/UI containers — used in the Azure deployment topology where backend/UI run elsewhere (Web App) and point at the VM's services.

### 2.3 Settings / secrets flow

`backend/config/settings.py` loads a `Settings` dataclass from environment variables with a 60-second in-memory TTL cache. In `production`/`staging` environments, `backend/config/key_vault.py` fetches secrets from Azure Key Vault via Managed Identity and overrides the env-var values (mapped in `_merge_key_vault_secrets`). In `local`, only env vars are used. This means **changing a Key Vault secret takes effect within 60 seconds with no redeploy**, and the `/admin/settings/reload` endpoint can force an immediate refresh.

---

## 3. Directory & File Map

```
backend/
  main.py                        FastAPI app: lifespan startup, middleware, route registration
  analyst/
    ddl_generator.py             NL -> DDL intent classification + draft DDL (LLM)
    ddl_guard.py                 Strict allowlist validator for analyst-generated DDL
    schema_sync.py                Introspects live DB, syncs schema_index.json + Qdrant after DDL apply
  api/
    middleware/
      error_handler.py           Global exception -> clean JSON error handlers
      rate_limiter.py            Redis sliding-window rate limiting (disabled by default)
      request_logger.py          Structured JSON request/response logging
    models/
      request.py                 Pydantic request models (QueryRequest, AdminCacheRequest, ...)
      response.py                Pydantic response models (QueryResponse, HealthResponse, ...)
    routes/
      query.py                   POST /query — main entry point, Entra ID identity extraction
      health.py                  GET /health — checks Postgres/Redis/Qdrant/Langfuse/Cosmos
      admin.py                   GET /history/{id}, POST /admin/cache|prompts|schema|settings reload
      usage.py                   GET /usage/tokens — aggregated token usage stats
      schema.py                  GET /schema/graph — schema tree as ER-diagram-friendly graph
      analyst.py                 POST /analyst/preview, /analyst/apply, GET /analyst/history/{id}
  config/
    settings.py                  Settings dataclass, env-var loading, 60s cache, Key Vault merge
    key_vault.py                 Azure Key Vault client (Managed Identity)
    __init__.py                  Re-exports get_settings/invalidate_settings_cache/get_all_secrets
  data/
    schema_index.json            PageIndex schema tree (source of truth for Track A navigation)
    tpcds_page_index.json        (older/alt copy of the page index)
  execution/
    ast_check.py                 SQL AST validation: SELECT-only + table allowlist (sqlglot)
    db_executor.py                asyncpg connection pool + query execution + error classification
    ddl_executor.py               Executes analyst DDL (post-guard) with longer timeout; DROP+backup
  generation/
    sql_generator.py             Builds system prompt + calls LLM to produce SQL from blueprint
    repair.py                    Critic + repair LLM calls; execute_with_healing() self-healing loop
  guardrails/
    input_guard.py                Sanitization, prompt-injection regex detection, OpenAI moderation
    output_guard.py               PII masking (email/phone/SSN/credit card), result sanity checks
  llm/
    client.py                    Unified call_llm() for Groq/OpenAI, JSON extraction, rate-limit retry, per-request token accumulator
  memory/
    cache.py                     Redis query-result cache (5 min TTL) + client factory
    session.py                   Redis conversation history (1 hr TTL), session id management
    token_usage.py                Redis daily/weekly/monthly token usage counters
  observability/
    langfuse_client.py            Langfuse tracing: PipelineTrace, PhaseSpan context managers
  pipeline/
    orchestrator.py               run_pipeline() — the top-level state machine for one query
    planner.py                    plan_query() — deterministic multi-question detection + LLM planning
    executor.py                   execute_sub_question() — full per-sub-question retrieval+gen+exec pipeline
    merger.py                     merge_results() — deterministic (no-LLM) packaging of PARALLEL_MERGE results
    intent_classifier.py          classify_intent() — SQL_RETRIEVAL / METADATA_DISCOVERY / CHITCHAT / UNCLEAR
    error_messages.py             translate_pipeline_error() — internal errors -> user-safe messages
  prompts/
    manager.py                    Langfuse prompt registry fetcher — NOTE: orphaned, see §8
  retrieval/
    track_a.py                    PageIndex schema retrieval: LLM tree nav + FK relationship expansion
    track_b.py                    Qdrant hybrid (BM25+dense) semantic anchor search
    reranker.py                   Cross-encoder reranking with core-table protection + top-K filtering
  requirements.txt
  Dockerfile
  _test_business.py               Ad hoc HTTP test script against live backend (Business tab)
  _test_technical.py              Ad hoc HTTP test script against live backend (Analyst tab)

ui/
  app.py                         Streamlit app: chat UI (Business tab) + ER diagram/DDL assistant (Analyst tab)
  Dockerfile
  requirements.txt
  .streamlit/                    Streamlit config (theme etc.)

data/
  load_tpcds.py                  Generates TPC-DS SF=1 data via DuckDB, loads into PostgreSQL (run on VM)
  generate_page_index.py         Hand-authored PageIndex schema tree -> tpcds_page_index.json
  sync_qdrant.py                 Bulk-loads curated semantic anchors into Qdrant
  load_facts.py, load_inventory.py, load_main.py   Alternate/partial loaders (fact tables, inventory, etc.)
  upload_page_index.py           Uploads the page index to Cosmos DB
  tpcds_page_index.json          Generated schema tree output

infra/vm/
  docker-compose.services.yml    Stateful services (Postgres/Qdrant/Redis/Langfuse) for standalone VM deploy

.github/workflows/
  deploy-production.yml, deploy-staging.yml   CI/CD (currently manual-trigger only per project memory)

Root-level:
  docker-compose.yml             Local all-in-one compose (see §2.2)
  .env / .env.local / .env.example   Env config — see §6, .env.local is authoritative for containers
  TESTING_GUIDE.md                Tester-facing guide: what data exists, what questions work
  SETUP.md                        Setup instructions
  test_*.py, check_cols.py, req.json, test_req.json   Ad hoc root-level scratch/debug scripts (not a formal test suite)
```

---

## 4. Deep Dives Per Module

### 4.1 `pipeline/orchestrator.py` — `run_pipeline()`

The single entry point every query goes through (`backend/api/routes/query.py:104`). Phases, in order:

0. **Input guardrails** (`guardrails/input_guard.validate_input`) — length check, prompt-injection regex, OpenAI moderation (fails open if the moderation API errors).
0.5. **Intent classification** (`pipeline/intent_classifier.classify_intent`) — routes non-data questions (schema questions, chitchat) to a direct LLM-grounded answer, skipping SQL generation entirely. If `UNCLEAR`, returns a clarifying question instead of guessing.
1. **Cache lookup** (Redis, `memory/cache.get_cached_result`) — skipped if `bypass_cache=True`.
2. **Planner** (`pipeline/planner.plan_query`) — decides `SIMPLE` / `SEQUENTIAL` / `PARALLEL_MERGE` / `MIXED` and produces sub-questions. A **deterministic pre-check** (`_detect_independent_questions`, regex-based: `q1)/q2)` markers, numbered lists, multiple `?`-terminated clauses) runs before any LLM call, specifically to avoid a truncated LLM planner response silently degrading a multi-question request into a single SIMPLE query (`planner.py:80-89`).
2.5. **Second cache check** — if the planner resolved the question differently (reference resolution), check cache again under the resolved text.
3. **Execute sub-questions** — SIMPLE runs one; SEQUENTIAL runs each with prior results injected as context, stopping at `is_final_answer`; PARALLEL_MERGE/MIXED runs independent sub-questions **sequentially with a 5-second sleep between them** (`orchestrator.py:462-465`) — explicitly *not* `asyncio.gather()`, to stay under Groq's TPM/RPM limits.
4. **Result merger/packaging** — for PARALLEL_MERGE, `pipeline/merger.merge_results()` is deterministic (no LLM call): each sub-question's rows stay in a separate `sub_results` list, never flattened into one table. For SIMPLE/SEQUENTIAL, the final sub-question's result is used directly.
5. **Output guardrails** (`guardrails/output_guard.validate_output`) — PII masking, applied per-sub-result for PARALLEL_MERGE (never on a flattened set).
6. **Answer text construction** — distinguishes a genuine pipeline failure from a legitimate "0 rows" success (`orchestrator.py:770-774`: `is_real_failure` is only true if there's a non-empty error that isn't literally `"No results"`). This was a deliberate fix — previously any 0-row result was silently reported as `status: success`, masking real failures.
7. **Cache write** — only for non-decomposed, error-free, zero-repair results (`orchestrator.py:901-906`), under both the resolved and original question text.
8. **Session save** (`memory/session.append_turn`) and Langfuse trace finalization.

### 4.2 `pipeline/intent_classifier.py`

Classifies each question into `SQL_RETRIEVAL | METADATA_DISCOVERY | CHITCHAT | UNCLEAR` before running any SQL pipeline. For `METADATA_DISCOVERY` ("how many tables do you have"), the LLM answers directly but is **grounded strictly in a computed schema listing** injected into the prompt (`_format_schema_context`) — including a pre-computed `Total tables: N` fact, specifically so the model doesn't have to count list items itself (a documented source of small hallucinated errors, see the module docstring). If the model isn't confident, or the metadata question can't be answered from the listing, intent comes back `UNCLEAR` with a `clarifying_question` rather than a guess. Uses `track_a.fetch_schema_from_cosmos()` — the *same* tree Track A navigates, so it reflects analyst-created tables too.

`_collect_leaves()` here (and duplicated in `track_a.py`, `schema.py`, `ddl_generator.py`, `schema_sync.py`) tests `"columns" in node` to identify a real table, rather than "has no children" — an empty domain container (all its analyst-created tables dropped) would otherwise be miscounted as a phantom table. This was a real bug found and fixed (see comments in each copy).

### 4.3 `pipeline/error_messages.py`

`translate_pipeline_error()` maps internal error strings (`SYNTAX_ERROR:`, `UNDEFINED_TABLE:`, `CONNECTION_LIMIT:`, `"security check failed"`, `"logic flaw"`, `"max attempts exceeded"`, etc.) to plain-language, non-leaking messages. Shared by both the read-only query pipeline and the DDL execution path. Always falls back to a generic message rather than ever passing a raw internal string to the UI.

### 4.4 `retrieval/track_a.py` — Schema retrieval (PageIndex-style)

Three-phase, schema-agnostic (no table/column names hardcoded in logic or prompts):

1. **LLM tree navigation** (`navigate_tree`) — LLM sees only a compact nav summary (titles + short summaries, ~1,150 tokens) and returns `node_ids` of core tables. Retries once on empty/unparseable response; extracts partial node_ids from truncated JSON via regex before giving up; raises on total failure (no silent degraded fallback — the pipeline fails cleanly instead of returning wrong results).
2. **Relationship expansion** (`expand_by_relationships`, 0 LLM tokens) — for each LLM-selected table, follows its declared FK `relationships` dict and adds every directly related table as a candidate. This is what lets the reranker/blueprint include join tables the LLM navigator didn't explicitly pick.
3. **Core table tracking** — LLM-selected tables are marked `_core_tables` and protected from pruning in the reranker step (`reranker.py`).

Schema tree loads from Cosmos DB if configured, else from `backend/data/schema_index.json` (checked at three candidate paths for different deployment contexts), cached in a module-level global until `invalidate_schema_cache()` is called (e.g., after an analyst DDL apply).

### 4.5 `retrieval/track_b.py` — Semantic anchor search

Resolves natural-language terms to literal DB values ("Electronics category" → `i_category = 'Electronics'`). Pipeline: FastEmbed dense vectors (`BAAI/bge-small-en-v1.5`) + BM25 sparse vectors, both run against Qdrant with RRF fusion, optionally filtered to Track A's selected tables (falls back to unfiltered search if the filtered pool returns fewer than 3 candidates), then a cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`) reranks the top 12 down to `track_b_match_limit` (default 6), dropping any below `reranker_threshold` (default -4.0).

### 4.6 `retrieval/reranker.py` — Combined context reranking

Explicitly documents *why* it uses **top-K selection with core-table protection** instead of an absolute score threshold: cross-encoder scores for structured schema metadata compress into a narrow 1-2 point band, making any fixed threshold unreliable. `DEFAULT_SCHEMA_TOP_K = 5`, `DEFAULT_ANCHOR_TOP_K = 6`. Core tables (Track A's LLM-selected set) always survive regardless of score; non-core (relationship-expanded) tables compete for the remaining slots.

### 4.7 `pipeline/executor.py` — `execute_sub_question()`

Runs the full 7-phase pipeline for one sub-question (see docstring at top of file): Track A → Track B → reranker → `_build_sql_blueprint()` (deterministic string assembly, no LLM — tables/grain/key columns/join conditions/literal translations) → `generate_sql()` → `execute_with_healing()`. Also runs `_detect_blueprint_leak()` after generation: a regex scan of `FROM`/`JOIN` clauses checking whether the generated SQL references any table outside the blueprint — a signal the LLM answered from memorized training data rather than the retrieved context. Logged but non-blocking.

### 4.8 `generation/sql_generator.py` and `generation/repair.py`

`sql_generator.py` builds a system prompt from `settings.sql_dialect`/`settings.domain_description` (both unset in current config, so it falls back to generic "SQL" / "the connected database" — meaning the deployment-specific rules actually live in the blueprint, not this file). Encodes universal SQL rules (natural-key display columns, `COUNT(DISTINCT ...)` semantics, LEFT vs INNER join reasoning for rate/ratio denominators, decimal casting for ratios).

`repair.py::execute_with_healing()` is the self-healing loop: for each attempt (up to `settings.max_repair_attempts`, default 4) — AST validate → execute → if 0 rows, treat as `SEMANTIC_EMPTY_SET` and repair; if rows returned, run a semantic critic LLM call (`run_critic`) checking join/filter/aggregation correctness; if critic flags a logic flaw, repair. Full `sql_history` (every prior failed attempt) is passed to each repair call so the model doesn't regenerate the same broken query.

### 4.9 `execution/ast_check.py` and `execution/db_executor.py`

`ast_check.validate_sql()` — hard security gate using `sqlglot`: only `Select/Union/Intersect/Except` statement types allowed (blocks all DDL/DML), and all referenced real tables (CTE aliases excluded) must be in the Track-A-derived allowlist. `db_executor.execute_query()` runs via an `asyncpg` connection pool (min 2, max 10, 60s command timeout), auto-appends `LIMIT max_rows` if missing, and classifies exceptions into typed error strings (`SYNTAX_ERROR:`, `UNDEFINED_TABLE:`, `UNDEFINED_COLUMN:`, `CONNECTION_LIMIT:`, `EXECUTION_ERROR:`) that `error_messages.py` later translates.

### 4.10 `analyst/` — NL-driven schema editing

A parallel flow reusing Business-pipeline infrastructure (LLM client, connection pool, guardrails, session memory) but never the SELECT-only execution path, since it deliberately mutates schema.

- **`ddl_generator.py`** — classifies an analyst request into `create_table | add_column | compute_preview | drop | unknown`. `compute_preview` (aggregated/grouped requests) is deliberately **not** turned into DDL — it's handed to the existing `execute_sub_question()` pipeline exactly like a Business query, and only "attach as view" produces new DDL later. For `create_table`, also drafts `metadata_questions` the analyst must answer before the table is cataloged (feeds the search index).
- **`ddl_guard.py`** — a *stricter, separate* validator from `ast_check.py`: exactly one statement (rejects statement stacking outright), allowlists only `CREATE TABLE/VIEW`, `ALTER TABLE ADD/DROP COLUMN`, `DROP TABLE/VIEW`, never `CASCADE`. `GENERATED ALWAYS AS (expr) STORED` columns get special regex-based handling because sqlglot's postgres dialect can't parse the trailing `STORED` keyword (collides with Hive's `STORED AS <format>` syntax) — the expression inside the parens is parsed separately and checked for subqueries/aggregates/window functions/cross-table references.
- **`schema_sync.py`** — after a successful DDL apply: `introspect_table()` reads real structure from `pg_catalog` (never trusts the LLM for structural facts); `check_inbound_references()` checks **both** real Postgres FK constraints AND the curated `schema_index.json` relationships dict before allowing a DROP, because this TPC-DS database has **zero enforced FK constraints** (verified: `pg_constraint WHERE contype='f'` returns 0 despite 87 primary keys) — relationships are only documented in the curated tree; `sync_schema_tree()` merges a new node into `schema_index.json` under a dedicated "Technical-Created Tables" domain (atomic write via temp-file + `os.replace()`) and invalidates Track A's cache immediately; `sync_qdrant_anchors()` incrementally upserts anchors for low-cardinality text columns (never a full collection recreate).

### 4.11 `memory/` — Redis-backed cache and session state

`cache.py` — query result cache, key = `SHA256(question.lower() + schema_version)`, 5 min TTL. `session.py` — conversation history as a flat list of `{role, content, ...}` turns (ChatGPT-style), key `session:{user_id}:{session_id}`, 1 hr TTL refreshed on each append, capped to `max_conversation_history * 2` entries. `token_usage.py` — records per-query token counts into calendar-boundary Redis hash keys (`token:daily:YYYY-MM-DD`, `token:weekly:YYYY-Www`, `token:monthly:YYYY-MM`) using `EXPIRE ... NX` so incrementing mid-period never resets the TTL; powers the UI's usage dashboard (`/usage/tokens`).

### 4.12 `llm/client.py`

Single `call_llm()` entry point for both Groq and OpenAI. Two notable design choices, both explained in the module docstring:
- **No `json_mode` by default** — Groq's `json_mode=True` returns a 400 error on truncated output; without it, the code gets the partial response and can extract gracefully via `extract_json()` (progressively shrinks the string from the end until it parses).
- **Per-call `max_tokens`**, not a single global — avoids counting unused budget against Groq's TPM limit.
- **Rate-limit retry** — parses the exact wait time out of Groq's error message (`"try again in 30m39.456s"`) and sleeps that long before retrying, up to 5 attempts; server errors (500/502/503) get exponential backoff instead.
- **Token accounting** uses a `contextvars.ContextVar`, not a plain module global — so concurrent async requests each get an isolated running total even though every LLM call (planner, nav, SQL gen, critic, repair) funnels through the same function.

### 4.13 `observability/langfuse_client.py`

`PipelineTrace` / `PhaseSpan` context managers wrap the entire pipeline and each phase respectively, recording inputs/outputs/events/LLM generations to Langfuse. Every internal call is wrapped in try/except and logs-only on failure — tracing failures never break the pipeline.

### 4.14 `ui/app.py` — Streamlit UI

Single-file Streamlit app with two tabs via `st.tabs`. Business tab (`render_business_tab`) is a standard chat loop against `POST /query`, storing full response objects in `st.session_state.messages` for re-render. Result rendering (`render_bot_response`) has defensive normalization for `sub_question_results` (accepts both list and dict-keyed shapes, tolerates a nested `"result"` wrapper) and explicitly never falls through to single-result rendering when `sub_results` is present, keeping PARALLEL_MERGE answers as separate tables. Analyst tab renders a self-contained Cytoscape.js ER diagram (fetched from `/schema/graph`, entirely client-side JS embedded via `components.html`) alongside a chat-driven DDL assistant that stages a `analyst_pending` action (view attach or DDL execute, with typed-confirmation for DROP) before calling `/analyst/apply`.

### 4.15 `data/load_tpcds.py`

Standalone script (run manually on the Azure VM, not part of the container build) that generates TPC-DS SF=1 data via DuckDB's `dsdgen` extension in-memory, creates all 24 tables plus a `schema_index` table in PostgreSQL, and bulk-loads via batched `executemany` (10K rows/batch), dimension tables first then fact tables. Idempotent via `TRUNCATE ... CASCADE` before each table load.

### 4.16 `data/generate_page_index.py` and `data/sync_qdrant.py`

`generate_page_index.py` is the **hand-authored source of truth** for the original 8-domain, 24-table PageIndex tree (titles, summaries, grain warnings, column keys/descriptions, relationships) — this is what seeds `schema_index.json`. `sync_qdrant.py` bulk-loads a curated `ANCHORS` list (~50 hand-picked NL-phrase → literal-value mappings: categories, revenue measures, date attributes, demographics, promotion flags) into Qdrant with dense+sparse vectors.

---

## 5. Data

- **Source of truth for retrieval**: `backend/data/schema_index.json` — the tree Track A navigates. Loaded from Cosmos DB in production (if configured) or this file locally, cached in-process, invalidated on analyst DDL changes.
- **`schema_index.json` structure**: `{schema_id, schema_version, description, tree: {node_id:"root", title, summary, nodes: [8 domain nodes, each containing table leaf nodes]}, navigation_summary, ...}`. A leaf (real table) node always has a `columns` dict — this is the load-bearing distinguishing feature used throughout the codebase (`_collect_leaves`/`_collect_leaf_nodes`) to tell a table apart from an empty domain container.
- **`data/tpcds_page_index.json`** appears to be an older/alternate generated copy, separate from `backend/data/schema_index.json` which is what the running backend actually reads.

---

## 6. Config & Environment

Full variable list in `.env.example`. Key groups: `ENVIRONMENT` (local/staging/production), LLM (`GROQ_API_KEY`, `LLM_PROVIDER`, `LLM_MODEL_NAME`), `POSTGRES_*`, `COSMOS_*` (schema tree in staging/prod), `QDRANT_*`, `REDIS_*`, `LANGFUSE_*`, `AZURE_TENANT_ID`/`AZURE_CLIENT_ID` (Entra ID user identity extraction), pipeline tuning (`MAX_REPAIR_ATTEMPTS`, `RERANKER_THRESHOLD`, `RERANKER_SCHEMA_TOP_K`, `RERANKER_ANCHOR_TOP_K`, `TRACK_B_MATCH_LIMIT`, `MAX_CONVERSATION_HISTORY`, `SQL_DIALECT`, `DOMAIN_DESCRIPTION`, `SCHEMA_DOC_ID`), rate limiting (disabled by default), guardrails (`CONTENT_MODERATION_ENABLED`, `PII_DETECTION_ENABLED`, `INPUT_MAX_LENGTH`), `CORS_ALLOWED_ORIGINS` (comma-separated allowlist, defaults to the local Streamlit UI's own origin), `AZURE_APP_CONFIG_ENDPOINT` (staging/prod only — non-secret pipeline tuning values, hot-reloadable within 60s, see `config/app_config.py`).

**`.env` vs `.env.local`**: containers only read `.env.local` (`docker-compose.yml:134,165`). `.env` and `.env.example` exist but are not wired into the compose file's `env_file` directives — editing `.env` has no runtime effect.

**Restart behavior**: `docker compose restart <svc>` does not reload `.env.local`; use `docker compose up -d <svc>` after any env change.

---

## 7. How to Run / Test

Per `TESTING_GUIDE.md` and `SETUP.md`: `docker compose up -d` brings up all 6 services locally. The Business tab is read-only NL querying; the Technical tab is schema exploration + DDL editing with mandatory confirmation. Data covers 1998–2003 only — questions outside that range correctly return empty results (not a bug).

Ad hoc test scripts:
- `backend/_test_business.py`, `backend/_test_technical.py` — stdlib-only (`urllib`) scripts that hit the **live running backend** over HTTP (`http://localhost:8000`), pacing requests with `time.sleep(4)` between calls to avoid cascading Groq rate limits. Not a pytest suite — run directly with `python3 backend/_test_business.py`. Structured as `check(test_id, description, condition, detail)` assertions printed as PASS/FAIL.
- Root-level `test_*.py`, `check_cols.py`, `test_req.json`, `req.json` — appear to be scratch/debug scripts from development, not a maintained test suite; no test framework (pytest, unittest) is configured in `requirements.txt`.

There is no automated CI test run — `.github/workflows/deploy-production.yml` / `deploy-staging.yml` exist but (per project history) auto-trigger is currently disabled pending infra.

---

## 8. Known Gaps / In-Progress Items

**Verified wired-in** (imported and actually invoked in the live request path):
- `backend/pipeline/intent_classifier.py` — imported directly in `orchestrator.py:64`, called at Phase 0.5 of every query.
- `backend/pipeline/error_messages.py` — imported in `orchestrator.py:63` and `analyst.py`/`ddl_executor` call sites; used to translate every user-facing error.
- `backend/analyst/*`, `backend/api/routes/analyst.py` — registered in `main.py:134` (`app.include_router(analyst.router, ...)`) and fully connected end-to-end (preview → guard → apply → schema_sync).
- `backend/api/routes/schema.py`, `usage.py` — both registered in `main.py:133,132` and consumed by `ui/app.py` (`/schema/graph` for the ER diagram, `/usage/tokens` for the dashboard).
- `backend/execution/ddl_executor.py` — imported by `api/routes/analyst.py` (`execute_ddl`, `execute_drop_with_backup`) and `analyst/schema_sync.py` isn't its caller directly, but the apply route is.
- `backend/memory/token_usage.py` — imported by `pipeline/orchestrator.py` (`record_query_tokens`, called at every pipeline exit) and `api/routes/usage.py`.

**Resolved this session** (previously documented here as gaps — kept for history, now fixed and verified live):
- **`backend/prompts/manager.py`** is now load-bearing. Every prompt-consuming module (`planner.py`, `intent_classifier.py`, `sql_generator.py`, `generation/repair.py`, `analyst/ddl_generator.py`, `analyst/schema_sync.py`) calls `await get_prompt("<name>")` at request time instead of using a hardcoded module constant. `_prompt_cache` now has a 60s TTL (mirrors `settings.py`'s Key Vault cache pattern) instead of no expiry at all. The registry's hardcoded defaults were rewritten to match each call site's *actual* current prompt text exactly (they'd drifted from what the real code sent), plus 3 new entries (`ddl_generator_prompt`, `schema_metadata_draft_prompt`, `qdrant_anchor_prompt`) for callers that weren't in the registry before. `/admin/prompts/reload` now does something meaningful. Verified live: editing a prompt in Langfuse changes pipeline behavior within 60s (or immediately via the reload endpoint).
- `settings.sql_dialect`, `settings.domain_description`, and `settings.schema_doc_id` (`retrieval/track_a.py:62`, a third instance not previously documented here) are now real `Settings` fields, hot-reloadable via Azure App Configuration (see below) — the `getattr(settings, "x", default)` fallback pattern is gone.
- `settings.reranker_margin` dead plumbing removed entirely — `reranker.py`'s `rerank_combined_context()` now takes a real `settings` param and reads `settings.reranker_schema_top_k` / `settings.reranker_anchor_top_k` (new real fields, also hot-reloadable via App Configuration) in place of the old hardcoded `DEFAULT_SCHEMA_TOP_K`/`DEFAULT_ANCHOR_TOP_K` module constants.
- **New: `backend/config/app_config.py`** — Azure App Configuration client, same shape as `key_vault.py`, merged into `Settings` via `_merge_app_config_settings()` (generic, reflection-based over `dataclasses.fields(Settings)`) on the same 60s cache cycle as Key Vault. Lets any `Settings` field — LLM model/temperature/max_tokens, reranker top-K, `max_repair_attempts`, etc. — change in production without a redeploy.
- **CORS tightened** — `allow_origins=["*"]` → a real allowlist read from `CORS_ALLOWED_ORIGINS` (default: the local Streamlit UI's own origin); `allow_credentials` → `False` (nothing in this app uses cookie-based auth, so credentialed wildcard CORS was serving no purpose while being the dangerous half of that combination).
- **`ast_check.py` now fails closed** if `sqlglot` is missing (`return False, ...`, matching `ddl_guard.py`'s existing behavior) instead of silently skipping all SQL validation. Also fixed a real, separate bug found while adding tests: `sqlglot.parse("")` returns `[None]` (truthy, non-empty), so the old `if not statements:` check never caught empty/whitespace-only SQL — it fell through to `return True, "OK"`. Now filters `None` entries before that check.
- `max_results` is now actually honored end-to-end (previously always silently used a hardcoded 200 regardless of what was requested — `execute_sub_question()` had no `max_results` parameter at all). Truncation is now detected (fetch `limit+1`, not `limit`) and surfaced honestly in `answer_text` instead of being silent.

**Still true**:
- **Content moderation** — per prior session notes, `CONTENT_MODERATION_ENABLED` is currently disabled in the live `.env.local` deployment even though the code defaults to `true` and is fully implemented (`guardrails/input_guard.py::check_content_moderation`).

**New this session — automated tests + CI/CD**:
- `backend/tests/unit/` — pytest suite covering deterministic logic with no live services/API keys (AST/DDL security validation, PII masking, error-message translation, the planner's deterministic multi-question detector, result merging, the App-Configuration merge, prompt-fallback resolution). `backend/tests/e2e/` — pytest-ified live smoke tests (marked `e2e`, excluded from a plain local `pytest` run via `pyproject.toml`).
- `.github/workflows/ci.yml` — lint + unit tests on every push/PR; live E2E against staging gated to pushes on `develop` only.
- `.github/workflows/deploy.yml` (replaces `deploy-staging.yml`/`deploy-production.yml`) — `workflow_dispatch`-only, zero-downtime via Azure Container Apps' multi-revision traffic shifting: new revision deployed at 0% traffic, smoke-tested directly, only then cut over to 100%.
- `infra/azure/*.sh` rewritten for a Container Apps + managed-Postgres topology (see `SETUP.md`) — the old single VM (Postgres+Qdrant+Redis+Langfuse) and Web App B1 are retired.
