# Handoff

## Current state
M14 (Wallet and billing) is complete and locally verified on branch `feat/m14-wallet-billing` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/tasks/T-014.md`. Start M15 (Tier 1 / Tier 2 and feature toggles, Public API v1, outbound webhooks, Google Sheets export) on a new module branch when requested. Do not edit existing migrations (`0001`–`0013`).

## Next step
Start M15 (Public API v1, outbound webhooks, Google Sheets export, feature toggles & tier presets) on a new branch from `feat/m14-wallet-billing` when requested.

## Verified so far
- Backend: `47 passed, 1 skipped` (including `test_billing.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `16 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0013_m14_wallet_billing (head)` migrated and verified via `alembic current` and `alembic check`.
- Compose smoke (rebuilt images): `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
