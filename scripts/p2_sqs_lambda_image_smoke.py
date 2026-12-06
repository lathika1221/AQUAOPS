"""Smoke test of the built Lambda image on the SQS path, against a local Moto server only.

    moto_server -H 127.0.0.1 -p 5055 &          # from requirements-p2.txt
    docker run --rm --network host -e AWS_ENDPOINT_URL=http://127.0.0.1:5055 \
      -e AWS_ACCESS_KEY_ID=testing -e AWS_SECRET_ACCESS_KEY=testing -e AWS_DEFAULT_REGION=ap-southeast-2 \
      -v $PWD/scripts:/smoke:ro -v $PWD/tests/p2/fixtures:/fixtures:ro \
      --entrypoint python aquaops-lambda:<tag> /smoke/p2_sqs_lambda_image_smoke.py

Steps: publish the first 96 fixture events with SQSFifoProducer to a new FIFO queue on Moto,
receive and delete them (as a successful batch would), build the Lambda SQS event from the
received messages, call aquaops_aws.lambdas.sqs_processor.handler, then deliver the same
batch again. Checks FIFO grouping and order, no batchItemFailures, one raw and one scores
object per message in S3, one processed-event ledger item per event, and that the replayed
batch is recognised as duplicates with nothing processed twice. FIFO order is checked by
event id per group, because Moto assigns random (not increasing) SequenceNumbers.

Safety: the script refuses to start unless AWS_ENDPOINT_URL points to a loopback address,
the credentials are the Moto placeholders ("testing"), no profile or session token is set,
and the endpoint answers Moto's /moto-api/ page. Every client is built with that endpoint.
This is NOT a Lambda service or runtime test: the event is assembled here and the Lambda
runtime API is not involved. Passing it is not evidence about AWS behaviour.
"""
from __future__ import annotations

import collections
import ipaddress
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from urllib.parse import urlparse

N_EVENTS = 96
PLACEHOLDER_KEYS = {"testing"}
LOOPBACK_NAMES = {"localhost"}


class NotLocalMoto(RuntimeError):
    """Raised when the environment could reach real AWS."""


def check_local_moto_env(env: Mapping[str, str]) -> str:
    """Return the Moto endpoint URL, or raise NotLocalMoto. Pure: reads only `env`."""
    endpoint = env.get("AWS_ENDPOINT_URL", "")
    if not endpoint:
        raise NotLocalMoto("AWS_ENDPOINT_URL is not set: refusing to run against default (real) AWS endpoints")
    url = urlparse(endpoint)
    host = url.hostname or ""
    if url.scheme != "http" or not host:
        raise NotLocalMoto(f"AWS_ENDPOINT_URL must be http://<loopback>:<port>, got {endpoint!r}")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host in LOOPBACK_NAMES
    if not loopback:
        raise NotLocalMoto(f"AWS_ENDPOINT_URL host {host!r} is not a loopback address")
    for name in [k for k in env if k.startswith("AWS_ENDPOINT_URL_")]:
        raise NotLocalMoto(f"{name} is set: service-specific endpoints could bypass the local endpoint")
    if env.get("AWS_ACCESS_KEY_ID") not in PLACEHOLDER_KEYS or env.get("AWS_SECRET_ACCESS_KEY") not in PLACEHOLDER_KEYS:
        raise NotLocalMoto("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY must be the Moto placeholder 'testing'")
    for name in ("AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN", "AWS_PROFILE", "AWS_DEFAULT_PROFILE",
                 "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_CONTAINER_CREDENTIALS_FULL_URI",
                 "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        if env.get(name):
            raise NotLocalMoto(f"{name} is set: only static Moto placeholder credentials are allowed")
    if not env.get("AWS_DEFAULT_REGION"):
        raise NotLocalMoto("AWS_DEFAULT_REGION is not set")
    return endpoint.rstrip("/")


def check_moto_answers(endpoint: str, timeout_s: float = 5.0) -> None:
    try:
        with urllib.request.urlopen(f"{endpoint}/moto-api/", timeout=timeout_s) as r:
            ok = r.status == 200
    except (urllib.error.URLError, OSError) as exc:
        raise NotLocalMoto(f"no Moto server answers at {endpoint}: {exc}") from exc
    if not ok:
        raise NotLocalMoto(f"{endpoint}/moto-api/ did not answer 200")


def lambda_sqs_event(messages: list[dict], queue_arn: str, region: str) -> dict:
    """The shape Lambda's SQS event source mapping delivers, built from ReceiveMessage output."""
    keep = ("ApproximateReceiveCount", "SentTimestamp", "SequenceNumber", "MessageGroupId", "SenderId",
            "MessageDeduplicationId", "ApproximateFirstReceiveTimestamp")
    return {"Records": [{
        "messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"],
        "attributes": {k: m["Attributes"][k] for k in keep if k in m["Attributes"]},
        "messageAttributes": {}, "md5OfBody": m["MD5OfBody"], "eventSource": "aws:sqs",
        "eventSourceARN": queue_arn, "awsRegion": region} for m in messages]}


