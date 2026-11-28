# AQUAOPS convenience targets. P0 commands are unchanged (python experiments/run_p0.py ...).
SHELL := /bin/bash
export PYTHONPATH := src
ENV := set -a; [ -f .env ] && . ./.env; set +a;

.PHONY: install data models demo demo-fast down test test-integration equivalence evaluate failure-injection benchmark screenshots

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
