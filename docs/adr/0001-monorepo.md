# 0001. One monorepo for all apps and services

- Status: accepted
- Date: 2026-12-04

## Context
The API, web portal, AI pipeline, data models and infrastructure change together,
especially early on. A small team cannot afford cross-repo version drift.

## Decision
Use a single GitHub repository. Python packages are managed as a uv workspace;
JavaScript packages (from Step 5) as a pnpm workspace.

## Consequences
One pull request can change the schema, API and UI together, and CI checks them
together. CI must stay fast; we will add path filters as the repo grows.

## Alternatives considered
- Repo per service: cleaner ownership but too much overhead for a small team now.
