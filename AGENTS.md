# AGENTS.md: Doc_CRM_AI_Calling

## What this is
A multi-clinic Healthcare CRM with an AI voice agent for doctors, clinics and hospitals in India. One product supports API-only, Ads + Sheet, and Full CRM tiers through feature flags. Healthcare is the only domain.

## Read before every task
1. This file. 2. docs/BLUEPRINT.md. 3. docs/PROGRESS.md. 4. The files touched by the requested module.

## Stack
Backend: Python 3.12, FastAPI, SQLAlchemy 2 async, Alembic, Pydantic v2, PostgreSQL 16. Queue: PostgreSQL jobs table with FOR UPDATE SKIP LOCKED and one worker; no Redis or Celery in v1. Frontend: React, Vite, TypeScript, Tailwind and shadcn/ui. Voice v1: VoiceLink media/WebSocket and webhooks with Gemini Live on Vertex AI. Files: private AWS S3. Initial deploy target: Docker Compose on EC2 in ap-south-1 behind Caddy.

## Security and safety rules
- Every clinic-owned table has clinic_id. Every client-data query must filter by the authenticated clinic; add a test proving another clinic cannot access the record.
- Patient phone, name and medical notes must be encrypted at rest. Provider credentials remain server-side, encrypted at rest, and never returned by APIs, including masked forms.
- Check clinic wallet balance and minutes on the server before dialing; record every minute movement in an idempotent ledger.
- Verify VoiceLink webhook authentication and WebSocket tokens; reject unauthenticated media streams. Confirm the provider contract before implementing signature rules. Vobiz is not part of this project.
- New routes default to authenticated. Enforce platform_owner, clinic_admin, receptionist and doctor roles on the server.
- Parameterize SQL. Validate and limit every input, upload and file path. Never trust clinic_id supplied by a browser when authenticated context is available.
- Persist lead consent, clinic calling windows, opt-outs and DND. Never call outside a clinic window or after an opt-out.
- The AI must not diagnose, interpret reports, or recommend medicines or doses. Emergency prompts use 112 by default plus clinic-configured instructions; escalate immediately.
- Never commit or log secrets, .env files, private keys, API keys, tokens, patient records, recordings or database files.
- Never claim DPDP, HIPAA or other compliance certification. Document security requirements and measured evidence only.
- Never touch production. Work on a feature branch and record security impact in docs/CHANGES.md.

## Working rules
- Build only the module requested. If another module is required, record it under Needs later in docs/PROGRESS.md and stop.
- Write tests for every service and API route. Run pytest, Ruff, Vitest and the frontend build for changes that affect them.
- Add Alembic migrations for every schema change; never edit an existing migration.
- Keep files focused, generally below 400 lines.
- At module end update docs/PROGRESS.md and docs/HANDOFF.md, then create one module commit. Push only when requested.
- Ask before coding when a business rule is unclear. Do not guess acronyms or provider behavior.

## Commands
make up, make test, make lint, make migrate, make seed
