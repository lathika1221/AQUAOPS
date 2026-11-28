# AQUAOPS convenience targets. P0 commands are unchanged (python experiments/run_p0.py ...).
SHELL := /bin/bash
export PYTHONPATH := src
ENV := set -a; [ -f .env ] && . ./.env; set +a;

.PHONY: install data models demo demo-fast down test test-integration equivalence evaluate failure-injection benchmark screenshots \
        p2-test p2-pipeline p2-compose-test p2-tf-validate p2-tf-plan-offline p2-cost

install:            ## pinned dependencies (P0 + P1 + pytest)
	pip install -r requirements-dev.txt
data:               ## regenerate P0 processed datasets from the committed ERA5 cache (~30 s)
	python -m aquaops_stream.replay.datasets prepare
models:             ## fit (2022) and calibrate (2023) the P0 physics detector for every site and mode
	python -m aquaops_stream.detection.model prepare
demo:               ## one command: full local stack + paced replay + dashboard on http://localhost:8501
	scripts/demo.sh
demo-fast:
	scripts/demo.sh --fast
down:
	docker compose down
test:               ## P0 tests + P1 unit tests (+ real-data equivalence when datasets exist)
	python -m pytest -q
test-integration:   ## needs the stack: docker compose up -d --wait redpanda timescaledb
	$(ENV) AQUAOPS_INTEGRATION=1 python -m pytest -q tests/integration
equivalence:
	python -m aquaops_stream.detection.equivalence --restart-every 1000
evaluate:           ## after a full replay of both datasets
	$(ENV) python -m aquaops_stream.evaluation.fault_replay
failure-injection:  ## destructive: resets the compose volumes
	$(ENV) python scripts/failure_injection.py
benchmark:          ## destructive: resets the compose volumes
	$(ENV) python benchmarks/run_benchmark.py
screenshots:        ## needs the stack with data and Node Playwright
	node scripts/screenshots.js docs/p1/screenshots

# ---- P2: AWS data platform, local stand-ins only (no AWS account or credentials used) ----
p2-test:            ## P2 tests (Java 17, requirements-p2.txt, PostgreSQL wal_level=logical on :55433)
	PYTHONPATH=src:. python -m pytest -q tests/p2
p2-pipeline:        ## all 11 pipeline steps locally (needs Moto server on :5055 and PostgreSQL on :55433)
	PYTHONPATH=src:. python -m aquaops_aws.orchestration.pipeline
p2-compose-test:    ## the Airflow DAG inside Docker Compose (Airflow + PostgreSQL + Moto), exits with its status
	mkdir -p .p2/compose && chmod 777 .p2/compose
	docker compose -f compose.p2.yaml up -d postgres moto
	docker compose -f compose.p2.yaml --profile test run --rm airflow-test; rc=$$?; docker compose -f compose.p2.yaml down -v; exit $$rc
p2-tf-validate:
	terraform fmt -check -recursive infra/terraform
	terraform -chdir=infra/terraform/envs/dev init -backend=false -input=false >/dev/null
	terraform -chdir=infra/terraform/envs/dev validate
p2-tf-plan-offline: ## plan against a Moto server (wiring only; nothing is applied)
	scripts/p2_tf_plan_offline.sh
p2-cost:            ## refresh the price snapshot and the cost estimate
	python scripts/p2_cost_estimate.py --refresh
