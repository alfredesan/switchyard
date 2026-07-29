"""
hello_switchyard.py

Purpose: prove the plumbing works, nothing more. Two tasks:
  1. say_hello         - trivial PythonOperator, proves Airflow itself runs tasks.
  2. check_switchyard_db - connects to switchyard-db and runs `SELECT 1`,
     proving Airflow can reach OUR data database (not just its own metadata
     database) over the Docker network.

If this DAG goes green, Phase 0's infrastructure claim is verified: Airflow
is running, our Postgres is running, and they can talk to each other.
"""

from datetime import datetime

from airflow import DAG
from airflow.operators.python import PythonOperator


def say_hello():
    print("Hello, Switchyard. Phase 0 infrastructure is alive.")


def check_switchyard_db():
    import os
    import psycopg2

    conn = psycopg2.connect(
        host=os.environ["SWITCHYARD_DB_HOST"],
        port=os.environ.get("SWITCHYARD_DB_PORT", "5432"),
        dbname=os.environ["SWITCHYARD_DB_NAME"],
        user=os.environ["SWITCHYARD_DB_USER"],
        password=os.environ["SWITCHYARD_DB_PASSWORD"],
    )
    with conn.cursor() as cur:
        cur.execute("SELECT 1;")
        result = cur.fetchone()
    conn.close()
    print(f"switchyard-db reachable, SELECT 1 returned: {result}")


with DAG(
    dag_id="hello_switchyard",
    description="Phase 0 smoke test: Airflow up, switchyard-db reachable.",
    start_date=datetime(2026, 7, 1),
    schedule=None,  # manual trigger only — this is a smoke test, not a real pipeline
    catchup=False,
    tags=["phase-0", "smoke-test"],
) as dag:

    hello_task = PythonOperator(
        task_id="say_hello",
        python_callable=say_hello,
    )

    db_check_task = PythonOperator(
        task_id="check_switchyard_db",
        python_callable=check_switchyard_db,
    )

    hello_task >> db_check_task
