.DEFAULT_GOAL := help
SHELL := /bin/bash

.PHONY: help setup up down logs reset api test lint fmt check-env check-docker migrate seed db-shell db-revision worker evaluate report

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

check-env:
	@test -f .env || (echo "Missing .env. Run: cp .env.example .env" && exit 1)
	@$(MAKE) --no-print-directory check-docker

check-docker:
	@command -v docker >/dev/null || (echo "Docker not found. Install OrbStack (orbstack.dev) or Docker Desktop and open it." && exit 1)
	@docker info >/dev/null 2>&1 || (echo "Docker is installed but not running. Open OrbStack or Docker Desktop and try again." && exit 1)

setup: ## Install Python dependencies
	@command -v uv >/dev/null || (echo "uv not found. Install it: curl -LsSf https://astral.sh/uv/install.sh | sh" && exit 1)
	uv sync --all-packages

up: check-env ## Start local infrastructure (Postgres, Redis, S3 storage, Temporal)
	docker compose up -d --wait postgres redis
	docker compose up -d rustfs temporal
	docker compose run --rm s3-init
	@echo ""
	@echo "Infrastructure is up."
	@echo "  Temporal UI:      http://localhost:8233"
	@echo "  Storage console:  http://localhost:9001"

down: ## Stop local infrastructure (keeps data)
	docker compose down

logs: ## Follow infrastructure logs
	docker compose logs -f

reset: ## Stop infrastructure and DELETE local data
	@read -p "This deletes your local database and files. Type 'yes' to continue: " ans; \
	if [ "$$ans" = "yes" ]; then docker compose down -v; else echo "Cancelled."; fi

migrate: ## Create/refresh the app DB role and apply database migrations
	uv run python -m common.db.admin ensure-app-role
	uv run alembic upgrade head

seed: ## Load the demo tenant (school, users, exam, rubric) for local development
	uv run python data/seeds/seed_demo.py

db-shell: check-docker ## Open psql on the local database as the owner
	docker compose exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

db-revision: ## Draft a new migration from model changes: make db-revision m="add x"
	@test -n "$(m)" || (echo 'Usage: make db-revision m="short description"' && exit 1)
	uv run alembic revision --autogenerate -m "$(m)"

worker: ## Run the Temporal worker that evaluates scripts
	uv run --package pipeline python -m pipeline.worker

evaluate: ## Evaluate one script now, without the worker: make evaluate SCRIPT=<script id>
	@test -n "$(SCRIPT)" || (echo 'Usage: make evaluate SCRIPT=<script id>' && exit 1)
	uv run --package pipeline python -m pipeline.cli evaluate $(SCRIPT)

report: ## Show marks, reviews and AI cost for a script: make report SCRIPT=<script id>
	@test -n "$(SCRIPT)" || (echo 'Usage: make report SCRIPT=<script id>' && exit 1)
	uv run --package pipeline python -m pipeline.cli report $(SCRIPT)

api: ## Run the API with auto-reload on http://localhost:8000
	@test -f .env || (echo "Missing .env. Run: cp .env.example .env" && exit 1)
	uv run --package api uvicorn app.main:app --reload --app-dir apps/api --env-file .env

test: ## Run all tests
	uv run pytest

lint: ## Lint and type-check
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt: ## Auto-format and fix lint issues
	uv run ruff format .
	uv run ruff check --fix .
