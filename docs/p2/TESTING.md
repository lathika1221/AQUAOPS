# P2 testing

Everything below runs without an AWS account. Emulators are used only for APIs they
implement (Moto: S3, Kinesis, DynamoDB, Glue Data Catalog), and passing against them is
not evidence about AWS behaviour (limits, latency, IAM, billing).

| Suite | Command | What it covers | Result on 2026-11-28 |
|---|---|---|---|
| P2 unit/integration | `PYTHONPATH=src:. python -m pytest -q tests/p2` (Java 17, `requirements-p2.txt`, PostgreSQL 16 with `wal_level=logical` on :55433, terraform on PATH) | producer ordering and retries, Lambda handlers and DynamoDB state (Moto), Glue ETL and quarantine, EMR backfill and reconciliation with an injected failure, Aurora schema and CDC apply/reconcile, catalog schema control (Moto Glue), infra consistency, terraform validate | 29 passed, 5 skipped (Airflow and 4 opt-in cloud tests) |
| Airflow | `AIRFLOW_HOME=/tmp/afhome python -m pytest -q tests/p2/airflow` (Airflow 3.1.8) | DagBag import, same graph for both targets, dependencies and trigger rules, branch, real `airflow dags test` loop in dry-run | 5 passed |
| P0 + P1 (unchanged) | `python -m pytest -q` with `requirements-dev.txt` | P2 tests skip cleanly when their dependencies are absent | 126 passed, 13 skipped |
| Local end to end | `python -m aquaops_aws.orchestration.pipeline` or the Airflow DAG | 11 steps on 8,928 synthetic events | passed (`reports/p2/local_run/`) |
| Docker Compose | `make p2-compose-test` | the DAG inside the Airflow image with PostgreSQL and Moto containers | passed in 149 s (`reports/p2/airflow_compose/`) |
| Lambda image | `scripts/p2_build_lambda_image.sh` then the smoke test in `scripts/p2_lambda_image_smoke.py` | the image imports, finds the models, both handlers write S3/DynamoDB (Moto), a redelivered batch is skipped | passed (`reports/p2/lambda_image/`) |
| Lambda image, SQS path | `moto_server -H 127.0.0.1 -p 5055`, then `docker run --rm --network host -e AWS_ENDPOINT_URL=http://127.0.0.1:5055 -e AWS_ACCESS_KEY_ID=testing -e AWS_SECRET_ACCESS_KEY=testing -e AWS_DEFAULT_REGION=ap-southeast-2 -v $PWD/scripts:/smoke:ro -v $PWD/tests/p2/fixtures:/fixtures:ro --entrypoint python aquaops-lambda:<tag> /smoke/p2_sqs_lambda_image_smoke.py` | 96 fixture events through `SQSFifoProducer` into a Moto FIFO queue, then `sqs_processor.handler` inside the image: FIFO grouping and per-group order, no batch item failures, one raw and one scores object per message, one ledger item per event, and a replayed batch counted as duplicates with nothing processed twice. Moto assigns random SequenceNumbers and interleaves groups on receive, so order is checked by event id and every handler run holds one message. The script refuses to run unless the endpoint is a loopback Moto server with the `testing` placeholder credentials (`tests/p2/test_p2_sqs_image_smoke_guard.py`). Not a Lambda runtime test: the event is built by the script and the Runtime Interface Emulator is not used | passed (2026-12-06) |
| Terraform | `terraform fmt -check`, `validate` (`envs/dev`, `account`), `scripts/p2_tf_plan_offline.sh` (`P2_TF_STACK=account` for the account stack; Moto started with `MOTO_IAM_LOAD_MANAGED_POLICIES=true`) | syntax, provider schema (aws 6.74.0), wiring; plan against Moto; dev plan with DMS on fails when the account-level DMS roles are missing (`DMS_ACCOUNT_ROLES=absent`) or their trust policy lacks `aws:SourceAccount` (`DMS_ACCOUNT_ROLES=unrestricted-trust`); `terraform test` in `modules/iam_trust_check` (18 cases: correct policy, wrong account, missing SourceAccount, wrong principal, missing AssumeRole, malformed JSON, extra unrestricted Allow, and more) | dev 81 / 104 resources; account 4 creates, or 4 imports when adopting (`reports/p2/terraform/`) |
| Cloud (opt-in) | `AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> python -m pytest tests/p2/cloud` | Kinesis → Lambda → S3/DynamoDB on AWS, a Glue job run, DMS task health | **not run** (no account) |
| Teardown safety | `python -m pytest -q tests/p2/test_p2_teardown_safety.py` | destroy-plan checker (non-delete actions, shared DMS roles, account stack, foreign tags, wrong account/region), the review/apply script with stubbed `aws`/`terraform`, no workflow can apply, destroy, import or push | 27 passed (2026-11-30) |
| Deployment stages | `python -m pytest -q tests/p2/test_p2_deployment_stages.py` | stage tfvars hold only flags (no account, email or image URI), stages 1–3 keep Aurora/DMS/Redshift off, committed stage plans 81/87/87/104, per-stage cost lines follow the plans | 12 passed (2026-11-30) |
| Cloud stages (opt-in) | `AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> AQUAOPS_CLOUD_STAGE=<1..4> python -m pytest tests/p2/cloud/test_cloud_stages.py` | per-stage read-only checks on AWS: tags and region, ECR immutability, S3 public-access block, budget, Lambda image and failure handling, empty on-failure queue, Glue DQ ruleset, EMR application, Aurora/DMS/Redshift availability, CDC latency | **not run** (no account) |

CI: `.github/workflows/p2-ci.yml` runs the P2 suite, the Airflow tests, Terraform
fmt/validate/offline plan and the local end-to-end pipeline on every pull request and every
push to `main`. Feature-branch pushes are not run again on push while a PR runs the same
jobs; a branch without a PR can be checked with "Run workflow" (`workflow_dispatch`).
`tests.yml` and `p1-ci.yml` use the same triggers. A newer push to a PR cancels its
superseded run.

## Known gaps

* The Iceberg write path, Glue Data Quality evaluation, DMS itself, Redshift Spectrum and
  every IAM policy are untested: they need AWS.
* The EMR Serverless image was not built (its base image registry is blocked from the
  build host); the Lambda image was built from the Docker Hub Python image instead of the
  AWS Lambda base image for the same reason.
* Throughput and latency figures are from a 4-vCPU sandbox against emulators and do not
  describe AWS capacity.
