.PHONY: up down test lint migrate seed

up:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml up --build

down:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml down

test:
	python -m pytest -c backend/pyproject.toml backend/tests -q
	cd frontend && npm test -- --run

lint:
	python -m ruff check --config backend/pyproject.toml backend/app backend/tests backend/alembic
	cd frontend && npm run build

migrate:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml exec -T api python -m alembic -c alembic.ini upgrade head

seed:
	docker compose --env-file infra/.env.example -f infra/docker-compose.yml run --rm -e SEED_OWNER_EMAIL -e SEED_OWNER_PASSWORD -e SEED_ADMIN_EMAIL -e SEED_ADMIN_PASSWORD -e SEED_RECEPTIONIST_EMAIL -e SEED_RECEPTIONIST_PASSWORD api python -m app.seed
