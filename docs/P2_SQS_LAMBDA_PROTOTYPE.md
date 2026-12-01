# AQUAOPS P2: SQS and Lambda prototype

**Status: local implementation and Moto tests only. No AWS resource has been created or deployed.**

This prototype adds a separate queue-based ingestion path without changing the existing Kinesis P2 implementation.

## Scope

`Amazon SQS Standard Queue -> AWS Lambda -> DynamoDB`

- The SQS event source invokes the Lambda handler with a batch of message records.
- The handler validates each body against the existing `aquaops.telemetry` v1 contract.
- Valid events are written to a single DynamoDB table.
- A DynamoDB transaction writes the immutable event record and advances the facility's latest-state item together.
- Deterministic `event_id` values make replayed deliveries idempotent.
- An older event is retained in event history but cannot overwrite a newer latest-state item.
- Validation failures and transient storage errors are returned through Lambda's `batchItemFailures` response. The deployed event source mapping must enable `ReportBatchItemFailures`; the SQS redrive policy will then move repeatedly failing messages to a separate DLQ.

The handler does not score anomalies yet. It establishes a cloud-compatible ingestion, validation, retry and state-persistence path first. The existing P1 detector and Kinesis processor remain unchanged.

## Local validation

The tests use the repository's existing `moto_aws` fixture and synthetic telemetry fixture. They do not use AWS credentials or call AWS endpoints.

```bash
PYTHONPATH=src:. python -m pytest -q tests/p2/test_sqs_telemetry.py
```

The DynamoDB table helper uses provisioned capacity (default 2 RCU / 5 WCU), DynamoDB Standard table class, one composite primary key and no secondary indexes. The capacity values are deliberately bounded; the DynamoDB Always Free allowance is 25 provisioned RCU, 25 provisioned WCU and 25 GB storage per month, aggregated per payer account and Region. Other tables in the same account and Region also consume that allowance.

## Free Plan deployment constraints

The selected Region for this India-based AWS project is Asia Pacific (Sydney), `ap-southeast-2`. The deployment must remain in that Region and must not enable multi-Region features.

The new AWS Free Plan supports Amazon SQS, AWS Lambda, Amazon DynamoDB, AWS Identity and Access Management, and Amazon CloudWatch. The applicable published Always Free allowances include:

- SQS: 1 million requests per month.
- Lambda: 1 million requests and 400,000 GB-seconds per month.
- DynamoDB Standard: 25 GB storage, 25 provisioned RCU and 25 provisioned WCU per month.

These are account-level monthly allowances, not per-project guarantees. SQS send, receive and delete actions count as requests. Usage above an allowance or features outside the supported Free Plan scope must not be enabled for this project.

## Deployment is a separate approval gate

Before any AWS resource is created, a later change must add and test:

- A standard SQS source queue and a separate DLQ with a bounded redrive policy.
- A Lambda function with a short timeout, 128 MB memory, reserved concurrency of 1 and the `ReportBatchItemFailures` response type on its event source mapping.
- One DynamoDB Standard table using provisioned capacity, no GSI, no PITR, no on-demand backups and no autoscaling.
- Least-privilege IAM permissions limited to the source/DLQ queues and the single table.
- A resource inventory and explicit teardown procedure.

No Terraform apply, AWS CLI resource command, credential setup, ECR push, paid service, Paid Plan upgrade or Advanced Features activation is part of this prototype.
