# Project Progress

## Staging bootstrap correction
- Fixed the staging workflow's nonexistent `frontend` service reference and the staging guide's nonexistent environment template. The EC2 host still needs `/opt/doccrm`, a private `infra/.env`, GitHub repo access, DNS, and GitHub Actions SSH secrets before staging can deploy.

## Current branch: Healthcare workspace experience (`codex/healthcare-workspace-experience`)
Status: Clinic-facing UI now presents the existing CRM capabilities as a connected healthcare workspace. Locally verified: 59 passed, 1 skipped backend pytest; 19 passed frontend Vitest; frontend production build passed; Ruff clean; `git diff --check` clean. External provider workflows remain unverified.

### Implemented in this module
- Replaced the scattered clinic navigation with a dark, responsive workspace grouped around Daily work, Automation, Connections, and Clinic configuration. The platform owner console remains separate.
- Added an overview using real dashboard, task, and call APIs, with empty states, error messaging, and direct paths to leads, calendar, setup, and sources.
- Added one team work view for clinic tasks, callbacks, and doctor alerts; task resolution and callback completion use existing authenticated clinic APIs.
- Added healthcare journey cards backed by the existing clinic setting toggles, plus source analytics backed by the existing source report API.
- Made the six-part clinic setup wizard easier to navigate with section progress and Back/Continue controls. Added role-aware navigation and frontend tests for journey toggling and handoff resolution.

### Needs later
- A true two-way WhatsApp conversations inbox and website chatbot. Current WhatsApp module covers sender/template configuration and automated messages.
- A visual journey builder and a natural-language workspace builder. Current journeys expose the five implemented healthcare automation toggles.
- A broader connected-app catalogue and OAuth flows. Current lead sources are Meta Lead Ads, Google lead webhook, website webhook, and existing Sheets export; provider credentials and live integration verification are still required.
- A dedicated AI agent test lab with chat/audio simulation. Current setup has prompt preview and a queued own-number test call.
- More granular customer segmentation/pipeline UX and an end-to-end clinic signup flow. Existing CRM is lead/patient based and setup begins after clinic/user provisioning.
- Live provider verification for VoiceLink, Vertex AI Gemini Live, Meta WhatsApp, Meta Lead Ads, and Google Sheets before any production use.

## Previous branch: M0–M16 Audit & Production-Readiness Remediation (`fix/m5-m10-review-remediation`)
Status: Consent proof enforcement (`0017_consent_proof_test_calls`), `test_call` separation, and full Ruff lint cleanup implemented and locally verified (**59 passed, 1 skipped** backend pytest, **17 passed** Vitest, `tsc -b && vite build` passed, Ruff `All checks passed!`, Compose `api`/`worker` rebuilt and `alembic check` clean at `0017_consent_proof_test_calls (head)`). Live VoiceLink, Vertex AI Gemini Live, Meta, and Google Sheets external provider calls remain unverified without live credentials.

### Remediated (Consent proof & Ruff lint pass — 2026-12-16)
- **Consent Proof Enforcement**: Enforced `consent_source`, `consent_at`, and non-empty `consent_proof` in `has_verified_lead_consent` / `check_dial_compliance` (`queue_compliance.py`) and across UI lead calls, `POST /api/v1/calls`, campaigns (`create_campaign`, `control_campaign`), automations (reminders, delay broadcasts, visit follow-ups, recalls), ingestion hooks, and missed-inbound callbacks. Manual `staff_entered` CRM leads without `consent_proof` are no longer auto-consented; added `PATCH /api/clinic/leads/{lead_id}/consent` and updated `CrmWorkspace.tsx` + `ClinicSetupWizard.tsx`.
- **Dedicated `test_call` Flow**: Migrated `CallJob` (`0017_consent_proof_test_calls.py`) to allow nullable `lead_id`/`patient_id` only for `job_type='test_call'` (`ck_call_jobs_lead_required`), removed `test_call:<user_id>` synthetic lead records, and enforced `confirmed_own_or_test_number` + `clinic_admin` verification + `DndNumber`/`Patient` opt-out checks.
- **Ruff & Coverage**: Fixed all 7 Ruff findings in `app/voice/{g711.py,media_bridge.py,voicelink_client.py}` and `tests/legacy/test_voicelink.py`; removed `extend-exclude` in `backend/pyproject.toml` and updated `Makefile` `lint` target; added `backend/tests/test_consent_enforcement.py` and updated CSV import consent assertions in `backend/tests/test_crm.py`.

