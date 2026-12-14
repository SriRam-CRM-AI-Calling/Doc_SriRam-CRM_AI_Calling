# Handoff

## Current state
M1 tenancy/auth and owner-console work is checkpointed on branch `codex/m1-tenancy-auth` in the new folder DOC_CRM_AI_Calling. The user is handing development to Antigravity because quota is low. Do not edit or push the source repository. M1 adds clinic/user/membership/audit/session schema, cookie auth, role-scoped APIs, role-aware frontend and an environment-driven demo seed. The 13 copied voice modules remain unwired.

## How to resume
Read AGENTS.md, docs/BLUEPRINT.md (M1 on source page 20), docs/PROGRESS.md and docs/tasks/T-002.md. Continue M1 on the existing branch. The two M1 migrations are `0001_m1_identity.py` and `0002_m1_timestamps.py`; do not edit them. Finish verification and security review before marking M1 complete. M2 starts in a later module/session.

## Next step
Run final backend pytest/Ruff and frontend Vitest/build after the latest changes. Rebuild the new project's Compose images and smoke-check health, unauthenticated `/api/auth/me`, login and logout with temporary dev credentials. Run `alembic check`. Resolve any failures, update PROGRESS/CHANGES/HANDOFF, then make a small finishing commit. Connect GitHub to create/push the requested private repository; no remote is configured yet.

## Verified so far
- Before the last small `main.py` startup-key guard change: backend `12 passed, 1 legacy skip`; Ruff passed. Frontend agent's latest run: `8 passed`, production build passed after refresh/nav/password fixes.
- M1 migration applied to the local development PostgreSQL; `alembic check` reported no model/schema drift.
- Compose smoke before final auth review fixes: health `ok`, unauthenticated `/api/auth/me` returned 401, frontend returned HTTP 200. Images need a final rebuild because backend/frontend code changed after that build.
- Reviewer identified staff-email exposure, delayed access-token revocation, missing frontend refresh, short form password limit, missing nav labels and missing seed audit rows. Code fixes are in the checkpoint, but final full verification remains.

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
