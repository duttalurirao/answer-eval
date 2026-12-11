# 0005. Tenant isolation with row-level security and composite foreign keys

- Status: accepted (pending review by Venkat)
- Date: 2026-12-11

## Context
Many schools and colleges share one database. One tenant seeing another's students
or marks would be a serious breach and a DPDP violation. Relying only on every
query remembering `WHERE tenant_id = ...` is too fragile.

## Decision
- The tenant is the **organization** (school group, university, board, coaching chain
  or single institution). Every other table carries `tenant_id`.
- **Row-level security** on every table, `FORCE`d, with one policy:
  `tenant_id = current_setting('app.tenant_id')`. Missing setting → no rows.
- The API and pipeline connect as **`answer_eval_app`**: not the owner, not a superuser,
  no `BYPASSRLS`. Migrations run as the owner.
- Each transaction sets `app.tenant_id` with `set_config(..., is_local => true)`, so a
  pooled connection never leaks a tenant into the next request.
- **Composite foreign keys** `(tenant_id, x_id) → (tenant_id, id)` on every reference,
  because Postgres foreign-key checks ignore row-level security.

## Consequences
- Tenant isolation holds even if application code forgets a filter; tests prove it.
- Cross-tenant work (platform admin, aggregate analytics) needs an explicit, audited
  path: a separate role or the warehouse, never the app role.
- Slight overhead per query from the policy; negligible at our scale with `tenant_id`
  leading the relevant indexes.

## Alternatives considered
- Database or schema per tenant: strongest isolation but heavy to operate across hundreds
  of schools, and migrations multiply. Revisit for a board-level tenant that demands it.
- Application-only filtering: one missed filter is a breach.
