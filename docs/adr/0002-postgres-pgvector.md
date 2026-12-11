# 0002. PostgreSQL with pgvector as the operational and vector store

- Status: accepted
- Date: 2026-12-04

## Context
We need relational integrity (tenants, exams, marks, audit), row-level security,
and similarity search over rubrics, syllabus and resources.

## Decision
Use PostgreSQL 16 with the pgvector extension for both. Analytics goes to a
separate warehouse via change data capture.

## Consequences
One database to operate, back up and secure. If vector search outgrows pgvector,
we can move it to a dedicated store without touching the relational model.

## Alternatives considered
- MongoDB: weaker relational guarantees for marks and audit.
- Separate vector database now: extra infrastructure before we need it.
