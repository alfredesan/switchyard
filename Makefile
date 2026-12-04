.PHONY: up down migrate test lint psql ingest gate rebuild-silver issues triage trial review review-app bi-password dbt-build dbt-freshness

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

ingest:
	docker compose exec airflow-scheduler python -m switchyard.ingest

gate:
	docker compose exec airflow-scheduler python -m switchyard.gate

rebuild-silver:
	docker compose exec airflow-scheduler python -m switchyard.gate --rebuild

issues:
	docker compose exec airflow-scheduler python -m switchyard.issues

triage:
	docker compose exec airflow-scheduler python -m switchyard.triage $(ARGS)

trial:
	docker compose exec airflow-scheduler python -m switchyard.trial $(ARGS)

review:
	docker compose exec -e USER=$(USER) airflow-scheduler python -m switchyard.review $(ARGS)

review-app:
	docker compose up -d --build review-app

bi-password:
	@pw="$$(grep -m1 '^SWITCHYARD_BI_PASSWORD=' .env | cut -d= -f2-)"; \
	test -n "$$pw" || { echo "SWITCHYARD_BI_PASSWORD is empty in .env"; exit 1; }; \
	printf '%s\n' '\getenv bi_pass SWITCHYARD_BI_PASSWORD' "ALTER ROLE switchyard_bi WITH PASSWORD :'bi_pass';" \
	| SWITCHYARD_BI_PASSWORD="$$pw" docker compose exec -T -e SWITCHYARD_BI_PASSWORD switchyard-db \
	  sh -c 'psql -v ON_ERROR_STOP=1 -q -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'
	@echo "switchyard_bi password set"

dbt-build:
	docker compose exec airflow-scheduler dbt build --project-dir /opt/airflow/dbt --profiles-dir /opt/airflow/dbt

dbt-freshness:
	docker compose exec airflow-scheduler dbt source freshness --project-dir /opt/airflow/dbt --profiles-dir /opt/airflow/dbt
