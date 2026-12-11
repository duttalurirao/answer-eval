.DEFAULT_GOAL := help
SHELL := /bin/bash

.PHONY: help setup up down logs reset api test lint fmt check-env

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

check-env:
	@test -f .env || (echo "Missing .env. Run: cp .env.example .env" && exit 1)

setup: ## Install Python dependencies
	uv sync --all-packages

up: check-env ## Start local infrastructure (Postgres, Redis, MinIO, Temporal)
	docker compose up -d --wait postgres redis minio
	docker compose up -d minio-init temporal temporal-ui
	@echo "Infrastructure is up. Temporal UI: http://localhost:8080  MinIO: http://localhost:9001"

down: ## Stop local infrastructure (keeps data)
	docker compose down

logs: ## Follow infrastructure logs
	docker compose logs -f

reset: ## Stop infrastructure and DELETE local data
	@read -p "This deletes your local database and files. Type 'yes' to continue: " ans; \
	if [ "$$ans" = "yes" ]; then docker compose down -v; else echo "Cancelled."; fi

api: check-env ## Run the API with auto-reload on http://localhost:8000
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
