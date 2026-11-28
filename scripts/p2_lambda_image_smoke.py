"""Smoke test of the built Lambda image: run both handlers from inside the container.

    docker run --rm --network host -e AWS_ENDPOINT_URL=http://127.0.0.1:5055 \
      -e AWS_ACCESS_KEY_ID=testing -e AWS_SECRET_ACCESS_KEY=testing -e AWS_DEFAULT_REGION=us-east-1 \
      -v $PWD/scripts:/smoke:ro -v $PWD/tests/p2/fixtures:/fixtures:ro \
      --entrypoint python aquaops-lambda:local /smoke/p2_lambda_image_smoke.py

It checks that the image imports, finds the committed models and writes S3 and DynamoDB
through boto3 (against a Moto server, AWS_ENDPOINT_URL). This is NOT a Lambda service test:
the Kinesis event is synthetic and the Lambda runtime API is not involved.
"""
from __future__ import annotations

import json
import os
import sys
import uuid

import boto3

from aquaops_aws.ingest.kinesis_producer import encode_for_kinesis
from aquaops_aws.lambdas.local_driver import synthetic_event
from aquaops_aws.objectstore import read_jsonl_gz
from aquaops_aws.state.dynamo import table_definitions

run = uuid.uuid4().hex[:8]
bucket, state, ledger = f"smoke-lake-{run}", f"smoke-state-{run}", f"smoke-ledger-{run}"
os.environ.update(AQUAOPS_LAKE_ROOT=f"s3://{bucket}", AQUAOPS_STATE_TABLE=state, AQUAOPS_LEDGER_TABLE=ledger,
                  AQUAOPS_KINESIS_STREAM="smoke")
s3, ddb = boto3.client("s3"), boto3.client("dynamodb")
s3.create_bucket(Bucket=bucket)
for t in table_definitions(state, ledger):
    ddb.create_table(**t)

from aquaops_aws.lambdas import raw_archiver, stream_processor  # noqa: E402  (env must be set first)

events = list(read_jsonl_gz(open("/fixtures/telemetry_events_v1.jsonl.gz", "rb").read()))[:96]
event = synthetic_event(list(encode_for_kinesis(events)))
out = {"records": len(event["Records"])}
for attempt in (1, 2):                                   # second delivery = Lambda retry of the same batch
    out[f"archiver_{attempt}"] = raw_archiver.handler(event)
    r = stream_processor.handler(event)
    out[f"processor_{attempt}"] = {"records": r["records"], "shards": r["shards"]}
keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
items = ddb.scan(TableName=state, Select="COUNT")["Count"]
out.update(objects=len(keys), object_keys=keys, state_items=items, ledger_items=ddb.scan(TableName=ledger, Select="COUNT")["Count"])
print(json.dumps(out, indent=1, default=str))
ok = out["objects"] == len(set(keys)) and out["ledger_items"] == len(events) and items > 0
sys.exit(0 if ok else 1)
