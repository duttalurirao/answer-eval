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
| `services/pipeline` | AI agents, routing, Temporal workflow (ADR 0008) |
| `services/vision` | Image clean-up and layout service (later) |
| `services/gateway` | LLM gateway: the only code that calls model providers |
| `packages/py-common` | Shared Python code: settings, logging |
| `data/` | Database migrations, seed data, dbt analytics models (see `docs/data-model.md`) |
| `evals/` | Golden-set evaluation of AI marking quality (Step 6) |
| `infra/` | Terraform and Helm for cloud environments (later) |
| `docs/` | Architecture, decision records (ADRs), runbooks |

## Prerequisites (Mac)

Install these once. Each check command should print a version.

| Tool | Install | Check |
|---|---|---|
| **Docker** | [OrbStack](https://orbstack.dev) (recommended) or [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Apple Silicon build on M-series Macs). Open the app once after installing. | `docker info` |
| **uv** (Python toolchain) | `curl -LsSf https://astral.sh/uv/install.sh \| sh` then open a new terminal | `uv --version` |
| **Git** | Comes with the Xcode command line tools: `xcode-select --install` | `git --version` |
| **Node 22 + pnpm** (from Step 5) | [nodejs.org](https://nodejs.org) installer, then `npm install -g pnpm` | `node --version` |

Homebrew ([brew.sh](https://brew.sh)) is optional; with it you can `brew install uv node@22 pnpm`.

## First run

```bash
cp .env.example .env        # then fill in any secrets you have
make setup                  # installs Python dependencies with uv
make up                     # starts Postgres, Redis, S3 storage and Temporal in Docker
make migrate                # creates the app database role and the tables
make seed                   # optional: loads a demo school, users and an exam
make api                    # runs the API on http://localhost:8000 (keep this window open)
```

The first `make up` downloads several Docker images and can take a few minutes.

Check it works:

- http://localhost:8000/health returns `{"status": "ok"}`
- http://localhost:8000/ready also checks the database connection
- http://localhost:8000/docs shows the interactive API docs
- Storage console (RustFS): http://localhost:9001 (access key and secret from `.env`)
- Temporal UI: http://localhost:8233

## Try the API

With `make up`, `make migrate`, `make seed` and `make api` running, open
http://localhost:8000/docs for interactive docs. Click **Try it out** on any endpoint.

`make seed` prints the ids you need. Until real sign-in exists (ADR 0007), every
request sends two headers: `X-Tenant-Id` (the school group) and `X-User-Id` (who you are).

```bash
T=<X-Tenant-Id from make seed>
COORD=<exam_coordinator id>     SCAN=<scanning_operator id>     SCRIPT=<a script id>

curl -s localhost:8000/me    -H "X-Tenant-Id: $T" -H "X-User-Id: $COORD"
curl -s localhost:8000/exams -H "X-Tenant-Id: $T" -H "X-User-Id: $COORD"

# Upload a scanned page (PNG or JPEG) to a student's script
curl -s -X POST localhost:8000/scripts/$SCRIPT/pages \
     -H "X-Tenant-Id: $T" -H "X-User-Id: $SCAN" -F "file=@page1.jpg"
```

The uploaded file appears in the storage console (http://localhost:9001, bucket `scripts`).

| Endpoint | Who may call it |
|---|---|
| `GET /me` | Any signed-in user |
| `POST /exams`, `GET /exams`, `GET /exams/{id}` | Create: exam coordinator. Read: staff |
| `POST/GET /exams/{id}/questions` | Add: exam coordinator, rubric owner |
| `POST/GET /questions/{id}/rubrics` | Create draft: rubric owner |
| `POST /rubrics/{id}/approve` | Rubric owner, governance lead (items must add up to the question's marks) |
| `POST/GET /exams/{id}/scripts`, `GET /scripts/{id}` | Create: exam coordinator, scanning operator |
| `POST /scripts/{id}/pages` | Exam coordinator, scanning operator |

## Run the AI pipeline

The pipeline reads each page, has two independent AI graders mark every answer against its
approved rubric, and either finalises the mark or sends it to a teacher (disagreement, unclear
handwriting, diagrams, anything outside the rubric). See ADR 0008.

`LLM_MODE` in `.env` decides which models run:

| Mode | Models | Cost |
|---|---|---|
| `fake` (default) | Scripted answers: tests the whole flow | Free |
| `dev` | Cheapest Claude and Gemini models for every role | About a cent per script |
| `full` | Routing by difficulty; frontier models for hard questions | See the design doc |

`dev` and `full` need `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` in `.env`.

```bash
# 1. Upload a page for a demo script (ids come from `make seed`), e.g. a phone photo
curl -s -X POST localhost:8000/scripts/$SCRIPT/pages \
     -H "X-Tenant-Id: $T" -H "X-User-Id: $SCAN" -F "file=@page1.jpg"

# 2a. Evaluate now, in this terminal (no worker needed)
make evaluate SCRIPT=$SCRIPT

# 2b. Or the production way: run a worker, then start through the API
make worker      # in its own terminal window
curl -s -X POST localhost:8000/scripts/$SCRIPT/evaluate \
     -H "X-Tenant-Id: $T" -H "X-User-Id: $COORD"
make report SCRIPT=$SCRIPT
```

Identity masking: before a page image is sent to any model, the top 15% of page 1 is blacked
out (where the name and roll number box usually is). Check this matches your answer booklets
(`services/pipeline/src/pipeline/policy.yaml`, `redact`).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `uv: No such file or directory` | Install uv (see Prerequisites), then open a new terminal |
| `docker: command not found` or `Docker is installed but not running` | Install or open OrbStack / Docker Desktop |
| `localhost refused to connect` on port 8000 | `make api` is not running; start it and keep the window open |
| `/ready` shows `"database": false` | Run `make up` and `make migrate` (the API connects as the app role that `make migrate` creates), then `docker compose ps` |
| Port already in use (5432, 6379, 9000, 9001, 7233, 8233) | Another app uses it; stop that app or change the port in `.env` / `docker-compose.yml` |

## Everyday commands

| Command | Does |
|---|---|
| `make up` / `make down` | Start or stop the local infrastructure |
| `make migrate` | Apply database migrations (safe to run any time) |
| `make seed` | Load the demo tenant |
| `make db-shell` | Open psql on the local database |
| `make evaluate SCRIPT=<id>` | Run AI evaluation for one script, in this terminal |
| `make worker` | Run the Temporal worker (evaluations started from the API) |
| `make report SCRIPT=<id>` | Marks, review reasons and AI cost for one script |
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
