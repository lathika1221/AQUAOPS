# syntax=docker/dockerfile:1
# Custom EMR Serverless application image (Spark 3.5, EMR 7.5) with Python 3.12 and the
# pinned P0/P1 scientific stack, so the backfill job runs the same detector code and the
# same numerics as the streaming path. Push to ECR and set image_uri on the EMR module.
# NOT BUILT in P2: public.ecr.aws image layers are blocked from the development sandbox.
FROM public.ecr.aws/emr-serverless/spark/emr-7.5.0:latest

USER root
RUN dnf install -y gcc make tar gzip openssl-devel bzip2-devel libffi-devel zlib-devel xz-devel sqlite-devel \
 && curl -fsSL https://www.python.org/ftp/python/3.12.12/Python-3.12.12.tgz | tar xz -C /tmp \
 && cd /tmp/Python-3.12.12 && ./configure --enable-optimizations --prefix=/usr/local >/dev/null \
 && make -j"$(nproc)" altinstall >/dev/null && cd / && rm -rf /tmp/Python-3.12.12 \
 && dnf remove -y gcc make && dnf clean all
COPY requirements-emr.txt /tmp/
RUN /usr/local/bin/python3.12 -m pip install --no-cache-dir -r /tmp/requirements-emr.txt
COPY models/ /home/hadoop/aquaops/models/
COPY experiments/p0.yaml /home/hadoop/aquaops/experiments/p0.yaml
COPY reports/detector_thresholds.csv /home/hadoop/aquaops/reports/detector_thresholds.csv
ENV AQUAOPS_MODELS_DIR=/home/hadoop/aquaops/models PYSPARK_PYTHON=/usr/local/bin/python3.12
# EMR Serverless requires the image to run as the hadoop user
USER hadoop:hadoop
