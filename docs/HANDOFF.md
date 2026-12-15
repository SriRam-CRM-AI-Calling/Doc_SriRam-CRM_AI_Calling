# Handoff

## Current state
M11 (official WhatsApp follow-ups) is complete and locally verified on branch `feat/m11-whatsapp` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-011.md`. Start M12 (Inbound receptionist) on a new module branch when requested. Do not edit existing migrations (`0001`–`0011`).

## Next step
For a live M11 pilot, configure a Meta sender and approved templates on staging per `docs/tasks/T-011.md`. M12 (Inbound receptionist) is the next product module.

## Verified so far
- Backend: `41 passed, 1 skipped` (including `test_whatsapp.py` with focused `test_process_whatsapp_queue_dispatches_and_suppresses`) + Ruff (`0 remaining`).
- Frontend: Vitest `15 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0011_m11_template_name (head)` verified via `alembic current` and `alembic check` (`No new upgrade operations detected.`).
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200. No live Meta send or callback has been exercised.
