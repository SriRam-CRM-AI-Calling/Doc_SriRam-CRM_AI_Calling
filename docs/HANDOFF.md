# Handoff

## Staging bootstrap correction
- Staging workflow now builds/starts `api`, `worker`, and `caddy` after migration. Staging guide uses `infra/.env.example` as the template and requires replacing development settings before container startup.
- The reported EC2 shell had no `/opt/doccrm` directory and the staging DNS name did not resolve; those are outstanding infrastructure setup steps.

## Healthcare workspace experience (current)
- Branch: `codex/healthcare-workspace-experience`
- Clinic UI now starts on a real-data overview and groups existing operations in one responsive workspace. New team tasks/callbacks/alerts, journey controls, and source analytics use existing authenticated, clinic-scoped APIs. The clinic setup wizard has a visible section progress stepper.
- Verification: backend pytest **59 passed, 1 skipped**; frontend Vitest **19 passed**; `npm run build`, Ruff, and `git diff --check` passed. Database-backed tests used the existing local Docker PostgreSQL instance. No backend schema, API, or production environment was changed in this module.
- Next work is listed under `Needs later` in `docs/PROGRESS.md`. In particular, the current product does not yet have Waca-style two-way inbox, builder, chatbot, app marketplace, or visual journey editor.

## Previous Branch and State
- Repository: `C:\Users\kr261\OneDrive\Desktop\DOC_CRM_AI_Calling`
- Branch: `fix/m5-m10-review-remediation`
- Status: Consent proof enforcement across all calling/enqueue paths, separate `test_call` modeling (`0017_consent_proof_test_calls`), and full Ruff lint coverage/fixes are complete and locally verified.

## Verified Checks (Latest Run)
- **Ruff lint**: `.venv\Scripts\python.exe -m ruff check --config backend/pyproject.toml backend/app backend/tests backend/alembic` -> **All checks passed!**
- **Backend pytest**: `.venv\Scripts\python.exe -m pytest -c backend/pyproject.toml backend/tests -q` -> **59 passed, 1 skipped, 4 warnings** (125.95s; includes `tests/test_consent_enforcement.py`).
- **Frontend tests & build**: `cd frontend; npm test -- --run; npm run build` -> Vitest **17 passed (17)**; `tsc -b && vite build` passed.
- **Database & Compose**:
  - Local Docker Compose `api` and `worker` rebuilt and running alongside `postgres`.
  - `alembic current` -> `0017_consent_proof_test_calls (head)`; `alembic check` -> `No new upgrade operations detected.`
- **Git check**: `git diff --check` -> exited with code `0`.

## Production Gate (Not Run Locally — External Providers)
- Live VoiceLink dial/stream/webhook execution (and confirming VoiceLink's exact production HMAC header contract), live Vertex AI Gemini Live WebSocket audio streaming, live Meta Cloud API/WhatsApp webhooks, and live Google Sheets API appends require real external provider credentials/endpoints before production go-live.
# Signup and Google sign-in
- Public email/password signup provisions a clinic and clinic_admin membership. Name and mobile fields are encrypted. Google Identity Services validates ID tokens server-side.
- Google sign-in remains hidden unless `GOOGLE_CLIENT_ID` is configured. For staging, add the OAuth client ID to `/home/ubuntu/Doc_SriRam-CRM_AI_Calling/infra/.env`; register `https://crm.doc.bsgdigitalmedia.com` as an authorized JavaScript origin in Google Cloud Console.
- Migration `0018_signup_profile_fields` must be applied by the staging deploy. GitHub Actions staging checkout path now matches the server's actual repo path.
- Git feature branch/commit/push and deployment remain pending: this workspace allows edits but denies writes under `.git`; the Google OAuth client ID is also not yet configured.
