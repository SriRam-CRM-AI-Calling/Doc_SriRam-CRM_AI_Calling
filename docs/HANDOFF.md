# Handoff

## Current state
M16 (Production go-live & security pass) is complete and locally verified on branch `feat/m16-production-security` in DOC_CRM_AI_Calling. All blueprint modules M0–M16 are implemented. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/RUNBOOK.md`, `docs/PROGRESS.md`, and `docs/tasks/T-016.md`. Merge verified module branches into `main`, provision production `.env.prod` + S3/VoiceLink/Sentry secrets on EC2 (`clinicapp.bsgdigitalmedia.com`), and tag `v1.0.0` to trigger `.github/workflows/deploy-prod.yml`.

## Next step
Provision production EC2 (`clinicapp.bsgdigitalmedia.com`) per `docs/RUNBOOK.md` and run a live PostgreSQL backup/restore drill and 5-call staging load test before go-live.

## Verified so far
- Backend: `51 passed, 1 skipped` (including `test_security_m16.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `17 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0014_m15_tiers_public_api (head)` verified via `alembic current` and `alembic check` (`No new upgrade operations detected.`).
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
