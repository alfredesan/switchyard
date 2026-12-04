from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

DBT = "dbt build --project-dir /opt/airflow/dbt --profiles-dir /opt/airflow/dbt"

with DAG(
    dag_id="switchyard_data",
    schedule="*/4 * * * *",
    start_date=pendulum.datetime(2026, 12, 4, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(minutes=10),
    tags=["switchyard", "data"],
    doc_md="""
The data path (D8, D60): pull and ingest, gate, dbt build, every 4 minutes.
The gate replays first when the rules version changed (D51) and marks deployed proposals (D58).
A failed pull is logged in `ops.ingest_runs` and fails the run, so the gate and dbt skip it.
No retries: the next run 4 minutes later is the retry.
""",
) as dag:
    pull_and_ingest = BashOperator(
        task_id="pull_and_ingest",
        bash_command="python -m switchyard.ingest",
        retries=0,
        execution_timeout=timedelta(minutes=3),
    )
    gate = BashOperator(
        task_id="gate",
        bash_command="python -m switchyard.gate",
        retries=0,
        execution_timeout=timedelta(minutes=5),
    )
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=DBT,
        retries=0,
        execution_timeout=timedelta(minutes=5),
    )

    pull_and_ingest >> gate >> dbt_build
