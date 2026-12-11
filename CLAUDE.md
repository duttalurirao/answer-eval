# Rules for coding agents in this repo

This product marks student exams. Mistakes affect students. Prefer correct,
boring and auditable over clever.

## Architecture rules

- **Layers:** web → api → (database | pipeline). The web app never talks to the
  database or to model providers directly.
- **All LLM calls go through the gateway** (`services/gateway`). Never import a
  provider SDK or call a provider URL anywhere else.
- **Every agent has a typed contract.** Inputs and outputs are Pydantic models in
  `services/pipeline/schemas`. No free-form text passes between agents.
- **Every model call and every mark change is audit-logged** (model, version,
  prompt hash, inputs, outputs, cost, actor).
- **Marks are never updated in place.** A change writes a new row; history stays.
- **Tenancy:** every tenant-owned table has `tenant_id`, protected by row-level
  security. Never query across tenants.
- **Personal data:** student identity is masked during evaluation. Never send
  names, roll numbers or photos to model providers.

## Code rules

- Python 3.12, managed with `uv`. Format and lint with `ruff`; type-check with `mypy`.
- TypeScript strict mode for the web app (from Step 5).
- Settings come from environment variables via `common.settings`; never hard-code
  URLs, keys or thresholds. Marking thresholds live in `services/pipeline/policy.yaml`.
- Database changes only through Alembic migrations in `data/migrations`.
- Write tests with the change. `make test` and `make lint` must pass before a PR.
- Keep functions small and named for what they do. Comment the *why*, not the *what*.

## Before you change anything

1. Read `docs/architecture.md` and the ADRs that touch the area.
2. If the change alters an architecture rule above, write a new ADR first.
3. Prompt or model changes must run `make eval` and must not lower agreement
   with teacher marks on the golden set.
