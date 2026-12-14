# Architecture

## Product model
One healthcare product is configured through per-clinic feature flags for API-only, Ads + Sheet, and Full CRM tiers. Clinic-owned records carry clinic_id.

## Target call flow (later modules)
Lead or inbound phone call -> tenant-aware scheduler -> VoiceLink admission and authenticated media stream -> Gemini Live on Vertex AI -> approved healthcare tools -> clinic-scoped PostgreSQL services -> appointment and post-call workflows -> WhatsApp and private S3 artifacts.

## M0 implementation
- FastAPI exposes only GET /api/health.
- SQLAlchemy async engine/session factory and Alembic are configured for PostgreSQL 16; M0 has no schema.
- Worker is a process placeholder with no queue behavior.
- React/Vite health page calls /api/health through the dev proxy.
- Voice modules under backend/app/voice are provenance copies only and are not imported by the app.

## Future isolation boundaries
Authentication supplies current clinic context. Services accept that context explicitly. Voice tools call services rather than querying tables directly. Provider adapters hold credentials server-side. S3 keys use clinic_id/year/month/call_id and buckets stay private. Queue jobs are claimed with FOR UPDATE SKIP LOCKED.
