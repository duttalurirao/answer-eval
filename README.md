# answer-eval

AI-assisted evaluation of handwritten answer sheets for schools and colleges.
Every mark is explainable, uncertain answers go to a teacher, and every exam
produces an improvement plan for students, teachers and leaders.

> Working name. Rename the repo when the product name is final.

## What's in this repo

| Path | What it is |
|---|---|
| `apps/api` | FastAPI backend: REST API, auth, tenancy, role-based access |
| `apps/web` | Next.js portal for all roles (Step 5) |
| `services/pipeline` | Temporal workflows and AI agents (Step 4) |
| `services/vision` | Image clean-up and layout service (later) |
| `services/gateway` | LLM gateway config (LiteLLM) (Step 4) |
| `packages/py-common` | Shared Python code: settings, logging |
| `data/` | Database migrations, seed data, dbt analytics models |
| `evals/` | Golden-set evaluation of AI marking quality (Step 6) |
| `infra/` | Terraform and Helm for cloud environments (later) |
| `docs/` | Architecture, decision records (ADRs), runbooks |

## Prerequisites (Mac)

1. **Homebrew**: https://brew.sh
2. **Docker**: [OrbStack](https://orbstack.dev) (lighter) or Docker Desktop
3. **uv** (Python toolchain): `brew install uv`
4. **Node 22 + pnpm** (needed from Step 5): `brew install node@22 pnpm`
5. **Git + GitHub CLI**: `brew install git gh`, then `gh auth login`

## First run

```bash
cp .env.example .env        # then fill in any secrets you have
make setup                  # installs Python dependencies with uv
make up                     # starts Postgres, Redis, MinIO, Temporal in Docker
make api                    # runs the API on http://localhost:8000
```

Check it works:

- http://localhost:8000/health returns `{"status": "ok"}`
- http://localhost:8000/ready also checks the database connection
- http://localhost:8000/docs shows the interactive API docs
- MinIO console: http://localhost:9001 (user and password from `.env`)
- Temporal UI: http://localhost:8080

## Everyday commands

| Command | Does |
|---|---|
| `make up` / `make down` | Start or stop the local infrastructure |
| `make api` | Run the API with auto-reload |
| `make test` | Run all tests |
| `make lint` | Lint and type-check |
| `make fmt` | Auto-format code |
| `make logs` | Follow infrastructure logs |
| `make reset` | Stop infrastructure and delete local data (asks first) |

## How we work

- `main` is always deployable. Work on a branch, open a pull request, and CI must pass.
- Every significant technical choice gets a short ADR in `docs/adr/`.
- No secrets in git, ever. Use `.env` locally and a secrets manager in the cloud.
- See `CLAUDE.md` for the rules coding agents follow in this repo.
