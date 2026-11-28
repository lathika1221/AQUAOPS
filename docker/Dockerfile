# AQUAOPS P1 application image: consumer, replay producer, migrations, dashboard.
# syntax=docker/dockerfile:1
FROM python:3.12.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONPATH=/app/src
WORKDIR /app

COPY requirements-p1.txt /app/
# Optional extra CA certificate (for build hosts behind a TLS-intercepting proxy):
#   docker build --secret id=extra_ca,src=/path/to/ca.pem ...
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r requirements-p1.txt

RUN useradd --create-home --uid 10001 aquaops
COPY src /app/src
COPY experiments /app/experiments
COPY db /app/db
COPY models /app/models
COPY dashboard /app/dashboard
COPY reports /app/reports
COPY scripts/container_entry.sh /app/scripts/container_entry.sh
RUN chmod +x /app/scripts/container_entry.sh && mkdir -p /app/data && chown -R aquaops /app/data /app/models
USER aquaops
ENTRYPOINT ["/app/scripts/container_entry.sh"]
CMD ["consumer"]
