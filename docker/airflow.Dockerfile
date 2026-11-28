# syntax=docker/dockerfile:1
# Local Airflow for the P2 DAG (MWAA is a future option and is not provisioned).
# Airflow 3.1 + Amazon provider, Java 17 for PySpark, the P2 Python stack, and dbt in its
# own virtualenv (its pins conflict with Airflow's).
FROM eclipse-temurin:17.0.17_10-jre-jammy AS jre

FROM apache/airflow:3.1.8-python3.12

USER root
# Java 17 for PySpark, copied from the Temurin image (no apt repositories needed)
COPY --from=jre /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:$PATH

COPY requirements-p1.txt requirements-p2.txt requirements-p2-dbt.txt /tmp/req/
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    PYTHONDONTWRITEBYTECODE=1 python -s -m venv /opt/dbt && /opt/dbt/bin/pip install --no-cache-dir -r /tmp/req/requirements-p2-dbt.txt \
 && chown -R airflow: /opt/dbt
USER airflow
RUN --mount=type=secret,id=extra_ca,required=false,uid=50000 \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    cd /tmp/req && pip install --no-cache-dir -r requirements-p2.txt "protobuf<7" "cryptography<49"   # keep the bundled cloud providers importable
ENV AQUAOPS_DBT_BIN=/opt/dbt/bin/dbt PYTHONPATH=/opt/aquaops/src:/opt/aquaops \
    AIRFLOW__CORE__DAGS_FOLDER=/opt/aquaops/airflow/dags AIRFLOW__CORE__LOAD_EXAMPLES=False
