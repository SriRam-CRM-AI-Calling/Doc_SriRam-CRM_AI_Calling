# Software Requirements Specification (SRS)

## System context
Web CRM on React/Vite/TypeScript; Python FastAPI backend; PostgreSQL 16 with async SQLAlchemy and Alembic; one Python worker claims PostgreSQL jobs; VoiceLink and Vertex Gemini Live adapters; private S3; WhatsApp Cloud API adapter.

## External interfaces
- HTTP JSON API under /api; authenticated by default except documented health, login and signed provider callbacks.
- VoiceLink webhook and WebSocket contracts to be verified against the provider before M6 live integration.
- Vertex AI Gemini Live using a project-specific Google Cloud identity.
- AWS S3 private objects, using a least-privilege workload role.
- WhatsApp Cloud API using clinic-owned credentials encrypted at rest.

## Data and time
Store money as integer paise. Store timestamps in UTC and render in Asia/Kolkata. Clinic-owned data carries clinic_id. Encrypt patient phone, name and medical notes at rest. Hash normalized phone separately for same-clinic deduplication.

## Operational requirements
Start as a Docker Compose stack on EC2 in ap-south-1. Staging precedes production. Database is not publicly exposed. Use private S3 and least-privilege access. Backups and restore tests are required before first client.

## Reliability and scale
Initial deployment uses one worker and VoiceLink channel limits configured per clinic. Queue claims must be transactional and recoverable. Add distributed coordination only after the documented scale threshold. Live calling latency and unit costs must be measured; no fixed sub-second guarantee is implied.

## Security and privacy
Tenant scoping, role checks, encrypted secrets and patient fields, validated uploads, signed integrations, DND/consent enforcement, audit history, rate limits, deletion workflow and incident-safe logs are required. These are requirements, not evidence of compliance.

## M0 interfaces
GET /api/health -> HTTP 200, application/json, {"status":"ok"}. It must not connect to Postgres or expose settings. The frontend calls the same path through Vite proxy.
