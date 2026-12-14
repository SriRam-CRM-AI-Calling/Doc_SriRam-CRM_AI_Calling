# Decisions

| Date | Decision | Reason / status |
|---|---|---|
| 2026-12-14 | Fresh repository; old AI calling repo is read-only | Doctor CRM is a separate product. Reuse only the allow-listed voice files. |
| 2026-12-14 | Healthcare only for v1 | Other domains are out of scope. |
| 2026-12-14 | PostgreSQL 16 + async SQLAlchemy/Alembic | Multi-clinic isolation and transactional booking/jobs. |
| 2026-12-14 | PostgreSQL jobs table; no Redis/BullMQ in v1 | One Python worker is sufficient for the starting deployment. Revisit at 20+ clinics. |
| 2026-12-14 | VoiceLink + Gemini Live (Vertex) for v1 | One engine first; use separate client_id/bot for this project. |
| 2026-12-14 | Production is cloud-only; local Compose is optional development tooling | No production API, worker, database, storage, secret or deployment dependency may rely on the developer's computer. GitHub stores code and runs automation; it does not host the production runtime. |
| 2026-12-14 | AWS ap-south-1 and private S3 remain the target direction; cloud compute layout is pending AWS account setup | Keep production services remote and colocated where practical; configure infrastructure after the owner creates the AWS account. |
| 2026-12-14 | Supabase managed PostgreSQL is under evaluation, not selected | Mumbai ap-south-1 is available. Confirm data processing, plan/backups, Postgres version, connection mode/limits, and worker networking before choosing. Transaction pooling needs asyncpg prepared statements disabled. |
| 2026-12-14 | Platform owner is a global user flag; clinic roles live in memberships | A platform owner has no artificial clinic membership. Every clinic-facing query uses a real membership and enabled clinic. |
| 2026-12-14 | Argon2 plus signed access/refresh cookies and DB refresh sessions | Short access lifetime, refresh rotation/revocation, CSRF header, and server-side membership reload protect clinic boundaries. Production signing key is hosted secret; dev key is ephemeral. |
| 2026-12-14 | Demo seed reads passwords only from environment | Avoids committed default accounts while still creating the blueprint's owner, demo clinic, admin and receptionist. |
| 2026-12-14 | M0 does not implement JEV/CDM | Terms are not defined in the source blueprint; clarification is needed before voice/tool work. |
| 2026-12-14 | Local Compose publishes API on 8001 and Postgres on 5433 by default | Existing local services already use 8000 and 5432; both new ports remain bound to loopback. |
