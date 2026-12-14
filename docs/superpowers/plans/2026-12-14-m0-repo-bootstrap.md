# M0 Repo Bootstrap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Create an independent, runnable Doctor CRM repository baseline matching M0 of the blueprint.

**Architecture:** FastAPI owns the health endpoint and async SQLAlchemy/Alembic PostgreSQL wiring. A small React/Vite/TypeScript client calls that endpoint. Docker Compose runs PostgreSQL, API, placeholder worker, and frontend development server. Legacy voice files are copied verbatim into an isolated package and are not imported by the app.

**Tech Stack:** Python 3.12, FastAPI, Pydantic Settings v2, SQLAlchemy 2 async, Alembic, PostgreSQL 16, pytest, Ruff, React, Vite, TypeScript, Tailwind, shadcn/ui, Vitest.

**Spec:** docs/superpowers/specs/2026-12-14-m0-repo-bootstrap-design.md and docs/BLUEPRINT.md.

## Global Constraints
- Only implement M0; do not wire voice modules or start M1.
- Keep the source repository read-only.
- Copy only the 13 named voice modules and backend/tests/test_voicelink.py.
- Do not copy secrets, .env, private keys, API keys, tokens, database files, or recordings.
- Health returns status only; do not expose provider credentials.
- Add M0 security impact to docs/CHANGES.md.
- Use codex/m0-repo-bootstrap; do not commit to main.
- No external service, staging or production calls.

## Review Focus
- Health endpoint must work without a configured external provider.
- Frontend must show an explicit unavailable state when the API is down.
- Placeholder environment values must not be usable credentials.
- Copied voice modules must remain unwired despite old imports that do not resolve yet.
- Compose must not publish PostgreSQL on a public interface by default.

### Task 1: Backend health and database foundation

**Files:** backend/app/main.py, backend/app/api/health.py, backend/app/core/config.py, backend/app/core/database.py, backend/app/models/base.py, backend/alembic.ini, backend/alembic/env.py, backend/pyproject.toml, backend/requirements.txt, backend/tests/test_health.py, package initializers.

**Interfaces:** GET /api/health returns {"status":"ok"} without configuration data. Settings load from environment with safe local defaults. Async SQLAlchemy engine/session factory uses DATABASE_URL; health does not require a database connection.

- [ ] Write test_health_returns_status_only and test_health_does_not_require_database with FastAPI TestClient.
- [ ] Run pytest backend/tests/test_health.py -q; expect failure because app/route do not exist.
- [ ] Implement the minimum app, route, settings, async engine/session factory and Alembic environment.
- [ ] Run focused tests and Ruff; expect pass; verify response has no settings or secret fields.

### Task 2: Frontend health page

**Files:** frontend/package.json, frontend/index.html, frontend/vite.config.ts, frontend/tsconfig.json, frontend/src/main.tsx, frontend/src/App.tsx, frontend/src/styles.css, frontend/tailwind.config.ts, frontend/postcss.config.js, frontend/components.json, frontend/src/App.test.tsx.

**Interfaces:** Landing page requests GET /api/health and shows loading, healthy and unavailable states. VITE_API_BASE_URL may override the API origin; no secret is exposed to the browser.

- [ ] Write tests for healthy and unavailable API responses.
- [ ] Run npm test -- --run; expect failure because the page is not implemented.
- [ ] Implement the page and minimal Tailwind/shadcn-compatible setup.
- [ ] Run frontend tests and production build; expect pass.

### Task 3: Local infrastructure and handoff docs

**Files:** infra/docker-compose.yml, infra/Dockerfile.api, infra/Dockerfile.frontend, infra/.env.example, Makefile, .gitignore, AGENTS.md, CLAUDE.md, GEMINI.md, docs/BLUEPRINT.md, docs/PROGRESS.md, docs/DECISIONS.md, docs/HANDOFF.md, docs/architecture.md, docs/CHANGES.md, docs/tasks/T-001.md, docs/BRD.md, docs/FRD.md, docs/SRS.md, docs/SECURITY.md, backend/app/voice/README.md, backend/app/workers/main.py, backend/tests/legacy/README.md.

**Interfaces:** make up, make test, make lint, make migrate, and make seed are runnable entry points. Compose defines PostgreSQL 16, API, placeholder worker and frontend dev server, with PostgreSQL bound to localhost. docs/BLUEPRINT.md carries all 31 extracted pages. Handoff records M0, next module, JEV/CDM clarification, and blockers.

- [ ] Add a check for the exact copied voice inventory and source hash equality.
- [ ] Copy the 13 allow-listed modules verbatim and backend/tests/test_voicelink.py to backend/tests/legacy/test_voicelink.py; mark the legacy test skipped until M6.
- [ ] Add Compose, Make targets, example variables, cross-AI rules and requirements summaries.
- [ ] Run make test, make lint, frontend tests/build, Compose startup and an HTTP health request; compare output to M0 criteria.
- [ ] Scan repository for forbidden credential/data files and confirm the source repo did not change.
- [ ] Commit only this module with message M0: Repo bootstrap.

## Final verification
Required: backend pytest and Ruff, frontend Vitest and production build, Compose startup, HTTP health response, source-copy hash comparison, and git status. If Docker or dependency/network restrictions prevent a command, record exact output in docs/PROGRESS.md and leave M0 incomplete until resolved.
