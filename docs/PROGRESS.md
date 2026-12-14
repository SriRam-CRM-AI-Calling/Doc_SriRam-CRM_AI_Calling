# Project Progress

## Current module: M1 Tenancy, auth and owner console
Status: M1 checkpoint committed for Antigravity handoff; final verification and private GitHub push remain pending

### M1 implemented
- Clinics, users, clinic memberships, audit log and revocable refresh sessions with two additive Alembic revisions.
- Argon2 passwords, signed access/refresh cookies, CSRF checks, login throttle, current-clinic dependency and role guards.
- Owner clinic/admin APIs, clinic-admin user/role APIs, and clinic-scoped user lookup. A cross-clinic lookup returns 404.
- Role-aware login, owner and clinic frontend; environment-driven idempotent demo seed.
- PostgreSQL migration and Alembic metadata check passed. Backend: 12 passed, 1 legacy skip; Ruff clean. Frontend: 6 passed and production build passed.

### M1 remaining
- Run final tests/lint/build after latest auth and frontend review fixes; rebuild Compose images and repeat smoke checks. Earlier Compose smoke was successful before those fixes.
- The `main.py` startup signing-key guard was added after the last backend test run. Verify it with final checks.
- Finalize M1 security review, handoff and finishing commit. The current commit is a resumable checkpoint, not a completion claim.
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
