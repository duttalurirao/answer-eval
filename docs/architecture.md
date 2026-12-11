# Architecture

This is the short, living version for engineers. The full product, cost and
portal design lives in the design doc ("AI Answer Sheet Evaluator — Product,
Architecture & Business Design").

## Principle

**100% defensible marks.** Every mark is explainable and traceable, every
uncertain answer is decided by a human, and nothing is released without an
approver's sign-off.

## Layers

| Layer | Components | Rule |
|---|---|---|
| Channels | Web portal (Next.js), capture app, WhatsApp/email notifications | Talk only to the API |
| Edge | WAF, API gateway, SSO and role-based access | Every request carries tenant and role |
| Application services | Core API (FastAPI): exams, rubrics, scripts, review, reports | Owns the operational database |
| Agentic pipeline | Temporal workflows, agents, LLM gateway, vision service | Typed contracts; every call audit-logged |
| Operational data | Postgres (+ pgvector), object storage, Redis | Source of truth; row-level security per tenant |
| Analytics | CDC → warehouse → dbt → BI | Dashboards never query the operational DB |

## Evaluation flow (target)

1. Scripts uploaded → integrity check (pages, IDs).
2. Image clean-up and readability score; unreadable pages go back for re-scan.
3. Layout: regions mapped to questions.
4. Transcription by a low-cost vision model; low-confidence regions re-read by a mid-tier model.
5. Two independent graders (different vendors) mark each answer against the approved rubric.
6. Confidence router: agree and confident → auto-final; disagree → frontier adjudicator; still uncertain or flagged → human review.
7. Approver signs off the batch → release → feedback, analytics, remediation.

## Build status

| Step | Status |
|---|---|
| 1. Repo foundation | Done |
| 2. Data model and migrations | Done (see `docs/data-model.md`) |
| 3. Exam and upload API | Done (dev sign-in; see ADR 0007) |
| 4. AI pipeline v0 | Done (fake / dev / full modes; see ADR 0008) |
| 5. Basic web UI | Next |
| 6. Eval harness | Planned |

## Decision records

See `docs/adr/`. Write a new ADR before changing any rule in `CLAUDE.md`.
