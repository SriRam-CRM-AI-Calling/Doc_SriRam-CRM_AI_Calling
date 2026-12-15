# Handoff

## Current state
M13 (Automation flows: Part A reminder + delay broadcast; Part B post-care + review + recall) is complete and locally verified on branch `feat/m13-automation-flows` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-013.md`. Start M14 (Wallet and billing) on a new module branch when requested. Do not edit existing migrations (`0001`–`0012`).

## Next step
Start M14 (Wallet and billing: `wallets`, `wallet_ledger`, `price_plans`, per-second call debit, owner credit, low-balance stop) on a new branch from `feat/m13-automation-flows` when requested.

## Verified so far
- Backend: `45 passed, 1 skipped` (including `test_automations.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `15 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0012_m13_automation_flows (head)` migrated and verified via `alembic current` and `alembic check`.
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
