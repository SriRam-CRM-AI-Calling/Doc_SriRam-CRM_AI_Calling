# Handoff

## Current state
M2 clinic setup and agent templates work is complete and verified on branch `feat/m2-clinic-setup` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository. M2 adds versioned clinic settings, branches, doctors, services (paise), weekly schedules, schedule exceptions, FAQs, CSV/XLSX fixed-column upload, Layer 1 master prompt, 7 copy-on-create agent templates, agent preview, and the 6-step onboarding wizard. The 13 copied voice modules remain unwired.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-003.md`. Start M3 (Patient and lead CRM) on a new module branch when requested. Do not edit existing migrations (`0001`–`0003`).

## Next step
Start M3 (Patient and lead CRM: encrypted phone + lookup hash, deduplication, lead stages/kanban, CSV/XLSX column mapping) when requested. Connect GitHub to create/push the requested private repository; no remote is configured yet.

## Verified so far
- Backend: `16 passed, 1 skipped` (legacy voice test skipped until M6); Ruff passed (`All checks passed!`).
- Frontend: Vitest `9 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0003_m2_clinic_setup` applied via `alembic upgrade head` and `alembic check` passed against Compose PostgreSQL with no model/schema drift.
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.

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
