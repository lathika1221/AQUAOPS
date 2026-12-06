# syntax=docker/dockerfile:1
# AQUAOPS P2 Lambda image (raw archiver, Kinesis stream processor and SQS stream processor
# share it; Terraform picks the handler with image_config.command). Contains the P0/P1
# detector code and committed models.
# Built on the Python image with the AWS Lambda Runtime Interface Client, which is a
# supported way to build Lambda container images (the AWS base image works the same way).
FROM python:3.12.12-slim-bookworm

ENV LAMBDA_TASK_ROOT=/var/task PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /var/task

COPY requirements-lambda.txt /var/task/
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r requirements-lambda.txt -t /var/task

# Repository layout is kept (/var/task/src, /var/task/models, ...) because settings.ROOT
# resolves relative to src/. src/ holds both the P0 packages (detection, physics, ...) and aquaops_stream / aquaops_aws
COPY src/ /var/task/src/
COPY experiments/p0.yaml /var/task/experiments/p0.yaml
COPY models/ /var/task/models/
COPY reports/detector_thresholds.csv /var/task/reports/detector_thresholds.csv
# MPLCONFIGDIR: the P0 evaluation code imports matplotlib, which wants a writable config/cache
# directory. The image user has no home directory and Lambda only allows writes under /tmp.
ENV AQUAOPS_MODELS_DIR=/var/task/models PYTHONPATH=/var/task/src:/var/task MPLCONFIGDIR=/tmp

# Build-time import check of every handler Terraform can select (Kinesis and SQS paths).
RUN useradd --uid 10001 --no-create-home lambda && python -c "import aquaops_aws.lambdas.stream_processor, aquaops_aws.lambdas.raw_archiver, aquaops_aws.lambdas.sqs_processor, aquaops_aws.lambdas.sqs_event"
USER lambda
ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["aquaops_aws.lambdas.stream_processor.handler"]
