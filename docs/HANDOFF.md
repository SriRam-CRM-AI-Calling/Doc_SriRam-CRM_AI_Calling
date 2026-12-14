# Handoff

## Current state
M1 tenancy/auth and owner-console work is complete and verified on branch `codex/m1-tenancy-auth` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository. M1 adds clinic/user/membership/audit/session schema, cookie auth, role-scoped APIs, role-aware frontend and an environment-driven demo seed. The 13 copied voice modules remain unwired.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and the next module's task doc before starting M2 (clinic setup and templates). The two M1 migrations are `0001_m1_identity.py` and `0002_m1_timestamps.py`; do not edit them.

## Next step
Start M2 (clinic setup and templates) on a new module branch when requested. Connect GitHub to create/push the requested private repository; no remote is configured yet.

## Verified so far
- Backend: `12 passed, 1 skipped` (legacy voice test skipped until M6); Ruff passed (`All checks passed!`) after fixing import order in `backend/app/main.py`.
- Frontend: Vitest `8 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `alembic upgrade head` and `alembic check` passed against Compose PostgreSQL with no model/schema drift.
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, unauthenticated `/api/auth/me` returned 401, frontend returned HTTP 200, and a temporary dev `platform_owner` login -> `/api/auth/me` (200) -> logout (204) -> `/api/auth/me` (401) smoke check passed and was cleaned up.
- Security review: cross-clinic lookup returns 404, disabled clinics are blocked (403), access/refresh tokens revoke immediately on logout, CSRF double-submit cookie/header is enforced, and no credentials or seed passwords are committed or returned by APIs.

## Code map
- Backend models/migrations: `backend/app/models/identity.py`, `backend/alembic/versions/0001_m1_identity.py`, `0002_m1_timestamps.py`.
- Auth/tenancy/API: `backend/app/core/auth.py`, `tenancy.py`, `backend/app/api/auth.py`, `owner.py`, `clinic.py`.
- Seed/tests: `backend/app/seed.py`, `backend/tests/test_identity.py`. Frontend: `frontend/src/App.tsx`, `api.ts`, `styles.css`, `App.test.tsx`.
- M1 requirements and security impact: `docs/tasks/T-002.md`, `docs/CHANGES.md`, `docs/architecture.md`.

## Open items
- User requested LLM, JEV and CDM in the calling flow; JEV and CDM are undefined in the PDF/code and need clarification before M6/M7.
- No VoiceLink credentials, project-specific Vertex identity, AWS account/bucket, GitHub remote, domain/DNS, or private test data have been added.
- The source security-audit instructions require exact scope, usage estimate and explicit approval before the Cloudflare audit skill runs. No audit has run.
- This environment does not expose the requested security-audit skill/plugin. M0 has no clinic-data routes to probe; revisit before later security review.
- Source security.py is Vobiz-oriented and is not Fernet encryption; it remains isolated and unwired.
- Production must not depend on the developer workstation; local Compose is optional dev-only. Supabase Mumbai PostgreSQL is being evaluated but is not selected or provisioned.
- M1 seed requires six `SEED_*_EMAIL` / `SEED_*_PASSWORD` environment values and does not contain default passwords. No demo accounts have been seeded into persistent development PostgreSQL.
- Production JWT signing requires a strong `JWT_SECRET` supplied by the hosted environment. Development uses an ephemeral process key; restarts invalidate dev sessions. Password reset remains a TODO per blueprint.
