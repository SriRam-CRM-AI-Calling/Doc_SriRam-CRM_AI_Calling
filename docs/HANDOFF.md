# Handoff

## Current state
M15 (Tier 1 / Tier 2 feature toggles, Public API v1, outbound webhooks, and Google Sheets export) is complete and locally verified on branch `feat/m15-tiers-public-api` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-015.md`. Start M16 (Production go-live: security pass, DPDP delete request endpoint, backup/restore runbook, production deploy config) on a new module branch when requested. Do not edit existing migrations (`0001`–`0014`).

## Next step
Start M16 (Production go-live & security pass) on a new branch from `feat/m15-tiers-public-api` when requested.

## Verified so far
- Backend: `49 passed, 1 skipped` (including `test_platform_api.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `17 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0014_m15_tiers_public_api (head)` migrated and verified via `alembic current` and `alembic check`.
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
