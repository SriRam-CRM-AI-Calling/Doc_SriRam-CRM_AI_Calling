.PHONY: up down test lint migrate seed

up:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml up --build

down:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml down

test:
	python -m pytest -c backend/pyproject.toml backend/tests -q
	cd frontend && npm test -- --run

lint:
	python -m ruff check --config backend/pyproject.toml backend/app/main.py backend/app/api backend/app/core backend/app/models backend/app/workers backend/tests/test_health.py backend/alembic/env.py
	cd frontend && npm run build

migrate:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml exec -T api python -m alembic -c alembic.ini upgrade head

seed:
	@echo No application seed data exists in M0.
