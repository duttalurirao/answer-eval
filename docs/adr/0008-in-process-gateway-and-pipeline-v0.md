# 0008. In-process LLM gateway, run modes, and identity masking (pipeline v0)

- Status: accepted (pending review by Venkat). Amends ADR 0004.
- Date: 2026-12-11

## Context
ADR 0004 chose a self-hosted LiteLLM gateway. For the first pipeline we need the same
guarantees (logical model names, per-call cost, retries, one choke point for providers)
with less to run and audit, plus a way to develop without spending money.

## Decision
- **Gateway in-process** (`services/gateway`): a small package that calls Anthropic and
  Gemini over plain HTTPS (httpx, no vendor SDKs). Models, prices and alias mappings live
  in `gateway/models.yaml`. It is still the only code allowed to talk to providers.
- **Three run modes** (`LLM_MODE`): `fake` (scripted, free, default), `dev` (cheapest models
  for every role), `full` (routing by difficulty: frontier models only for hard questions).
- **Independent graders:** the config is rejected at start-up if graders A and B of any tier
  would use the same vendor.
- **Pipeline steps are idempotent functions** (`pipeline.evaluate`) used by both the Temporal
  workflow and the CLI. No DB transaction is held during a model call; every call is logged
  in `model_calls` (success or failure), raw output kept in object storage.
- **Model output is never trusted blindly:** parsed into typed schemas and checked against the
  rubric (item limits, totals, all items present). Any failure → human review, never a mark.
- **Identity masking v0:** before any image leaves our systems, a configurable top band of
  page 1 (default 15% of the page height) is blacked out, images are resized and re-encoded
  (which strips camera metadata). Text sent to models never includes names, roll numbers or ids.

## Consequences
- One fewer service to deploy now. If we later need a shared gateway across services, the
  same config moves behind a LiteLLM or Portkey proxy without changing callers.
- The fixed masking band only works if booklets keep identity in that band. **Confirm with
  your booklet format**, and replace with a trained layout/QR detector before real exams.
- Developers can run the entire pipeline for free (`LLM_MODE=fake`).

## Alternatives considered
- LiteLLM proxy now: another container, broader attack surface, little benefit at one service.
- Vendor SDKs: convenient, but more code in our trust boundary and harder to mock exactly.
