# 0007. Development sign-in headers now, OIDC later; roles checked per institution

- Status: accepted (pending review by Venkat)
- Date: 2026-12-11

## Context
The API needs a caller identity and tenant from Step 3 onwards, but real sign-in
(SSO/OIDC with Keycloak or Auth0, MFA) is a larger piece of work best done once the
portal exists.

## Decision
- **Dev mode** (`AUTH_MODE=dev`): the caller sends `X-Tenant-Id` and `X-User-Id`.
  Settings refuse dev mode when `APP_ENV` is `staging` or `production`.
- The user is loaded **inside the tenant's RLS session**, so a user id presented with
  the wrong tenant id is simply not found (401).
- Authorization uses an `AuthContext` of role grants. A grant covers the whole
  organization, one institution, or one unit (mapped to its institution). Endpoints
  call `require(auth, ROLES, institution_id)`. The permission matrix lives in
  `apps/api/app/roles.py`.
- Resources the caller may not see return **404, not 403**, so ids in other
  institutions or tenants do not leak their existence.
- When OIDC arrives, only `resolve_identity` changes: it will read a verified token
  and map its subject to `users.idp_subject`.

## Consequences
- Anyone who can reach a dev-mode API can act as any user. Dev mode must never be
  exposed beyond a developer's machine or CI.
- All downstream code (roles, scoping, audit) is already the production code path.

## Alternatives considered
- Building OIDC now: delays the walking skeleton; no portal yet to sign in from.
- API keys per user: a throwaway mechanism with its own security risks.
