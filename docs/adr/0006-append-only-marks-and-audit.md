# 0006. Marks, AI outputs and audit are append-only

- Status: accepted (pending review by Venkat)
- Date: 2026-12-11

## Context
Marks affect students' futures and may be challenged by parents, boards or courts.
We must be able to show, for any mark, every value it ever had, who or what set it,
why it changed, and which AI call and prompt produced the evidence.

## Decision
- `model_calls`, `transcriptions`, `grade_attempts`, `answer_marks`, `approvals` and
  `audit_events` are **append-only**: a trigger rejects UPDATE and DELETE for every
  role, and the app role is not granted those privileges.
- A mark change inserts a new `answer_marks` row that **supersedes** the previous one and
  must carry a `reason_code`. Unique constraints keep each answer's history a single
  chain (one first mark; each mark superseded at most once).
- The current mark is read from the `current_answer_marks` view.
- Human mark sources must name the person; AI mark sources must point to the grade attempt.
- Model payloads are stored in object storage (`input_ref`, `output_ref`); only
  pseudonymised content is ever sent to providers.

## Consequences
- Full, tamper-resistant history with no extra audit plumbing for marks.
- Data erasure (DPDP right to erasure, retention expiry) cannot use plain DELETE. It will be
  a controlled, logged owner-level procedure that disables the trigger in one transaction;
  design it before the first production tenant.
- Storage grows with every re-grade; fine at our volumes, and old payloads can move to
  cold storage.

## Alternatives considered
- Updating marks in place with an audit table: two sources of truth that can disagree.
- Event sourcing for the whole app: more machinery than we need now.
