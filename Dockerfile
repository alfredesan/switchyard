FROM apache/airflow:3.3.0-python3.12

ARG AIRFLOW_VERSION=3.3.0
ARG PYTHON_MAJOR_MINOR=3.12
ARG CONSTRAINTS_URL=https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_MAJOR_MINOR}.txt

# The constraints file below is for Python 3.12; stop the build if the base image differs.
RUN python -c "import sys; v = '%d.%d' % sys.version_info[:2]; assert v == '${PYTHON_MAJOR_MINOR}', 'base image has Python ' + v"

COPY requirements.txt /tmp/requirements.txt

# dbt-core pins pathspec<1.1 while the Airflow 3.3.0 constraints pin pathspec==1.1.1,
# so dbt lives in its own venv at /opt/dbt-venv and everything else uses the constraints.
RUN grep -v '^dbt-' /tmp/requirements.txt > /tmp/requirements-airflow.txt \
 && grep '^dbt-' /tmp/requirements.txt > /tmp/requirements-dbt.txt \
 && pip install --no-cache-dir \
      "apache-airflow==${AIRFLOW_VERSION}" \
      -r /tmp/requirements-airflow.txt \
      --constraint "${CONSTRAINTS_URL}"

USER root
RUN python -m venv /opt/dbt-venv \
 && chown -R airflow:0 /opt/dbt-venv \
 && ln -s /opt/dbt-venv/bin/dbt /usr/local/bin/dbt
USER airflow

RUN /opt/dbt-venv/bin/pip install --no-cache-dir -r /tmp/requirements-dbt.txt \
 && dbt --version
