# 0003. Temporal orchestrates the evaluation pipeline

- Status: accepted
- Date: 2026-12-04

## Context
Evaluating an exam is a long-running, many-step process with retries, external
model calls, human approval steps and a hard audit requirement.

## Decision
Use Temporal workflows for the pipeline. Agents are activities with typed inputs
and outputs. LangGraph may be used inside a single agent that needs internal
loops, but never to control the overall flow.

## Consequences
Durable, resumable, observable workflows with built-in waiting for human signals.
Adds a Temporal service to run (self-hosted locally; Temporal Cloud or
self-hosted in production).

## Alternatives considered
- Celery queues: no durable workflow state or human-wait primitives.
- Fully autonomous agent frameworks: too unpredictable for marks that affect students.
