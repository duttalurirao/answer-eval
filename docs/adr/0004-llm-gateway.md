# 0004. All model calls go through an LLM gateway

- Status: accepted; amended by ADR 0008 (gateway runs in-process for now)
- Date: 2026-12-04

## Context
We route between low-cost, mid-tier and frontier models from at least two vendors,
need fallbacks, per-tenant cost tracking and redaction of personal data.

## Decision
Run a self-hosted LiteLLM gateway. Application code calls only the gateway, using
logical model names (for example `grader-t1`, `grader-t3`) mapped to real models
in gateway config.

## Consequences
Swapping a model is a config change plus an eval run, not a code change.
The gateway becomes a critical service and needs monitoring.

## Alternatives considered
- Calling provider SDKs directly: vendor lock-in and scattered cost tracking.
