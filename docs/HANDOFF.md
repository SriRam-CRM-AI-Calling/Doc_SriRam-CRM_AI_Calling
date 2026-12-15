# Handoff

## Current state
All 15 confirmed M5–M10 review findings are remediated and locally verified on branch `fix/m5-m10-review-remediation` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/RUNBOOK.md`, and `docs/PROGRESS.md`. Merge `fix/m5-m10-review-remediation` into `main` when ready, provision `.env.prod` + S3/VoiceLink/Meta/Sentry secrets on staging/production, and run live VoiceLink & Meta smoke tests. Do not edit existing migrations (`0001`–`0015`).

## Next step
Test live VoiceLink outbound/inbound calls and Meta signed webhook delivery on staging with real credentials.

## Verified so far
- Backend: `53 passed, 1 skipped` (including `test_review_remediation.py`) + Ruff (`0 remaining`).
- Frontend: Vitest `17 passed` (`src/App.test.tsx`); `tsc -b && vite build` passed.
- Database/Alembic: `0015_m16_security_remediation (head)` migrated and verified via `alembic current` and `alembic check` (`No new upgrade operations detected.`).
- Compose smoke: `/api/health` returned 200 `{"status":"ok"}`, frontend returned HTTP 200.
