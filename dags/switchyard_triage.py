from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="switchyard_triage",
    schedule="*/15 * * * *",
    start_date=pendulum.datetime(2026, 12, 4, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(minutes=20),
    tags=["switchyard", "ai"],
    doc_md="""
The AI path (D8, D60): refresh issues, triage, trial, every 15 minutes.
Separate from `switchyard_data`, so the AI can never delay or stop data (principle 9).
API errors are logged as `api_error` by triage itself and retried next run (D55).
A bug in our own code fails the task.
""",
) as dag:
    refresh_issues = BashOperator(
        task_id="refresh_issues",
        bash_command="python -m switchyard.issues",
        retries=0,
        execution_timeout=timedelta(minutes=5),
    )
    triage = BashOperator(
        task_id="triage",
        bash_command="python -m switchyard.triage",
        retries=0,
        execution_timeout=timedelta(minutes=10),
    )
    trial = BashOperator(
        task_id="trial",
        bash_command="python -m switchyard.trial",
        retries=0,
        execution_timeout=timedelta(minutes=10),
    )

    refresh_issues >> triage >> trial