def main() -> int:
    endpoint = check_local_moto_env(os.environ)
    check_moto_answers(endpoint)
    fixture = os.environ.get("AQUAOPS_SMOKE_FIXTURE", "/fixtures/telemetry_events_v1.jsonl.gz")

    import boto3

    from aquaops_aws.ingest.sqs_producer import SQSFifoProducer, encode_for_sqs
    from aquaops_aws.objectstore import read_jsonl_gz
    from aquaops_aws.state.dynamo import table_definitions

    region = os.environ["AWS_DEFAULT_REGION"]
    run = uuid.uuid4().hex[:8]
    bucket, state, ledger, qname = f"smoke-lake-{run}", f"smoke-state-{run}", f"smoke-ledger-{run}", f"smoke-{run}.fifo"
    os.environ.update(AQUAOPS_LAKE_ROOT=f"s3://{bucket}", AQUAOPS_STATE_TABLE=state, AQUAOPS_LEDGER_TABLE=ledger,
                      AQUAOPS_SQS_QUEUE_NAME=qname, AQUAOPS_PIPELINE="aws-sqs-stream-processor-v1")
    os.environ.pop("AQUAOPS_AURORA_CLUSTER_ARN", None)      # incidents go to the null sink
    s3, ddb, sqs = (boto3.client(s, endpoint_url=endpoint) for s in ("s3", "dynamodb", "sqs"))
    for c in (s3, ddb, sqs):
        if c.meta.endpoint_url.rstrip("/") != endpoint:
            raise NotLocalMoto(f"{c.meta.service_model.service_name} client resolved {c.meta.endpoint_url}")

    if region == "us-east-1":
        s3.create_bucket(Bucket=bucket)
    else:
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": region})
    for t in table_definitions(state, ledger):
        ddb.create_table(**t)
    url = sqs.create_queue(QueueName=qname, Attributes={"FifoQueue": "true"})["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]

    with open(fixture, "rb") as fh:
        events = list(read_jsonl_gz(fh.read()))[:N_EVENTS]
    sent = list(encode_for_sqs(events))
    out: dict = {"events": len(events), "producer": SQSFifoProducer(sqs, url).publish(sent).summary()}

    received: list[dict] = []
    while True:
        r = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, AttributeNames=["All"], VisibilityTimeout=300)
        if not r.get("Messages"):
            break
        received += r["Messages"]
        # delete like a successful batch: an undeleted FIFO group stays locked until visibility expires
        sqs.delete_message_batch(QueueUrl=url, Entries=[{"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]}
                                                         for i, m in enumerate(r["Messages"])])
    sent_order: dict[str, list[str]] = collections.defaultdict(list)
    for m in sent:
        sent_order[m.group_id].append(m.dedup_id)
    got_order: dict[str, list[str]] = collections.defaultdict(list)
    got_seq: dict[str, list[int]] = collections.defaultdict(list)
    for m in received:
        got_order[m["Attributes"]["MessageGroupId"]].append(json.loads(m["Body"])["event_id"])
        got_seq[m["Attributes"]["MessageGroupId"]].append(int(m["Attributes"]["SequenceNumber"]))
    out["fifo"] = {
        "received": len(received),
        "groups": len(got_order),
        # per group, the event ids arrive in exactly the order they were sent
        "per_group_order_matches_sent": dict(got_order) == dict(sent_order),
        "queue_empty": not sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages"),
        # informational: real SQS FIFO sequence numbers increase within a group; Moto 5.2.6 assigns
        # random ones, so this is expected to be false on Moto and is not a pass/fail check
        "moto_sequence_numbers_increasing": all(v == sorted(v) for v in got_seq.values()),
    }
    event = lambda_sqs_event(received, arn, region)

    from aquaops_aws.lambdas import sqs_processor
    from aquaops_aws.lambdas.sqs_event import parse_event

    runs = sqs_processor.ordered_group_runs(parse_event(event), qname)
    out["fifo"]["handler_runs"] = len(runs)
    out["fifo"]["longest_run"] = max(len(msgs) for _, msgs in runs)

    first = sqs_processor.handler(event)                     # the entry point Terraform configures
    after_first = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, MaxKeys=1000).get("Contents", [])]
    replay = sqs_processor._SQS_APP.handle(parse_event(event))   # same batch delivered again, with stats
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, MaxKeys=1000).get("Contents", [])]
    replay_dq = collections.Counter()
    for k in sorted(set(keys) - set(after_first)):
        if "/dq/" in k:
            for row in read_jsonl_gz(s3.get_object(Bucket=bucket, Key=k)["Body"].read()):
                replay_dq[row.get("reason")] += 1

    out["first_delivery"] = {
        "batch_item_failures": len(first["batchItemFailures"]),
        "raw_objects": sum(k.startswith("raw/") for k in after_first),
        "scores_objects": sum("/scores/" in k for k in after_first),
        "dq_objects": sum("/dq/" in k for k in after_first),
    }
    out["replay"] = {
        "batch_item_failures": len(replay["batchItemFailures"]),
        "processed": sum(r["processed"] for r in replay["runs"]),
        "duplicates": sum(r["duplicates"] for r in replay["runs"]),
        "new_dq_reasons": dict(replay_dq),
        "raw_objects_after": sum(k.startswith("raw/") for k in keys),
        "scores_objects_after": sum("/scores/" in k for k in keys),
    }
    out["ledger_items"] = ddb.scan(TableName=ledger, Select="COUNT")["Count"]
    out["state_items"] = ddb.scan(TableName=state, Select="COUNT")["Count"]

    n = len(events)
    checks = {
        "producer_delivered_all": out["producer"]["records_delivered"] == n
                                  and out["producer"]["records_failed_permanently"] == 0,
        "fifo_received_all": out["fifo"]["received"] == n and out["fifo"]["queue_empty"],
        "fifo_grouping_and_order": out["fifo"]["per_group_order_matches_sent"],
        "no_batch_failures": out["first_delivery"]["batch_item_failures"] == 0
                             and out["replay"]["batch_item_failures"] == 0,
        "raw_object_per_message": out["first_delivery"]["raw_objects"] == n,
        "scores_object_per_message": out["first_delivery"]["scores_objects"] == n,
        "ledger_item_per_event": out["ledger_items"] == n,
        "state_written": out["state_items"] > 0,
        "replay_is_duplicate": out["replay"]["processed"] == 0 and out["replay"]["duplicates"] == n,
        "replay_no_new_scores": out["replay"]["scores_objects_after"] == n
                                and out["replay"]["raw_objects_after"] == n,
    }
    out["checks"] = checks
    out["passed"] = all(checks.values())
    print(json.dumps(out, indent=1, default=str))
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except NotLocalMoto as exc:
        print(f"refusing to run: {exc}", file=sys.stderr)
        sys.exit(2)
