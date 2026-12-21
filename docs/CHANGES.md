# Changes and Security Impact

## 2026-12-20 — Staging bootstrap corrections
- Updated the staging workflow to build and start `caddy`, the actual frontend-serving Compose service, rather than a nonexistent `frontend` service.
- Corrected the staging guide to copy the existing environment example and explicitly replace development settings before starting containers.
- **Security impact:** The guide now requires a non-example database password and staging-specific public URL and CORS origin. No credentials were committed.

## 2026-12-18 — Healthcare Workspace Experience
- Reorganized the clinic frontend into a grouped, responsive healthcare workspace with a data-backed overview and clinic-specific setup flow.
- Added views over existing clinic-scoped tasks, callbacks, doctor alerts, automation settings, and lead-source outcomes. Mutations use the existing authenticated clinic APIs and CSRF handling in `api.ts`.
- Kept admin-only setup, integrations, WhatsApp configuration, API keys, wallet, and team management behind role-aware navigation. Server authorization remains enforced by the existing routes.
- **Security impact:** No schema or provider credential handling changed. New screens do not persist patient data in browser storage. Clinic task details and call activity are shown only through existing authenticated APIs. No production access or external provider operation was performed.

## 2026-12-16 — Consent Proof Enforcement, `test_call` Separation & Full Ruff Lint Cleanup
- **Strict Pre-Dial Consent Proof Enforcement**:
  - Updated `has_verified_lead_consent` and `check_dial_compliance` in [queue_compliance.py](file:///C:/Users/kr261/OneDrive/Desktop/DOC_CRM_AI_Calling/backend/app/services/queue_compliance.py) to require `consent_source in VERIFIED_CONSENT_SOURCES`, `consent_at is not None`, and non-empty stripped `consent_proof` (plus clinic scoping) for every patient-lead call job, including worker retries.
  - Removed implicit consent on manual `staff_entered` CRM leads (`crm.py` API & service) when `consent_proof` is absent; added `PATCH /api/clinic/leads/{lead_id}/consent` to record explicit consent evidence (`LeadEvent(event_type="consent_recorded")`), and ensured CSV/XLSX import sets `queued_for_call` only when `consent_proof` is mapped and non-empty.
  - Enforced consent proof across all enqueue paths: `POST /api/clinic/leads/{lead_id}/call`, `POST /api/v1/calls`, `create_campaign`, `control_campaign("start")`, automations (`schedule_due_reminders`, `broadcast_doctor_delay`, `schedule_visit_followups`, `create_recall_campaign`), `ingest_lead_and_enqueue` (Meta/Google/Website hooks), and `schedule_missed_inbound_callback`.
  - Updated CRM and Setup Wizard UI ([CrmWorkspace.tsx](file:///C:/Users/kr261/OneDrive/Desktop/DOC_CRM_AI_Calling/frontend/src/CrmWorkspace.tsx), [ClinicSetupWizard.tsx](file:///C:/Users/kr261/OneDrive/Desktop/DOC_CRM_AI_Calling/frontend/src/ClinicSetupWizard.tsx)) for `consent_proof` capture, inline saving, and test-number confirmation.
- **Dedicated `test_call` Modeling**:
  - Removed synthetic `test_call:<user_id>` `Patient`/`Lead` creation from `POST /api/calls/test`; made `CallJob.lead_id` and `CallJob.patient_id` nullable for `job_type='test_call'` (`0017_consent_proof_test_calls.py` with `ck_call_jobs_lead_required`), requiring `confirmed_own_or_test_number=True` and `clinic_admin` membership while still checking `DndNumber` and `Patient` opt-out/DND records.
- **Ruff Lint Coverage**:
  - Fixed all 7 Ruff findings in `app/voice/g711.py`, `app/voice/media_bridge.py`, `app/voice/voicelink_client.py`, and `tests/legacy/test_voicelink.py`, removed `extend-exclude` from [pyproject.toml](file:///C:/Users/kr261/OneDrive/Desktop/DOC_CRM_AI_Calling/backend/pyproject.toml), and updated the `Makefile` `lint` target to include active voice files and tests.

## 2026-12-15 — M0–M16 Second Review Remediation (17 Issues)
- **Live Voice Stream & Dial Queuing**:
  - Added [live_session.py](file:///C:/Users/kr261/OneDrive/Desktop/DOC_CRM_AI_Calling/backend/app/ai/live_session.py) (`GeminiLiveSession`) and wired `voicelink_stream` (`create_live_session`) to forward inbound caller mu-law audio -> Gemini Live -> agent mu-law audio, barge-in, mid-call DB tool execution, and encrypted transcript persistence.
  - Updated `POST /api/calls/test`, `POST /api/clinic/leads/{lead_id}/call`, and `POST /api/v1/calls` to create real `CallJob` rows (`queued: True, dialed: False`) using the supplied test phone (`phone_enc`) and reusing pre-allocated `Call` IDs in `process_queue_batch`.
- **Consent & Compliance**:
  - `POST /api/v1/calls` requires explicit `consent_source`, `consent_proof`, and `consent_at` (or an existing clinic lead with verified consent & proof), persisting `Lead.consent_proof` (`0016_m17_audit_remediation`).
  - `check_dial_compliance` validates clinic-scoped lead consent pre-dial and cancels unconsented `CallJob` + `Call` rows.
  - `process_queue_batch` releases `FOR UPDATE SKIP LOCKED` row locks before external VoiceLink HTTP requests and sends `Idempotency-Key` + expiring `stream_token` + clean webhook URLs without `hook_key` query parameters.
- **Webhook Security, SSRF, PII Encryption & Replay Protection**:
  - Added durable DB-backed `WebhookReplayEvent` (`verify_voicelink_raw_signature_db`) rejecting replayed signed `(timestamp, raw_body)` payloads even when `X-VoiceLink-Event-Id` changes. (VoiceLink's exact HMAC signature header contract remains to be confirmed against live VoiceLink docs/sandbox before production cutover.)
  - Redacted query parameters (`hook_key`, `token`, `key`, `secret`) and sensitive headers in `infra/Caddyfile` (`caddy validate` passed).
  - Pinned Google OAuth token exchange in `_append_google_sheet_row` to fixed allowlisted `https://oauth2.googleapis.com/token` with `allow_redirects=False` and URL-encoded sheet paths.
  - Encrypted `OutboundWebhookDelivery` payloads (`payload_enc`), kept `payload_json` scrubbed of medical summaries/extracted notes, passed controlled non-empty `extracted` fields from `process_call_end`, and expanded DPDP patient delete-request scrubbing to ALL `OutboundWebhookDelivery` statuses (`pending`, `delivered`, `failed`).
  - Added 128 KB size-bounded streaming JSON reads (`webhook_body_size_middleware`, `_read_bounded_json`), bounded Pydantic schemas on Google/Website ingestion hooks, and secret verification before JSON parsing on `website_lead_hook`.
- **Appointments, Automations, Billing, Tools & Cleanup**:
  - Enforced clinic-scoped `Service` validation in `book_appointment` and `schedule_visit_followups`; upgraded `schedule_visit_followups` to keyset pagination with batched queries (fixing the 100-row cap).
  - Aligned `save_patient_details` Pydantic schema (`extra="forbid"`) 1:1 with `TOOL_DEFINITIONS`, and batched `DoctorSchedule` queries in `_tool_get_doctor_info`.
  - Moved default billing rates into `Settings`, added `PUT /api/owner/default-price-plan`, and respected `measured_provider_cost_paise` in `bill_call_end`.
  - Invoked `validate_production_secrets()` in FastAPI `lifespan` startup; removed 10 unused legacy `backend/app/voice/` files containing loan-recovery and Vobiz references.

## 2026-12-15 — M0–M4 & M11–M16 Audit Remediation (plus remaining M5–M10 blockers)
- **Config & Secrets**: Added typed `VOICELINK_*`, `GOOGLE_CLOUD_*`, `GEMINI_MODEL`, `public_base_url`, and `trusted_proxy_ips` to `Settings`; `validate_production_secrets()` rejects default dev DB password or missing secrets in non-dev environments; `SENTRY_DSN` raises `RuntimeError` if `sentry_sdk` is missing; `.github/workflows/deploy-prod.yml` reads `${{ vars.PROD_HEALTH_URL }}`.
- **Crypto**: Replaced ephemeral dev Fernet key generation with a deterministic dev-only fallback key; non-dev requires explicit `ENCRYPTION_KEY`.
- **Tenant & Webhook Security**:
  - Meta webhook (`POST /api/webhooks/meta`) now verifies `X-Hub-Signature-256` per `entry` page secret so one clinic's secret cannot authorize another clinic's page events.
  - VoiceLink webhook (`_verify_voicelink_hook`) supports raw-body HMAC-SHA256 (`timestamp.raw_body`) with 300s skew check and replay dedupe, required in production.
  - Missed inbound callback scheduling is idempotent per `call_id` (`missed_inbound:{call_id}`).
  - Outbound webhooks enforce HTTPS-only, block private/loopback/link-local/reserved IPs via `socket.getaddrinfo` at save and send time, and disable HTTP redirects.
  - Rate limiter reads `X-Forwarded-For` only from `settings.trusted_proxy_ips`, prunes stale keys, and scopes hook buckets by path+IP.
- **PII & Data Lifecycle**:
  - `POST /api/clinic/patients/{patient_id}/delete-request` now also clears `Lead` PII fields, `Call.recording_key`, `ClinicTask.details`, `DoctorAlert.message`, and cancels/redacts pending `OutboundWebhookDelivery` rows.
  - CSV/XLSX imports stream rows with a 2 MB read limit and 500-row cap, restricting `custom_fields` to allowlisted non-sensitive keys and storing extras in encrypted `Note`.
- **Appointments, Billing & Automations**:
  - Enforced `Lead.patient_id == patient.id`, `Branch.clinic_id == clinic_id`, schedule branch compatibility, valid appointment status transitions (`409` on closed status), and `422` for invalid date query params.
  - Wallet `has_sufficient_balance()` returns `False` when no wallet exists and requires minimum 60s reserve; `credit_wallet` and `bill_call_end` lock the wallet row with `SELECT ... FOR UPDATE`.
  - Removed synthetic `consent_source="clinic_visit"` lead creation; automations require verified consent or create a staff `ClinicTask`; visit follow-up scan bounded to last 7 days (`limit(100)`).
- **Voice Pipeline, Sheets & WhatsApp**:
  - `VoicePipelineSession` forwards caller audio and delivers agent audio via `bridge.send_audio`; `process_queue_batch` builds absolute HTTPS/WSS URLs from `public_base_url`.
  - Implemented Google Sheets v4 append (`_append_google_sheet_row`) with service-account RS256 JWT exchange and validated `client_email` + `private_key` on `PUT /api/clinic/sheets`.
  - Added `review_link`, `delay_minutes`, `new_suggested_time`, and `doctor_name` WhatsApp template variables.

## 2026-12-15 — M5–M10 Review Remediation
- Enforced `verify_inbound_hook_signature` on `/api/voicelink/stream` WebSocket before `accept()`, and raw-body `X-Hub-Signature-256` verification + 256 KB cap on `/api/hooks/meta/webhook`.
- Added `calls.tool_logs_enc`, `calls.extracted_enc` (migrating existing plaintext rows in `0015_m16_security_remediation.py`), and `call_jobs.idempotency_key`.
- Moved Meta Graph token from URL query parameter to `Authorization: Bearer` header with `allow_redirects=False`, and added Pydantic v2 schema validation for all 12 AI tools.

## 2026-12-15 — M16 Production go-live & security pass
- Added sliding-window rate limiting (`429 Too Many Requests`) on `/api/auth/login` and `/api/hooks/*`, `/api/voicelink/inbound`, `/api/voicelink/webhook`, and enforced strict `CORS_ORIGINS` allowlist in `CORSMiddleware`.
- Added clinic-scoped `POST /api/clinic/patients/{patient_id}/delete-request` (`clinic_admin` + CSRF) to anonymize patient PII, notes, and call transcripts/summaries, cancel pending jobs, and record `AuditLog`.
- Documented backup/restore verification and production isolation (`clinicapp.bsgdigitalmedia.com`) in `docs/RUNBOOK.md` (without claiming regulatory certification).

## 2026-12-15 — M15 Tier 1 / Tier 2, Public API v1, Webhooks & Sheets
- Added `api_keys` (SHA-256 `key_hash` only; raw key shown once at creation), `outbound_webhooks` (Fernet-encrypted `secret_enc` for `X-DocCRM-Signature` HMAC-SHA256), `outbound_webhook_deliveries`, and `sheet_configs` (Fernet-encrypted `service_account_enc`), never returned by any API.
- Scoped `/api/v1/*` routes strictly to the authenticated API key's `clinic_id` and enforced `public_api` feature flag.
- Restricted `/api/owner/clinics/{id}/tier` to `platform_owner` with CSRF and `AuditLog`.

## 2026-12-15 — M14 Wallet and billing
- Added `price_plans`, `wallets`, and `wallet_ledger` (`0013_m14_wallet_billing.py`) with clinic-scoped `clinic_id` and unique `(clinic_id, idempotency_key)` idempotency constraint.
- Enforced server-side wallet balance check (`balance_paise > 0`) before dialing in `admit_outbound_call` and `check_dial_compliance`; running calls finish and are debited once per call (`call:{call_id}`) in `bill_call_end`.
- Restricted `/api/owner/wallets`, `/api/owner/clinics/{id}/wallet/credit`, and `/api/owner/cost-report` to `platform_owner` with CSRF and `AuditLog`; restricted `/api/clinic/wallet` to `clinic_admin` scoped to authenticated `clinic_id`.

## 2026-12-15 — M13 Automation flows (Part A & Part B)
- Added `clinic_tasks` and `doctor_alerts` (`0012_m13_automation_flows.py`); all automation routes (`/api/clinic/doctors/{id}/delay-broadcast`, `/api/clinic/automations/*`, `/api/clinic/tasks/*`, `/api/clinic/alerts`) require clinic-scoped authentication, role checks, and CSRF on writes (cross-clinic task/alert access returns empty/404).
- Enforced per-clinic flow toggles and `delay` WhatsApp-read suppression in `check_dial_compliance` before dialing.
- Post-care check-ins with `pain > 7`, bleeding, or red-flag keywords immediately create an urgent `DoctorAlert` and `ClinicTask` without diagnosing or recommending medicines.

## 2026-12-15 — M12 Inbound AI receptionist
- Enforced HMAC `hook_key` (`inbound_hook_signature(did)`) verification on `POST /api/voicelink/inbound`; invalid signatures are rejected with `403 Forbidden`.
- Scoped caller lookup (`phone_lookup_hash(clinic_id, e164)`) and upcoming appointment queries strictly by the DID's authenticated `clinic_id`.
- Auto-created callers record `source="inbound_call"` and `consent_source="called_us"` before scheduling any 5-minute missed-call callback.

## 2026-12-15 — M10 Lead ingestion
- Added `integrations` and `webhook_endpoints` (`0009_m10_lead_ingestion.py`). Meta page tokens and Google keys are Fernet-encrypted at rest (`token_enc`) and webhook secrets are SHA-256 hashed (`secret_hash`); no API returns secrets or tokens, even masked.
- Enforced header/token verification on all public ingestion hooks (`X-Webhook-Secret`, `hub.verify_token`, `google_key`) and `clinic_admin` + CSRF on integration configuration routes.

## 2026-12-15 — M9 Calling queue and compliance
- Added `dnd_numbers` (Fernet-encrypted phone + clinic-scoped HMAC hash), `campaigns`, and `call_jobs` (`0008_m9_queue_compliance.py`).
- Enforced pre-dial compliance before every queued dial: clinic enabled, wallet stub, campaign running, DND/opt-out check, `Asia/Kolkata` calling window, and max attempts; `"call mat karo"` in post-call analysis automatically adds to `dnd_numbers` and cancels pending jobs.

## 2026-12-15 — M8 Post-call intelligence
- Added Fernet-encrypted `calls.summary_enc`, structured `calls.extracted`, `calls.score_reason`, and clinic-scoped `callbacks` table (`0007_m8_post_call.py`).
- Enforced `clinic_id` scoping on call analysis, dashboard aggregates, callbacks, and filtered call queries (cross-clinic access returns 404).

## 2026-12-15 — M6 Voice core port & M7 Healthcare AI brain
- Added `phone_numbers` and `calls` tables; `calls.transcript_enc` is Fernet-encrypted at rest and all clinic call/lead routes filter by `clinic_id` (cross-clinic access returns 404).
- Enforced HMAC `hook_key` verification on `/api/voicelink/webhook` and `/api/voicelink/stream`, per-clinic concurrency caps, and `opted_out`/`dnd` blocking (`409`) before dialing leads.
- Enforced `clinic_id` scoping on all 12 AI healthcare tools (`backend/app/ai/tools/healthcare_tools.py`), live red-flag emergency escalation (`112` default + clinic instructions), and fixed safe reply for medicine/dose/diagnosis questions.
- Documented LLM, Jev/Clef, and CDM/Clairic safety boundaries in `docs/AI_CALLING_MODELS.md` (schema format != factual accuracy; DB validation required).

## 2026-12-15 — M5 AWS staging deploy
- Added `infra/docker-compose.prod.yml` and `infra/Caddyfile` with automatic HTTPS, security headers (`HSTS`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`), internal-only `postgres`/`api`/`worker` network, and log redaction for `Cookie`, `Set-Cookie`, `Authorization`, and `X-CSRF-Token`.
- Added `infra/iam/s3-backup-policy.json` scoped strictly to the private S3 bucket and `infra/scripts/backup_pg_to_s3.sh` using SSE-S3 (`AES256`) and 14-day retention.
- No real AWS credentials, `.env` files, or secrets are committed (`infra/.env.prod.example` contains placeholders only).

## 2026-12-14 — M4 Appointments and calendar
- Added `appointments` table with `clinic_id` filtering, doctor row locking (`FOR UPDATE`), and partial unique index `uq_active_doctor_slot` preventing double-booking of active slots.
- Enforced `clinic_admin`/`receptionist` + CSRF checks on appointment booking, rescheduling, cancellation, visited/no-show, and walk-in mutations; `doctor` has read-only access and cross-clinic requests return 404.

## 2026-12-14 — M3 Patient and lead CRM
- Added Fernet encryption at rest for `patients.name_enc`, `patients.phone_enc`, and `notes.content_enc`, plus a keyed HMAC-SHA256 `phone_hash` for clinic-scoped lookup and deduplication. Production requires `ENCRYPTION_KEY` at startup.
- Enforced `clinic_id` filtering on all `patients`, `leads`, `lead_events`, `tags`, `notes`, `column_mappings`, and `import_jobs` queries; cross-clinic access is tested to return 404.
- Enforced `clinic_admin`/`receptionist` + CSRF checks on CRM writes and imports, while `doctor` has read-only access. Persisted `consent_source`, `consent_at`, `opted_out`, and `dnd` flags.

## 2026-12-14 — M2 Clinic setup and templates
- Added clinic-owned setup tables (`clinic_settings`, `branches`, `doctors`, `services`, `doctor_schedules`, `schedule_exceptions`, `faqs`, `agent_templates`), each carrying `clinic_id` and filtered by the authenticated clinic context; cross-clinic deletes and schedule references return 404.
- Enforced `clinic_admin` role + CSRF checks on all clinic setup mutations and `platform_owner` role + CSRF checks on `agent_templates` edits; `receptionist` and `doctor` roles have read-only access.
- Bounded CSV/XLSX uploads to `.csv`/`.xlsx` extensions, 2 MB max size, and 500 max rows with Pydantic validation.
- Versioned `clinic_settings` and `agent_templates` writes with `audit_log` entries (`settings_updated`, `template_updated`). No patient records, credentials, or live VoiceLink calls were added.

## 2026-12-14 — M1 Tenancy and authentication
- Added authenticated clinic/owner APIs and database-backed role checks. Clinic user reads and writes constrain membership queries by the authenticated clinic ID; a cross-clinic receptionist lookup is tested to return 404.
- Added Argon2 password hashes, signed short-lived access cookies, database-backed rotating sessions that revoke access and refresh tokens on logout, host-only httpOnly auth cookies, a readable CSRF cookie/header pair, and DB-backed failed-login throttling. Production requires a separately supplied signing secret.
- Added audit rows for login, user create, role change, clinic state changes and logout. Email/password input limits and unique constraints are enforced; API responses contain no password hashes, tokens or provider credentials.
- Demo seed requires environment-provided email/password values. No seed credentials or patient records are committed. Local Compose remains development-only; no production data or calls were touched.
- Verification follow-up: fixed import ordering in `backend/app/main.py` for Ruff; verified backend pytest (12 passed, 1 legacy skip), Ruff, frontend Vitest (8 passed), Vite production build, `alembic check`, and rebuilt Compose smoke checks (health, unauthenticated 401, frontend 200, and temporary login/logout cleaned up afterwards).
- Remaining security work: cloud secret management and deployment, formal security audit, password reset, and future clinic/patient encryption. No compliance certification claimed.

## 2026-12-14 — M0 Repo Bootstrap
- Created a fresh project baseline; the source repository remains read-only.
- Added a public health-only endpoint with constant status output; it does not query clinic data or expose settings.
- Added local Postgres/API/worker/frontend Compose services; Postgres, API and frontend publish only on loopback.
- Added example environment placeholders only. No actual API keys, tokens, patient records, recordings, database, .env or private keys are included.
- Copied the 13 blueprint-allow-listed legacy voice files. They are not imported by the M0 app. The copied security.py is Vobiz-specific, does not implement Fernet encryption, and must not authenticate VoiceLink streams.
- Audit status: no security audit run. No compliance claim.
- Review follow-up: corrected Postgres healthcheck shell variable expansion and root-relative pip requirements; strengthened the health test to fail if it requests a database session. No patient-data access surface was added.
- Architecture follow-up: documented that local Compose is development-only and production must run on hosted services. Recorded Supabase Mumbai PostgreSQL as an unevaluated provider option with connection-pooling and data-residency checks. No runtime or security controls changed.

## 2026-12-15 M11 WhatsApp adapter started
Security impact: the initial transport keeps the token in memory, sends it only as a bearer header to the fixed Graph API host, validates sender and recipient identifiers, and requires a supplied open customer-service window for free text. It does not log token or response body. No live WhatsApp send occurred. Clinic-scoped encrypted storage, signed status webhook, idempotent message log and patient consent enforcement remain required before this adapter is wired into business flows.

## 2026-12-15 M11 WhatsApp implementation assembled
Implemented the Meta Cloud API transport, encrypted clinic sender setup, six clinic-scoped template mappings, durable message log, appointment confirmation outbox, worker dispatch, AI tool dispatch, signed delivery-status webhook and clinic admin UI. Lead timeline now records WhatsApp transitions. Added healthcare master prompt v2 for accurate send-failure wording. The existing Neev Baileys code was reviewed only for isolation and uncertain-send design. Automated evidence: backend 40 passed and 1 skipped; frontend 15 passed and build passed; PostgreSQL migration 0010/0011 and Alembic check passed. Real Meta credentials, template approval, live sends and callbacks remain unverified. See `docs/tasks/T-011.md` and `docs/SECURITY.md`.

Final regression and module commit are pending after the owner's handoff request. No live send was made.

# Signup and Google sign-in
- Added public email/password signup that creates a clinic workspace and clinic-admin membership; profile name and mobile are encrypted at rest.
- Added Google Identity Services sign-in with server-side ID-token verification. Google sign-in stays hidden until `GOOGLE_CLIENT_ID` is configured.
- Added migration `0018_signup_profile_fields` and aligned staging deploy workflow with the EC2 repository path reported by the operator.
- Security impact: public signup only grants clinic_admin in a newly-created clinic; Google tokens are verified against the configured OAuth client ID; no Google token or raw mobile is persisted.
