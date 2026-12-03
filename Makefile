.PHONY: up down migrate test lint psql rebuild-silver

up:
	docker compose up -d --build

down:
	docker compose down

migrate:
	docker compose exec airflow-scheduler python /opt/airflow/scripts/migrate.py

test:
	.venv/bin/pytest

lint:
	.venv/bin/ruff check .

psql:
	docker compose exec switchyard-db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

rebuild-silver:
	@echo "not built yet, SY-10"
