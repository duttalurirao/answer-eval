# Data model (operational database)

PostgreSQL 16 with pgvector. 26 tables in 7 groups, one migration (`0001`).
Models: `packages/py-common/src/common/db/models.py`. Vocabularies: `common/db/vocab.py`.

## Design rules

| Rule | How it is enforced | ADR |
|---|---|---|
| Every row belongs to one tenant (organization) | `tenant_id` on every table; row-level security policy `tenant_isolation` on all 26 tables, `FORCE`d so the owner obeys it too | 0005 |
| A session sees only its tenant | The app connects as `answer_eval_app` (not owner, not superuser) and sets `app.tenant_id` per transaction (`common.db.session.tenant_session`). Unset means zero rows | 0005 |
| No row can point to another tenant's row | Composite foreign keys `(tenant_id, x_id) → (tenant_id, id)`; plain FKs would bypass RLS | 0005 |
| AI calls, transcriptions, grades, marks, approvals and audit events are never changed | `forbid_mutation()` trigger blocks UPDATE/DELETE (owner included); app role has no UPDATE/DELETE grant on them | 0006 |
| Mark history is one straight line | First mark unique per (script, question); each mark can be superseded once; a change needs `reason_code` | 0006 |
| Current mark | View `current_answer_marks`: the mark nobody supersedes | 0006 |
| Only one approved rubric per question | Partial unique index on `rubrics(question_id) WHERE status = 'approved'` | |
| Approvals name a person | CHECK: approved rubrics and policies need `approved_by_user_id` and `approved_at` | |
| Student identity stays home | AI-facing work uses `students.pseudonym`; names and roll numbers are never sent to model providers | 0006 |
| Images are not in the database | `pages.storage_key` points to object storage; `sha256` detects tampering | |

## Entity diagram (core tables)

Audit, consent, guardian, policy and knowledge tables are omitted for readability;
they are listed below. Every table also has `tenant_id`.

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ INSTITUTIONS : "tenant of"
    INSTITUTIONS ||--o{ ACADEMIC_UNITS : has
    ACADEMIC_UNITS ||--o{ ACADEMIC_UNITS : "parent of"
    INSTITUTIONS ||--o{ STUDENTS : enrols
    INSTITUTIONS ||--o{ SUBJECTS : teaches
    USERS ||--o{ ROLE_ASSIGNMENTS : holds
    SUBJECTS ||--o{ EXAMS : "examined in"
    EXAMS ||--o{ QUESTIONS : contains
    QUESTIONS ||--o{ RUBRICS : "versioned by"
    RUBRICS ||--o{ RUBRIC_ITEMS : lists
    EXAMS ||--o{ SCRIPTS : collects
    STUDENTS ||--o{ SCRIPTS : writes
    SCRIPTS ||--o{ PAGES : "scanned as"
    PAGES ||--o{ ANSWER_REGIONS : "split into"
    QUESTIONS ||--o{ ANSWER_REGIONS : "answered in"
    ANSWER_REGIONS ||--o{ TRANSCRIPTIONS : "read as"
    MODEL_CALLS ||--o{ TRANSCRIPTIONS : produced
    MODEL_CALLS ||--o{ GRADE_ATTEMPTS : produced
    RUBRICS ||--o{ GRADE_ATTEMPTS : "graded against"
    SCRIPTS ||--o{ GRADE_ATTEMPTS : "graded in"
    GRADE_ATTEMPTS ||--o{ ANSWER_MARKS : "basis for"
    ANSWER_MARKS ||--o| ANSWER_MARKS : supersedes
    SCRIPTS ||--o{ REVIEW_TASKS : "flagged in"
    SCRIPTS ||--o{ REEVALUATION_REQUESTS : "disputed in"
    EXAMS ||--o{ APPROVALS : "signed off by"

    SCRIPTS {
        uuid id PK
        uuid tenant_id
        uuid exam_id FK
        uuid student_id FK
        text status
    }
    QUESTIONS {
        uuid id PK
        text label
        numeric max_marks
        text question_type
        text difficulty_tier
        text choice_group
    }
    GRADE_ATTEMPTS {
        uuid id PK
        text grader_role "grader_a, grader_b, adjudicator"
        numeric marks
        numeric confidence
        jsonb item_results
        text rationale
    }
    ANSWER_MARKS {
        uuid id PK
        numeric marks
        text source "auto_final, adjudicated, human_review, re_evaluation, teacher_entry"
        uuid supersedes_mark_id FK
        text reason_code
        uuid decided_by_user_id FK
    }
    MODEL_CALLS {
        uuid id PK
        text agent
        text model_alias
        text model_version
        char prompt_hash
        numeric cost_usd
    }
```

## Tables by group

| Group | Tables | Notes |
|---|---|---|
| Tenancy and people | `organizations`, `institutions`, `academic_units`, `users`, `role_assignments`, `students`, `guardian_links`, `consents` | Roles are scoped to the organization, an institution or a unit. Consent records method and withdrawal (DPDP) |
| Exam setup | `subjects`, `marking_policies`, `exams`, `questions`, `rubrics`, `rubric_items` | Policies and rubrics are versioned. `choice_group` models "answer any 5 of 7" |
| Scripts | `scripts`, `pages`, `answer_regions` | A replaced page keeps its row (`status = replaced`); `bbox` is normalised 0–1 |
| AI and marking (append-only) | `model_calls`, `transcriptions`, `grade_attempts`, `answer_marks` | Every AI output links to the `model_calls` row that produced it |
| Human review | `review_tasks`, `approvals` (append-only), `reevaluation_requests` | Review tasks carry a reason: disagreement, low confidence, illegible, boundary, audit sample… |
| Governance | `audit_events` (append-only) | Who did what, when; no answer text or student names |
| AI retrieval | `knowledge_chunks` | `vector(1024)` with an HNSW cosine index, for rubric drafting and remediation |

## Not in this migration (later steps)

- Feedback and recommendations per answer (Step 4, with the feedback agent)
- `concept_mastery` snapshots for progress tracking (after Step 4)
- Platform-admin access across tenants (a separate role with `BYPASSRLS`, audited)
- Analytics warehouse (star schema in ClickHouse/BigQuery, fed by CDC; see the design doc)
- Enforcing `answer_marks.marks <= questions.max_marks` in the database (validated in the API for now)

## Working with the schema

```bash
make migrate                           # create/refresh app role, apply migrations
make seed                              # demo school, users, exam, rubrics
make db-shell                          # psql as owner
make db-revision m="add feedback"      # draft a migration from model changes; review it before committing
```

New append-only tables must be added to the trigger and have UPDATE/DELETE revoked from the
app role in their own migration. New tenant tables need `tenant_id`, `UNIQUE (tenant_id, id)`,
composite FKs, and the `tenant_isolation` policy (copy the pattern from `0001`).
