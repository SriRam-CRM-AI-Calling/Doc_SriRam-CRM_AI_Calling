.PHONY: up down test lint migrate seed

up:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml up --build

down:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml down

test:
	python -m pytest -c backend/pyproject.toml backend/tests -q
	cd frontend && npm test -- --run

lint:
	python -m ruff check --config backend/pyproject.toml backend/app/main.py backend/app/api backend/app/core backend/app/models backend/app/services backend/app/integrations backend/app/ai backend/app/workers backend/app/seed.py backend/tests/test_health.py backend/tests/test_identity.py backend/tests/test_clinic_setup.py backend/tests/test_crm.py backend/tests/test_appointments.py backend/tests/test_voicelink_bridge.py backend/tests/test_voice_and_ai.py backend/tests/test_post_call.py backend/tests/test_queue_compliance.py backend/tests/test_ingestion.py backend/tests/test_whatsapp.py backend/tests/test_inbound.py backend/tests/test_automations.py backend/tests/test_billing.py backend/tests/test_platform_api.py backend/tests/test_security_m16.py backend/tests/test_review_remediation.py backend/tests/test_audit_fixes.py backend/tests/test_m17_audit_remediation.py backend/alembic/env.py backend/alembic/versions
	cd frontend && npm run build

migrate:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml exec -T api python -m alembic -c alembic.ini upgrade head

seed:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml run --rm -e SEED_OWNER_EMAIL -e SEED_OWNER_PASSWORD -e SEED_ADMIN_EMAIL -e SEED_ADMIN_PASSWORD -e SEED_RECEPTIONIST_EMAIL -e SEED_RECEPTIONIST_PASSWORD api python -m app.seed
