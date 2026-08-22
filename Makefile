# ============================================================
# Text2SQL TPC-DS — Makefile
# ============================================================

.PHONY: help up down build logs shell test data-load data-index \
        data-qdrant prompts-init clean health

# ── Show available commands ───────────────────────────────────
help:
	@echo "Text2SQL TPC-DS — Available Commands"
	@echo ""
	@echo "  LOCAL DEVELOPMENT"
	@echo "    make up            Start all services (first time)"
	@echo "    make down          Stop all services"
	@echo "    make build         Rebuild Docker images"
	@echo "    make logs          Stream all service logs"
	@echo "    make health        Check health of all services"
	@echo ""
	@echo "  DATA SETUP (run once after 'make up')"
	@echo "    make data-load     Load TPC-DS SF=1 into PostgreSQL"
	@echo "    make data-index    Generate enriched page index"
	@echo "    make data-cosmos   Upload page index to Cosmos DB"
	@echo "    make data-qdrant   Build Qdrant anchor collection"
	@echo "    make prompts-init  Create prompts in Langfuse"
	@echo "    make setup-all     Run all data setup steps"
	@echo ""
	@echo "  DEVELOPMENT"
	@echo "    make shell-backend Shell into backend container"
	@echo "    make shell-ui      Shell into UI container"
	@echo "    make clean         Remove all containers and volumes"

# ── Local development ─────────────────────────────────────────
up:
	@echo "Starting all services..."
	docker compose up -d
	@echo ""
	@echo "Services started:"
	@echo "  Backend:  http://localhost:8000"
	@echo "  UI:       http://localhost:8501"
	@echo "  Langfuse: http://localhost:3000"
	@echo ""
	@echo "If first run, wait 30s then run: make setup-all"

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f

health:
	@curl -s http://localhost:8000/health | python3 -m json.tool

# ── Data setup (run once) ─────────────────────────────────────
data-load:
	@echo "Loading TPC-DS SF=1 data into PostgreSQL..."
	@echo "This takes 5-15 minutes. Do not interrupt."
	docker compose exec backend python3 /app/data/load_tpcds.py

data-index:
	@echo "Generating enriched page index..."
	docker compose exec backend python3 /app/data/generate_page_index.py

data-cosmos:
	@echo "Uploading page index to Cosmos DB..."
	docker compose exec backend python3 /app/data/upload_page_index.py

data-qdrant:
	@echo "Building Qdrant anchor collection..."
	docker compose exec backend python3 /app/data/sync_qdrant.py

prompts-init:
	@echo "Creating prompts in Langfuse..."
	docker compose exec backend python3 -c \
		"import asyncio; from backend.prompts.manager import create_prompts_in_langfuse; asyncio.run(create_prompts_in_langfuse())"

setup-all: data-load data-index data-cosmos data-qdrant prompts-init
	@echo ""
	@echo "✅ Full setup complete"
	@echo "   Open http://localhost:8501 to use the app"
	@echo "   Open http://localhost:3000 to view Langfuse traces"

# ── Development shortcuts ─────────────────────────────────────
shell-backend:
	docker compose exec backend /bin/bash

shell-ui:
	docker compose exec ui /bin/bash

# ── Cleanup ───────────────────────────────────────────────────
clean:
	@echo "WARNING: This removes ALL containers and volumes including PostgreSQL data"
	@read -p "Are you sure? (yes/no): " confirm; \
	if [ "$$confirm" = "yes" ]; then \
		docker compose down -v --remove-orphans; \
		echo "✅ Cleaned"; \
	else \
		echo "Cancelled"; \
	fi