### Remediated (M5–M10 review)
- **Security (#1–#4)**: Enforced `verify_inbound_hook_signature` on inbound WebSocket `/api/voicelink/stream` (`voice.py`); enforced raw-body `X-Hub-Signature-256` HMAC + 256 KB limit on `/api/hooks/meta/webhook` (`api/ingestion.py`); encrypted `calls.tool_logs_enc` and `calls.extracted_enc` (`0015_m16_security_remediation.py`, `healthcare_tools.py`, `post_call.py`); moved Meta Graph `page_token` to `Authorization: Bearer` header with `allow_redirects=False` (`services/ingestion.py`).
- **Logic (#5–#9, #14)**: Wired `VoiceLinkClient.add_lead` into `process_queue_batch` (no longer marks jobs `completed` without dialing) and terminal webhook job completion (`queue_compliance.py`, `voice_calls.py`); bound `VoicePipelineSession` + `input_worker`/`output_worker` to `CallMediaBridge` in `voicelink_stream` and removed discarded session in `call_lead`; added `call_jobs.idempotency_key` + active-job reuse in `ingest_lead_and_enqueue`; added `post_processed_at` guard in `process_call_end`; added Pydantic v2 argument validation (`TOOL_ARG_SCHEMAS`) in `HealthcareToolExecutor`.
- **Config, Performance & Deploy (#10–#13, #15)**: Synced `.env.example` & `config.py` (`JWT_SECRET`, `ENCRYPTION_KEY`, `VOICELINK_API_TOKEN`, `META_GRAPH_BASE_URL`, `validate_production_secrets`); rewrote `source_report` as SQL `GROUP BY` aggregate; paginated `list_campaigns` with batched counts; updated `.github/workflows/deploy-staging.yml` to run `alembic upgrade head` before rolling out API/worker containers.

## Previous module: M16 Production go-live & security pass
Status: M16 complete and locally verified on branch `feat/m16-production-security`; all blueprint modules M0–M16 implemented

### M16 implemented
- Added sliding-window rate limiting (`backend/app/core/rate_limit.py`) on `/api/auth/login` and webhook/VoiceLink hooks (`/api/hooks/*`, `/api/voicelink/inbound`, `/api/voicelink/webhook`), strict `CORS_ORIGINS` allowlist, and optional `SENTRY_DSN` hook (`backend/app/core/config.py`, `backend/app/main.py`).
- Added clinic-scoped `POST /api/clinic/patients/{patient_id}/delete-request` (`backend/app/api/crm.py`) for DPDP erasure/anonymization (anonymizes `Patient` PII, `Note.content_enc`, `Call` transcripts/summaries, cancels pending `CallJob`s, and logs `AuditLog`).
- Added `docs/RUNBOOK.md` (backup/restore test procedure, `/api/health` uptime check, CloudWatch alarms, `clinicapp.bsgdigitalmedia.com` isolation) and `.github/workflows/deploy-prod.yml` (tag `v*` production deploy).
- Added `backend/tests/test_security_m16.py` (rate limit, CORS, DPDP delete request, cross-clinic isolation pass, and 5-parallel-call concurrency test).
- Verified Ruff (`0 remaining`), backend `pytest` (`51 passed, 1 skipped`), frontend Vitest (`17 passed`), and `tsc -b && vite build`.

## Previous module: M15 Tier 1 / Tier 2, Feature Toggles, Public API v1, Webhooks & Sheets
Status: M15 complete and locally verified on branch `feat/m15-tiers-public-api` (`3af3b00`)

### M15 implemented
- Added `clinics.tier_preset`, `clinics.feature_flags`, `api_keys`, `outbound_webhooks`, `outbound_webhook_deliveries`, and `sheet_configs` (`0014_m15_tiers_public_api.py`).
- Built `backend/app/services/platform_api.py`, `backend/app/api/public_v1.py` (`POST /api/v1/leads`, `POST /api/v1/calls`, `GET /api/v1/calls/{call_id}`), and `backend/app/api/platform_config.py` (owner tier presets `api_only` / `ads_sheet` / `full_crm`, clinic API keys, outbound webhooks, Google Sheets export).
- Hooked `call.completed` outbound webhook + Sheets export into `post_call.py`, `appointment.booked` outbound webhook into `appointments.py`, and `process_outbound_webhooks` retries into `workers/main.py`.
- Added `frontend/src/PlatformApiWorkspace.tsx` (`API & webhooks` tab under Clinic Settings).
- Verified Ruff (`0 remaining`), backend `pytest` (`49 passed, 1 skipped` including `test_platform_api.py`), frontend Vitest (`17 passed`), and `tsc -b && vite build`.

## Previous module: M14 Wallet and billing
Status: M14 complete and locally verified on branch `feat/m14-wallet-billing` (`1d0f588`)

### M14 implemented
- Added `price_plans`, `wallets`, `wallet_ledger`, and `calls.billed_paise` / `calls.provider_cost_paise` (`0013_m14_wallet_billing.py`).
- Built `backend/app/services/billing.py` & `backend/app/api/billing.py`: `ensure_wallet`, `has_sufficient_balance` pre-dial enforcement (`admit_outbound_call` + `check_dial_compliance`), idempotent `credit_wallet` (owner console manual credit with note & `AuditLog`), idempotent `bill_call_end` (`ceil(duration_sec) * per_second_paise` on terminal webhook), `GET /api/clinic/wallet` (balance, available minutes, low-balance flag, ledger, usage by day), and `GET /api/owner/cost-report` (clinic billed vs provider cost = margin).
- Built `frontend/src/BillingWorkspace.tsx` (`ClinicWalletPanel` under Settings -> `Wallet & billing` and `OwnerBillingPanel` under Owner console -> `Wallets & margin`).
- Verified Ruff (`0 remaining`), backend `pytest` (`47 passed, 1 skipped` including `test_billing.py`), frontend Vitest (`16 passed`), and `tsc -b && vite build`.

## Previous module: M13 Automation flows (Part A & Part B)
Status: M13 complete and locally verified on branch `feat/m13-automation-flows` (`8e13bb7`)

### M13 implemented
- Added `0012_m13_automation_flows.py` (`services.post_care_after_hours`, `appointments.service_id` & `visited_at`, `call_jobs.appointment_id` & `payload_json` + expanded `ck_call_jobs_type`, `clinic_tasks`, `doctor_alerts`).
- Added per-clinic flow toggles & timings (`reminder_enabled`, `reminder_hours_before`, `delay_enabled`, `delay_whatsapp_wait_minutes`, `post_care_enabled`, `review_enabled`, `review_hours_after`, `recall_enabled`) to `default_clinic_settings`, `SettingsBody`, and `ClinicSetupWizard.tsx`.
- Built `backend/app/services/automations.py`, `backend/app/api/automations.py`, and worker/compliance integration (`backend/app/workers/main.py`, `backend/app/services/queue_compliance.py`):
  - **M13-A**: `schedule_due_reminders` (N hours before appointment, default 3 h) and `POST /api/clinic/doctors/{doctor_id}/delay-broadcast` (WhatsApp first, AI `delay` call if unread after 10 min, cancelled as `whatsapp_read` if already read).
  - **M13-B**: `schedule_visit_followups` (2 h review + `post_care_after_hours` post-care), `handle_post_care_checkin` (`pain > 7` / bleeding / red flag -> `DoctorAlert` + `ClinicTask`), `handle_review_rating` (`4-5` -> WhatsApp `review_link`, `1-3` -> private complaint `ClinicTask`), and `create_recall_campaign` (inactive > N days / service filter).
- Added "Delay by X minutes" broadcast control to `frontend/src/CalendarWorkspace.tsx`.
- Verified Ruff (`0 remaining`), backend `pytest` (`45 passed, 1 skipped` including `test_automations.py`), frontend Vitest (`15 passed`), and `tsc -b && vite build`.

## Previous module: M12 Inbound AI receptionist
Status: M12 complete and locally verified on branch `feat/m12-inbound-receptionist` (`ec17112`)

### M12 implemented
- Added `inbound_mode` (`always_ai` | `after_hours_only` | `when_staff_busy`) to `default_clinic_settings`, `SettingsBody` (`backend/app/api/clinic_setup.py`), and Step 5 (`5. AI agent`) of `frontend/src/ClinicSetupWizard.tsx`.
- Built `backend/app/services/inbound.py` & `POST /api/voicelink/inbound` (`backend/app/api/voice.py`): DID-to-clinic lookup, normalized `+91` phone lookup (`Patient` + upcoming active `Appointment` context injected into inbound prompt) or auto-created `Patient` + `Lead` (`source="inbound_call"`, `consent_source="called_us"`).
- Added HMAC `inbound_hook_signature` verification on `POST /api/voicelink/inbound` and automatic 5-minute `callback` `CallJob` + `Callback` scheduling for missed/dropped inbound calls (both direct `missed=True` and `no_answer`/`busy`/`failed`/`cancelled` webhook statuses).
- Verified Ruff (`0 remaining`), backend `pytest` (`43 passed, 1 skipped` including `test_inbound.py`), frontend Vitest (`15 passed`), `tsc -b && vite build`, `alembic check` (`0011_m11_template_name (head)`), and Compose smoke (`/api/health` 200, frontend 200).

## Current module: M11 WhatsApp follow-ups
Status: M11 complete and locally verified on branch `feat/m11-whatsapp`; live Meta send/callback awaits clinic credentials & approved templates; M12+ remain pending

### M10 implemented
- Added `integrations` and `webhook_endpoints` tables (`0009_m10_lead_ingestion.py`) with encrypted provider tokens (`token_enc`) and hashed secrets (`secret_hash`, `verify_token_hash`).
- Built `backend/app/services/ingestion.py` & `backend/app/api/ingestion.py`: website webhook (`POST /api/hooks/{clinic_key}/lead`), Meta Lead Ads verify + `leadgen` Graph API fetch (`GET/POST /api/hooks/meta/webhook`), Google Ads lead webhook (`POST /api/hooks/google/lead`), campaign/form specialty routing, 30s speed-to-lead `new_lead` job enqueueing, and `GET /api/clinic/reports/sources`.
- Built `frontend/src/IntegrationsWorkspace.tsx` (Meta page connect, Google key, Website webhook, and Source attribution report).
- Verified Ruff (`0 remaining`), frontend Vitest (15 passed), Vite production build, and backend `pytest`.

## Previous module: M9 Calling queue and compliance
Status: Complete and verified on `feat/m9-queue-compliance` (`b690b37`)

### M9 implemented
- Added `dnd_numbers`, `campaigns`, and `call_jobs` tables (`0008_m9_queue_compliance.py`).
- Built `backend/app/services/queue_compliance.py`: `FOR UPDATE SKIP LOCKED` job claiming, `Asia/Kolkata` calling window checks + `next_window_start` deferral, `dnd_numbers` / `opted_out` cancellation, per-clinic concurrency checks, retry rules (`no_answer` +2h/+1d max 3, `busy` +30m, `callback` exact time), and auto-DND on `"call mat karo"`.
- Replaced worker placeholder (`backend/app/workers/main.py`) with active queue & stale-call watchdog loop.
- Added `/api/clinic/campaigns` (create, start, pause, stop, live counters), `/api/clinic/dnd`, `/api/clinic/call-jobs`, and `CampaignsWorkspace.tsx`.
- Verified backend `pytest` (33 passed, 1 legacy skip), Ruff (`All checks passed!`), frontend Vitest (14 passed), and Vite production build.

## Previous module: M8 Post-call intelligence & Milestone A Demo
Status: Complete and verified on `feat/m8-post-call-intelligence` (`635c0fc`)

### M8 implemented
- Added M8 post-call fields on `calls` (`summary_enc`, `extracted`, `score_reason`, `post_processed_at`) and `callbacks` table (`0007_m8_post_call.py`).
- Built `backend/app/services/post_call.py` (`analyze_transcript`, `process_call_end`): generates 3-line Hinglish summary (encrypted at rest), structured extracted fields, outcome, and lead score (`hot`/`warm`/`cold`), updates `Lead` stage/score/`LeadEvent`, and creates `Callback` tasks when requested.
- Added filtered `GET /api/clinic/calls`, `GET /api/clinic/calls/{id}`, `POST /api/clinic/calls/{id}/analyze`, `GET /api/clinic/dashboard`, `GET /api/clinic/callbacks`, `PATCH /api/clinic/callbacks/{id}`, and real `calls` on patient profile.
- Built `frontend/src/CallsWorkspace.tsx` (filters + call detail with summary, extracted JSON, transcript, tool logs) and real Dashboard cards (`Calls today`, `Connected %`, `Booked by AI`, `Hot leads`) in `App.tsx`.
- Added Milestone A demo script in `docs/DEMO.md`.
- Verified backend `pytest` (31 passed, 1 legacy skip), Ruff (`All checks passed!`), frontend Vitest (13 passed), and Vite production build.

## Previous module: M6 Voice core port & M7 Healthcare AI brain
Status: Complete and verified on `feat/m6-m7-voice-ai` (`c30d2db`)

### M6 + M7 implemented
- Documented LLM / JEV (Clef) / CDM (ScaleDown) / Clairic role separation and safety rules in `docs/AI_CALLING_MODELS.md`.
- Added `phone_numbers` and `calls` tables (`0006_m6_voice_calls.py`) with Fernet-encrypted `transcript_enc`, `tool_logs`, `recording_key` (`clinic_id/yyyy/mm/call_id.wav`), and `emergency_flagged`.
- Ported `g711`, `CallMediaBridge`, and `VoiceLinkClient` (`backend/tests/test_voicelink_bridge.py` active and passing); added async call admission, per-clinic concurrency cap, stale-call watchdog, `POST /api/calls/test`, `POST /api/clinic/leads/{id}/call`, `POST /api/voicelink/webhook` (HMAC `hook_key`), `WS /api/voicelink/stream`, and owner DID management (`/api/owner/phone-numbers`).
- Built M7 Healthcare AI brain: `backend/app/ai/prompt_builder.py` (Layers 1-3 + lead context), 12 clinic-scoped healthcare tools (`backend/app/ai/tools/healthcare_tools.py`), and `backend/app/ai/guardrails.py` (red-flag emergency + safe medical reply). Verified with 30 scripted Hinglish turns (`backend/tests/test_voice_and_ai.py`).
- Updated frontend: owner DID manager (`App.tsx`), `"Call this lead"` button (`CrmWorkspace.tsx`), and `"Test call"` button (`ClinicSetupWizard.tsx`).

## Previous module: M5 AWS staging deploy
Status: Complete and verified on `feat/m5-aws-staging-deploy` (`2dbefb4`)

### M5 implemented
- Added `infra/docker-compose.prod.yml`, `infra/Dockerfile.caddy`, `infra/Caddyfile` (HTTPS, `/api/*` WebSocket-capable reverse proxy, static frontend, header redaction in JSON logs), and `infra/.env.prod.example`.
- Added nightly `pg_dump` to private S3 script (`infra/scripts/backup_pg_to_s3.sh`) with 14-day retention and least-privilege IAM policy (`infra/iam/s3-backup-policy.json`).
- Added `.github/workflows/deploy-staging.yml` (on push to `main`: Ruff, pytest, Vitest, Vite build, then SSH deploy + `alembic upgrade head`).
- Added step-by-step manual AWS/DNS/EC2/S3/seed instructions in `docs/STAGING_DEPLOY.md`.
- Verified `docker compose --env-file infra/.env.prod.example -f infra/docker-compose.prod.yml config --quiet`, IAM JSON syntax, Ruff, pytest, Vitest, and Vite build.

## Previous module: M4 Appointments and calendar
Status: Complete and verified on `feat/m4-appointments` (`8ecb41d`)

### M4 implemented
- Added `appointments` table and migration `0005_m4_appointments.py` with partial unique index `uq_active_doctor_slot` preventing double-booking on active slots while allowing rebooking after cancellation.
- Added pure, tested slot/appointment service functions (`backend/app/services/appointments.py`): `find_slots`, `book_appointment`, `reschedule_appointment`, `cancel_appointment`, `mark_visited`, `mark_no_show`, `register_walk_in`.
- Added clinic-scoped APIs (`backend/app/api/appointments.py`) and populated `appointments` on `GET /api/clinic/patients/{patient_id}` (`backend/app/api/crm.py`).
- Added frontend day/week calendar (`frontend/src/CalendarWorkspace.tsx`) with click-to-book, drag-to-reschedule, appointment drawer, and walk-in registration.
- Verified PostgreSQL migration (`0005_m4_appointments`) + `alembic check` (no drift), backend `pytest` (22 passed, 1 legacy skip), Ruff (`All checks passed!`), frontend Vitest (11 passed), Vite production build, and rebuilt Compose smoke checks.

## Previous module: M3 Patient and lead CRM
Status: Complete and verified on `feat/m3-patient-lead-crm` (`8fed497`)

### M3 implemented
- Added Fernet encryption at rest (`backend/app/core/crypto.py`) for patient name, phone, and medical/staff notes, keyed HMAC-SHA256 phone lookup hash, and Indian E.164 (`+91`) phone normalization.
- Added M3 schema and migration `0004_m3_crm.py`: `patients`, `leads`, `lead_events`, `tags`, `notes`, `column_mappings`, `import_jobs`.
- Added clinic-scoped CRM APIs (`backend/app/api/crm.py`, `backend/app/services/crm.py`): lead filters, manual add-lead with `consent_source`, 8-stage pipeline with `lead_events` timeline, encrypted notes, tags, patient profile with `opted_out`/`dnd` flags, and mapped CSV/XLSX import with saved `column_mappings` and `queued_for_call` flag.
- Added frontend CRM workspace (`frontend/src/CrmWorkspace.tsx`): leads table + filters, 8-stage kanban with drag/stage change, lead drawer, patient profile, and column-mapping importer.
- Verified PostgreSQL migration (`0004_m3_crm`) + `alembic check` (no drift), backend `pytest` (20 passed, 1 legacy skip), Ruff (`All checks passed!`), frontend Vitest (10 passed), Vite production build, and rebuilt Compose smoke checks.

## Previous module: M2 Clinic setup and templates
Status: Complete and verified on `feat/m2-clinic-setup` (`d4d3392`)

### M2 implemented
- Added M2 schema and additive migration `0003_m2_clinic_setup.py`: `clinic_settings` (versioned JSON), `branches`, `doctors`, `services` (fee in paise), `doctor_schedules`, `schedule_exceptions`, `faqs`, `agent_templates`.
- Added Layer 1 master prompt (`backend/app/ai/prompts/master.md`), 7 copy-on-create `agent_templates` (`new_lead`, `inbound`, `reminder`, `delay`, `post_care`, `review`, `recall`), and `GET /api/clinic/agent-preview`.
- Added clinic-scoped setup APIs, CSV/XLSX fixed-column import (`/api/clinic/import/{kind}`), and `platform_owner`-only template editor endpoints (`/api/owner/clinics/{clinic_id}/templates`).
- Added 6-step frontend onboarding wizard (`ClinicSetupWizard.tsx`) and owner template editor UI.
- Verified PostgreSQL migration (`0003_m2_clinic_setup`) + `alembic check` (no drift), backend `pytest` (16 passed, 1 legacy skip), Ruff (`All checks passed!`), frontend Vitest (9 passed), Vite production build, and rebuilt Compose smoke checks.

## Previous module: M1 Tenancy, auth and owner console
Status: Complete and verified on `codex/m1-tenancy-auth` (`46fd581`)

### M1 implemented
- Clinics, users, clinic memberships, audit log and revocable refresh sessions with two additive Alembic revisions.
- Argon2 passwords, signed access/refresh cookies, CSRF checks, login throttle, current-clinic dependency and role guards.
- Owner clinic/admin APIs, clinic-admin user/role APIs, and clinic-scoped user lookup. A cross-clinic lookup returns 404.
- Role-aware login, owner and clinic frontend; environment-driven idempotent demo seed.
- PostgreSQL migration (`alembic upgrade head`) and `alembic check` passed with no drift. Backend: 12 passed, 1 legacy skip; Ruff clean. Frontend: 8 passed and production build passed.
- Rebuilt Compose images and verified `/api/health` (200), unauthenticated `/api/auth/me` (401), frontend (200), and temporary dev login/logout flow (200/204/401, cleaned up).

### M1 remaining
- GitHub connector is still not connected; private repo creation/push remains pending.

## Previous module: M0 Repo Bootstrap

### Done so far
- Read and extracted all 31 source blueprint pages; source PDF retained under docs/source.
- Created new repository on branch codex/m0-repo-bootstrap; old source repo remains unchanged.
- Added backend dependencies, health tests and route; backend tests pass (2 passed, 1 legacy module skipped by design).
- Added async SQLAlchemy session factory, Alembic wiring and worker placeholder.
- Added React health page; Vitest passes (2 tests) and Vite production build succeeds.
- Added Compose, Make targets, cross-AI rules and requirements/security docs.
- Copied 13 allowed voice files and legacy test; test is module-skipped until M6.

### Verified
- Compose stack is running with API on loopback port 8001, PostgreSQL on 5433, frontend on 5173 and worker placeholder; API health returns `ok`, frontend responds HTTP 200, and Alembic upgrade completes.
- Scoped Ruff passes; all 13 allow-listed voice files match source SHA-256 hashes; no forbidden files are tracked.
- Source repository was not edited. GitHub CLI is not installed and no remote is configured; private repo creation/push needs an authenticated GitHub connection.

### Publishing backlog
- Connect GitHub, create the private `Doc_CRM_AI_Calling` repository and push the current M1 branch and history.

## Needs later
- M2: clinic setup and templates.
- M5: AWS QA environment before any live VoiceLink calls.
- M6/M7: replace legacy persistence and Vobiz-specific assumptions with VoiceLink/Vertex interfaces. Clarify JEV and CDM before designing the call orchestration.


## M11 handoff state (15 December 2026)
- Added official Cloud API transport, encrypted clinic sender configuration, six template mappings, idempotent message log, signed status webhook, clinic admin setup screen, appointment confirmation queue, worker dispatch and actual AI tool dispatch.
- Lead timeline records queued, sent, delivered, read and failed states. The v2 master prompt avoids claiming a WhatsApp send after a failed tool result.
- Backend 40 passed, 1 skipped; focused Ruff passed with Windows mount executable-bit and baseline import-order warnings excluded. Frontend 15 passed and production build passed. PostgreSQL migrations 0010/0011 applied and Alembic check reported no drift.
- No live Meta send, approved template account check or production sign-off. See `docs/tasks/T-011.md`.

- The owner requested handoff before final regression. A previous backend run passed 40 tests, but the latest consent/tenant/worker edits are unverified. See docs/HANDOFF.md.

# Current module: Signup and Google sign-in
Status: implementation in progress; requires Google OAuth web client ID and staging deployment.

### Implemented
- Added email/password workspace signup, encrypted name/mobile profile fields, clinic-admin membership and clinic defaults.
- Added Google Identity Services sign-in with verified ID-token handling and a configurable client ID.
- Redesigned signed-out view as responsive sign-in/create-account page and pointed staging workflow to the existing EC2 checkout.
- Added Alembic migration `0018_signup_profile_fields`.

### Needs later
- Configure Google OAuth web client ID in staging `infra/.env` and allow `https://crm.doc.bsgdigitalmedia.com` as an authorized origin.
- Push and deploy migration `0018` to staging after Git write access is available.
