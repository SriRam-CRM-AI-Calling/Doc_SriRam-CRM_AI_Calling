# Handoff

## Current state
M12 (Inbound AI receptionist) is complete and locally verified on branch `feat/m12-inbound-receptionist` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-012.md`. Start M13 (Clinic wallet, billing, and minute ledger) on a new module branch when requested. Do not edit existing migrations (`0001`–`0011`).

## Next step
Start M13 (Clinic wallet, billing, and minute ledger) on a new branch from `feat/m12-inbound-receptionist` when requested.

## Verified so far
- Backend: `43 passed, 1 skipped` (including `test_inbound.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `15 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0011_m11_template_name (head)` verified via `alembic current` and `alembic check` (`No new upgrade operations detected.`).
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
