# Architecture

## Product model
One healthcare product is configured through per-clinic feature flags for API-only, Ads + Sheet, and Full CRM tiers. Clinic-owned records carry clinic_id.

## Target call flow (later modules)
Lead or inbound phone call -> tenant-aware scheduler -> VoiceLink admission and authenticated media stream -> Gemini Live on Vertex AI (with optional System-1 decision/extraction sidecars per `docs/AI_CALLING_MODELS.md`) -> approved healthcare tools -> clinic-scoped PostgreSQL services -> appointment and post-call workflows -> WhatsApp and private S3 artifacts.

## M0 implementation
- FastAPI exposes only GET /api/health.
- SQLAlchemy async engine/session factory and Alembic are configured for PostgreSQL 16; M0 has no schema.
- Worker is a process placeholder with no queue behavior.
- React/Vite health page calls /api/health through the dev proxy.
- Voice modules under backend/app/voice are provenance copies only and are not imported by the app.

## M1 identity boundary
- `users` hold global login identity; `is_platform_owner` grants platform scope. `memberships` attach non-owner users to clinics with clinic_admin, receptionist or doctor roles.
- Access JWTs carry the selected clinic ID, but every request reloads the user, membership and clinic enabled state from PostgreSQL. Clinic routes take the current clinic from that server-side check and filter user/membership reads by it.
- Access and refresh JWTs share a database-backed session ID. Refresh rotation and logout revoke both token types immediately. Browser mutations require the CSRF cookie/header pair. Failed logins are counted by a keyed email fingerprint in the audit log.
- M1 adds no patient, lead, appointment, billing or call data. Production credentials and cloud services remain unprovisioned.

## Runtime and deployment boundary
- Production runtime must not depend on the developer's computer: frontend, API, worker, PostgreSQL, queue state, recordings/object storage, secrets, DNS and deployment jobs must be remote hosted services.
- Docker Compose and local `.venv`/`node_modules` are optional development tools only. The locally running Compose stack is not a production service and may be stopped without affecting a deployed environment.
- GitHub stores source and can run CI/CD; it is not the production runtime/database. CI/CD deploys to the selected cloud account using hosted credentials. No production secret belongs in the repository or on a developer workstation.
- Default deployment direction remains AWS `ap-south-1`, private S3 and cloud-hosted compute/worker. Exact AWS service layout is deferred until the owner creates the AWS account.

## Hosted database option under evaluation
- Supabase is a candidate for managed PostgreSQL only; it offers a Mumbai (`ap-south-1`) region, which can align with AWS-hosted app/worker services.
- Before selection, verify Postgres version, region/data-processing terms, plan/backup and recovery needs, connection limits, and private network access. Supabase region selection is a data-location control, not a compliance guarantee.
- The async SQLAlchemy/asyncpg backend must use an appropriate connection mode. Supabase transaction pooling does not support prepared statements; asyncpg requires `statement_cache_size=0` with that mode. A persistent worker can instead use a direct or session connection if network access and connection limits are suitable.
- Supabase has not been selected or provisioned. Official references: [regions](https://supabase.com/docs/guides/platform/regions), [Postgres connections and pooling](https://supabase.com/docs/guides/database/connecting-to-postgres), [backup and recovery](https://supabase.com/docs/guides/platform/backups), [data residency FAQ](https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq).

## Future isolation boundaries
Authentication supplies current clinic context. Services accept that context explicitly. Voice tools call services rather than querying tables directly. Provider adapters hold credentials server-side. S3 keys use clinic_id/year/month/call_id and buckets stay private. Queue jobs are claimed with FOR UPDATE SKIP LOCKED.
