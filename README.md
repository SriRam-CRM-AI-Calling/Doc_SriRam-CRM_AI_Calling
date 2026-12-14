# Doctor CRM AI Calling

Fresh, multi-clinic healthcare CRM and voice-assistant repository. The supplied blueprint is the product source of truth.

## Local setup
1. Python 3.12 and Node.js 24 are required.
2. Create and activate a virtual environment, then run:
   - Windows: .venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
   - macOS/Linux: python -m pip install -r backend/requirements-dev.txt
3. In frontend, run npm ci.
4. Optionally start the local development stack with make up. The dashboard is at http://localhost:5173 and API health is at http://localhost:8001/api/health. This stack is not used by production.
5. PostgreSQL is bound to 127.0.0.1 only. infra/.env.example contains development-only placeholders; generate fresh credentials for any non-local environment.

## Production deployment boundary
Production must run entirely on hosted infrastructure and must not rely on this workstation, its Docker containers, local database volume, `.venv`, or `node_modules`. GitHub is the source/CI/CD control plane; deploys go to the selected cloud account. The current target direction is AWS `ap-south-1`; Supabase hosted PostgreSQL is still under evaluation. No cloud infrastructure has been provisioned yet.

## Checks
- make test
- make lint
- make migrate

## Scope
M0 only establishes the health page, async database/migration wiring, local Compose, and copied but unwired VoiceLink/Gemini source files. Follow docs/PROGRESS.md and docs/HANDOFF.md before starting another module. No production or live telephony configuration is included.
