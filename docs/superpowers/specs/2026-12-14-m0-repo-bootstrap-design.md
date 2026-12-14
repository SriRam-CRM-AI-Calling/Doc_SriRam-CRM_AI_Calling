# M0 Repo Bootstrap Design

## Intent
Create a fresh Doctor CRM AI Calling repository in the requested folder, using the attached blueprint as the product source and reusing only the voice and telephony files it explicitly allows. This gives later module sessions one consistent repo, handoff record, and runnable development baseline.

## Goals
- Establish the specified FastAPI, async SQLAlchemy, Alembic, PostgreSQL, React, Vite, TypeScript, Tailwind, and shadcn/ui baseline.
- Provide a health endpoint and a frontend page that reads it.
- Copy only the 13 allow-listed voice files and legacy VoiceLink test into their specified locations, preserving source logic and documenting imports that are expected to fail until M6.
- Keep this module isolated from CRM models, call wiring, and production integrations.

## Non-goals
- No tenant, patient, appointment, billing, prompt, or healthcare-tool behavior.
- No connection of copied voice modules to the app.
- No AWS, GitHub remote, live VoiceLink, Vertex, or WhatsApp configuration.
- No claim of DPDP compliance or completed security audit.

## Constraints
- The source repository stays read-only and is never forked.
- Do not copy .env, keys, tokens, databases, recordings, or unrelated files.
- Use Postgres 16 and a Postgres jobs-table direction; no Redis or Celery.
- Keep new application files focused and keep secrets out of API responses.
- Record M0 security impact in docs/CHANGES.md.
- JEV and CDM are undefined; M0 does not assign them a meaning.

## Approaches
1. Bootstrap the exact stack and layout from M0, then add the user-requested cross-AI handoff and requirements documents. This follows the blueprint, creates a usable baseline, and keeps M0 separate from later voice wiring.
2. Copy the old application wholesale and remove unrelated areas. Rejected because the blueprint explicitly says not to copy the old app, database, frontend, or provider engines.
3. Build a different backend/frontend stack. Rejected because it contradicts the blueprint's fixed choices.

## Chosen design
Approach 1, approved by the user for M0. Create an independent repository on codex/m0-repo-bootstrap; add health-only backend and frontend behavior, config and migration wiring, Compose services, tests and lint commands, plus the required project documentation. Copy only the named legacy voice files without adapting or wiring them.

## Security baseline
This module introduces no patient data or client-facing route. The health endpoint returns only service status. Provider credentials are placeholders in infra/.env.example and remain server-side. Copied legacy modules retain their old imports; the README will identify those dependencies and mark them unwired for later review.
