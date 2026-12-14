# Changes and Security Impact

## 2026-12-14 — M0 Repo Bootstrap
- Created a fresh project baseline; the source repository remains read-only.
- Added a public health-only endpoint with constant status output; it does not query clinic data or expose settings.
- Added local Postgres/API/worker/frontend Compose services; Postgres, API and frontend publish only on loopback.
- Added example environment placeholders only. No actual API keys, tokens, patient records, recordings, database, .env or private keys are included.
- Copied the 13 blueprint-allow-listed legacy voice files. They are not imported by the M0 app. The copied security.py is Vobiz-specific, does not implement Fernet encryption, and must not authenticate VoiceLink streams.
- Audit status: no security audit run. No compliance claim.
- Review follow-up: corrected Postgres healthcheck shell variable expansion and root-relative pip requirements; strengthened the health test to fail if it requests a database session. No patient-data access surface was added.
- Architecture follow-up: documented that local Compose is development-only and production must run on hosted services. Recorded Supabase Mumbai PostgreSQL as an unevaluated provider option with connection-pooling and data-residency checks. No runtime or security controls changed.
