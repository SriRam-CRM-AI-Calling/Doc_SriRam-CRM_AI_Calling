# Handoff

## Current state
M5 AWS staging deploy configuration, CI/CD workflow, S3 backup script, and manual AWS/DNS setup guide (`docs/STAGING_DEPLOY.md`) are complete on branch `feat/m5-aws-staging-deploy` in DOC_CRM_AI_Calling. Do not edit or push the old AI Calling source repository.

## How to resume
Read `AGENTS.md`, `docs/BLUEPRINT.md`, `docs/PROGRESS.md`, and `docs/STAGING_DEPLOY.md`. Owner provisions AWS EC2/S3/IAM/DNS and GitHub Secrets per `docs/STAGING_DEPLOY.md`, or proceed to M6 (VoiceLink/Vertex calling core) on a new module branch when requested.

## Next step
1. Owner: Follow `docs/STAGING_DEPLOY.md` to create private GitHub repo, AWS S3/IAM, EC2 `t3.medium` (`ap-south-1`), DNS A record (`clinicapp-qa.bsgdigitalmedia.com`), and GitHub Secrets.
2. Next module: M6 (Voice core port) / M7 (AI tools & call orchestration — clarify `JEV` and `CDM` before M6/M7 design).

## Verified so far
- Prod Compose config (`docker compose --env-file infra/.env.prod.example -f infra/docker-compose.prod.yml config --quiet`): passed (exit 0).
- IAM policy JSON (`infra/iam/s3-backup-policy.json`): valid JSON.
- Backend: `22 passed, 1 skipped`; Ruff passed (`All checks passed!`).
- Frontend: Vitest `11 passed`; `tsc -b && vite build` passed.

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
