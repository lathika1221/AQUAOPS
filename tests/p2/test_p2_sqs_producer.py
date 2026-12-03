"""SQS FIFO producer and the producer -> queue -> SQS Lambda consumer path.

Moto emulates SQS (FIFO ordering, deduplication ids, redrive) and DynamoDB/S3 for the consumer.
Passing here shows the code is correct against Moto's model of those APIs, NOT that it was
exercised on AWS. Stub clients drive the failure paths Moto cannot produce on demand.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone

import pytest

from aquaops_aws.ingest.sqs_producer import (
    MAX_ENTRIES_PER_CALL,
    ProducerContractError,
    SQSFifoProducer,
    SQSMessage,
    encode_for_sqs,
    message_for_event,
)
from aquaops_stream.contracts.telemetry import make_event_id, stream_key

NOW = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
REGION = "ap-southeast-2"
QUEUE = "aquaops-dev-telemetry.fifo"
QUEUE_URL = f"https://sqs.{REGION}.amazonaws.com/123456789012/{QUEUE}"


def _events(fixture_events, n):
    return [dict(e) for e in fixture_events[:n]]


def _msgs(fixture_events, n):
    return list(encode_for_sqs(_events(fixture_events, n), clock=lambda: NOW))


# ---------- message contract ----------

def test_message_ids_follow_the_telemetry_contract(fixture_events):
    ev = fixture_events[0]
    m = message_for_event(ev)
    assert m.group_id == stream_key(ev["facility_id"], ev["cooling_mode"]) == f"{ev['facility_id']}|{ev['cooling_mode']}"
    assert m.dedup_id == ev["event_id"] == make_event_id(ev["facility_id"], ev["cooling_mode"], ev["event_time_utc"])
    assert json.loads(m.body) == ev


def test_dedup_id_is_stable_across_re_sends(fixture_events):
    first = list(encode_for_sqs(_events(fixture_events, 5), clock=lambda: NOW))
    later = list(encode_for_sqs(_events(fixture_events, 5), clock=lambda: datetime(2027, 1, 1, tzinfo=timezone.utc)))
    assert [m.dedup_id for m in first] == [m.dedup_id for m in later]
    assert [m.group_id for m in first] == [m.group_id for m in later]
    assert [m.body for m in first] != [m.body for m in later]   # only ingestion_time_utc differs


@pytest.mark.parametrize("change, match", [
    ({"event_id": "not-the-contract-id"}, "not the contract id"),
    ({"synthetic": False}, "synthetic=true"),
    ({"facility_id": ""}, "no facility_id"),
])
def test_events_that_break_the_contract_are_refused(fixture_events, change, match):
    ev = {**fixture_events[0], **change}
    with pytest.raises(ProducerContractError, match=match):
        message_for_event(ev)


def test_queue_url_must_be_fifo():
    with pytest.raises(ValueError, match="FIFO"):
        SQSFifoProducer(object(), "https://sqs.ap-southeast-2.amazonaws.com/123456789012/aquaops-dev-telemetry")


# ---------- batching and retries (stub client) ----------

class StubSQS:
    """Records every SendMessageBatch call; `plan(call_no, entries)` decides failures."""

    def __init__(self, plan=None):
        self.calls: list[list[dict]] = []
        self.accepted: list[dict] = []
        self.plan = plan or (lambda n, entries: {})
        self.seq = 0

    def send_message_batch(self, QueueUrl, Entries):
        assert QueueUrl == QUEUE_URL
        n = len(self.calls)
        self.calls.append(Entries)
        decision = self.plan(n, Entries)
        if isinstance(decision, Exception):
            raise decision
        ok, failed = [], []
        for e in Entries:
            if e["Id"] in decision:
                code, sender = decision[e["Id"]]
                failed.append({"Id": e["Id"], "Code": code, "Message": "stub", "SenderFault": sender})
            else:
                self.seq += 1
                self.accepted.append(e)
                ok.append({"Id": e["Id"], "MessageId": f"m{self.seq}", "SequenceNumber": f"{self.seq:020d}"})
        return {"Successful": ok, "Failed": failed}


def _client_error(code):
    ClientError = pytest.importorskip("botocore.exceptions").ClientError
    return ClientError({"Error": {"Code": code, "Message": code}}, "SendMessageBatch")


def _per_group(entries):
    out = defaultdict(list)
    for e in entries:
        out[e["MessageGroupId"]].append(e["MessageDeduplicationId"])
    return out


def test_batches_hold_at_most_ten_entries_and_one_message_per_group(fixture_events):
    msgs = _msgs(fixture_events, 120)
    stub = StubSQS()
    m = SQSFifoProducer(stub, QUEUE_URL, sleep=lambda s: None).publish(msgs)
    assert m.records_delivered == 120 and m.records_failed_permanently == 0
    assert all(1 <= len(c) <= MAX_ENTRIES_PER_CALL for c in stub.calls)
    assert all(len({e["MessageGroupId"] for e in c}) == len(c) for c in stub.calls)
    assert len(stub.calls) < 120                                    # real batching, not one call per event
    assert _per_group(stub.accepted) == _per_group([{"MessageGroupId": x.group_id,
                                                     "MessageDeduplicationId": x.dedup_id} for x in msgs])


def test_batch_size_limit_is_respected():
    msgs = [SQSMessage(f"g{i}", f"d{i}", "x" * 3000) for i in range(10)]
    stub = StubSQS()
    SQSFifoProducer(stub, QUEUE_URL, max_batch_bytes=7000, sleep=lambda s: None).publish(msgs)
    assert [len(c) for c in stub.calls] == [2, 2, 2, 2, 2]


def test_partially_failed_entry_is_retried_before_later_messages_of_its_group(fixture_events):
    msgs = _msgs(fixture_events, 60)
    victim = msgs[0]

    def plan(n, entries):   # first attempt of the first message fails with a service-side error
        return {e["Id"]: ("InternalError", False) for e in entries
                if n == 0 and e["MessageDeduplicationId"] == victim.dedup_id}

    stub = StubSQS(plan)
    sleeps = []
    m = SQSFifoProducer(stub, QUEUE_URL, sleep=sleeps.append).publish(msgs)
    assert m.records_delivered == 60 and m.retry_attempts == 1 and m.error_codes == {"InternalError": 1}
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 5.0
    # per-group order of what SQS accepted equals the input order, despite the retry
    assert _per_group(stub.accepted) == _per_group([{"MessageGroupId": x.group_id,
                                                     "MessageDeduplicationId": x.dedup_id} for x in msgs])


def test_sender_fault_is_permanent_and_not_retried(fixture_events):
    msgs = _msgs(fixture_events, 24)
    bad = msgs[3]
    stub = StubSQS(lambda n, entries: {e["Id"]: ("InvalidParameterValue", True) for e in entries
                                       if e["MessageDeduplicationId"] == bad.dedup_id})
    m = SQSFifoProducer(stub, QUEUE_URL, sleep=lambda s: None).publish(msgs)
    assert m.records_failed_permanently == 1 and m.failed_event_ids == [bad.dedup_id]
    assert m.records_delivered == 23 and m.retry_attempts == 0
    assert sum(e["MessageDeduplicationId"] == bad.dedup_id for c in stub.calls for e in c) == 1


def test_throttled_call_is_retried_with_backoff(fixture_events):
    msgs = _msgs(fixture_events, 12)
    stub = StubSQS(lambda n, entries: _client_error("RequestThrottled") if n < 2 else {})
    sleeps = []
    m = SQSFifoProducer(stub, QUEUE_URL, sleep=sleeps.append, base_backoff_s=0.1, max_backoff_s=5).publish(msgs)
    assert m.records_delivered == 12 and m.records_failed_permanently == 0
    assert m.error_codes["RequestThrottled"] >= 2 and len(sleeps) == 2
    assert sleeps[1] >= sleeps[0] * 0.5                              # exponential with jitter in [0.5, 1]


def test_access_denied_call_fails_every_entry_without_retry(fixture_events):
    msgs = _msgs(fixture_events, 12)
    stub = StubSQS(lambda n, entries: _client_error("AccessDenied"))
    m = SQSFifoProducer(stub, QUEUE_URL, sleep=lambda s: None).publish(msgs)
    assert m.records_failed_permanently == 12 and m.records_delivered == 0 and m.retry_attempts == 0


def test_retries_stop_after_max_attempts(fixture_events):
    msgs = _msgs(fixture_events, 1)
    stub = StubSQS(lambda n, entries: {e["Id"]: ("InternalError", False) for e in entries})
    m = SQSFifoProducer(stub, QUEUE_URL, max_attempts=3, sleep=lambda s: None).publish(msgs)
    assert len(stub.calls) == 3 and m.records_failed_permanently == 1 and m.records_delivered == 0


# ---------- Moto SQS FIFO: producer, consumer, retry, idempotency ----------

def _fifo_queues(sqs, visibility=30, max_receive=5):
    dlq = sqs.create_queue(QueueName="aquaops-dev-telemetry-dlq.fifo",
                           Attributes={"FifoQueue": "true", "SqsManagedSseEnabled": "true"})["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    url = sqs.create_queue(QueueName=QUEUE, Attributes={
        "FifoQueue": "true", "ContentBasedDeduplication": "false", "SqsManagedSseEnabled": "true",
        "VisibilityTimeout": str(visibility),
        "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": max_receive})})["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    return url, arn, dlq


def _receive_all(sqs, url, limit=10):
    out = []
    while True:
        r = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=limit, MessageSystemAttributeNames=["All"],
                                WaitTimeSeconds=0)
        if not r.get("Messages"):
            return out
        out.extend(r["Messages"])
        for msg in r["Messages"]:
            sqs.delete_message(QueueUrl=url, ReceiptHandle=msg["ReceiptHandle"])


def _lambda_event(messages, arn):
    """The SQS event Lambda builds from received messages (same field names as AWS)."""
    return {"Records": [{
        "messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"],
        "attributes": {k: m["Attributes"][k] for k in ("MessageGroupId", "SequenceNumber", "SentTimestamp",
                                                         "ApproximateReceiveCount", "MessageDeduplicationId")},
        "eventSource": "aws:sqs", "eventSourceARN": arn, "awsRegion": REGION} for m in messages]}


def test_producer_against_moto_fifo_keeps_group_order_and_ids(moto_aws, fixture_events):
    import boto3
    sqs = boto3.client("sqs", region_name=REGION)
    url, _, _ = _fifo_queues(sqs)
    msgs = _msgs(fixture_events, 48)
    m = SQSFifoProducer(sqs, url, sleep=lambda s: None).publish(msgs)
    assert m.records_delivered == 48 and m.records_failed_permanently == 0
    got = _receive_all(sqs, url)
    assert len(got) == 48
    for g in got:
        body = json.loads(g["Body"])
        assert g["Attributes"]["MessageGroupId"] == stream_key(body["facility_id"], body["cooling_mode"])
        assert g["Attributes"]["MessageDeduplicationId"] == body["event_id"]
    by_group = defaultdict(list)
    for g in got:
        by_group[g["Attributes"]["MessageGroupId"]].append(json.loads(g["Body"])["event_time_utc"])
    want = defaultdict(list)
    for x in msgs:
        want[x.group_id].append(json.loads(x.body)["event_time_utc"])
    assert by_group == want
    assert all(v == sorted(v) for v in by_group.values())


def test_moto_fifo_drops_a_re_send_inside_the_dedup_interval(moto_aws, fixture_events):
    import boto3
    sqs = boto3.client("sqs", region_name=REGION)
    url, _, _ = _fifo_queues(sqs)
    SQSFifoProducer(sqs, url, sleep=lambda s: None).publish(_msgs(fixture_events, 12))
    later = list(encode_for_sqs(_events(fixture_events, 12), clock=lambda: datetime(2026, 12, 3, 6, 1, tzinfo=timezone.utc)))
    SQSFifoProducer(sqs, url, sleep=lambda s: None).publish(later)    # new bodies, same dedup ids
    assert len(_receive_all(sqs, url)) == 12


def _consumer(moto_queue_name):
    import boto3

    from aquaops_aws.lambdas.sqs_processor import SQSStreamProcessorApp
    from aquaops_aws.objectstore import S3Store
    from aquaops_aws.ops.incidents import NullIncidentSink
    from aquaops_aws.state.dynamo import DynamoStateStore, table_definitions
    from aquaops_stream.detection.model import load_all
    s3 = boto3.client("s3", region_name=REGION)
    s3.create_bucket(Bucket="aquaops-dev-lake-test", CreateBucketConfiguration={"LocationConstraint": REGION})
    ddb = boto3.resource("dynamodb", region_name=REGION)
    for d in table_definitions("aquaops-dev-state", "aquaops-dev-event-ledger"):
        ddb.create_table(**d)
    state = DynamoStateStore(ddb, "aquaops-dev-state", "aquaops-dev-event-ledger")
    app = SQSStreamProcessorApp(models=load_all(), state=state, store=S3Store(s3, "aquaops-dev-lake-test"),
                                incidents=NullIncidentSink(), pipeline="aws-sqs-stream-processor-v1",
                                queue_name=moto_queue_name, clock=lambda: NOW)
    return app, state


def test_end_to_end_producer_queue_consumer_and_redelivery_is_idempotent(moto_aws, fixture_events):
    import boto3

    from aquaops_aws.lambdas.sqs_event import parse_event
    sqs = boto3.client("sqs", region_name=REGION)
    url, arn, _ = _fifo_queues(sqs)
    events = _events(fixture_events, 24)
    SQSFifoProducer(sqs, url, sleep=lambda s: None).publish(encode_for_sqs(events, clock=lambda: NOW))
    received = _receive_all(sqs, url)
    app, state = _consumer(QUEUE)

    scored = failures = 0
    for i in range(0, len(received), 10):                      # Lambda FIFO batch size is at most 10
        out = app.handle(parse_event(_lambda_event(received[i:i + 10], arn)))
        failures += len(out["batchItemFailures"])
        scored += sum(r["scored"] for r in out["runs"])
    assert failures == 0 and scored == 24
    assert state.existing_event_ids([e["event_id"] for e in events]) == {e["event_id"] for e in events}

    # a redelivery (after the SQS dedup interval, or a Lambda retry) scores nothing twice
    again = app.handle(parse_event(_lambda_event(received[:10], arn)))
    assert again["batchItemFailures"] == []
    assert sum(r["scored"] for r in again["runs"]) == 0
    assert sum(r["duplicates"] for r in again["runs"]) == 10


def test_failed_messages_return_to_the_queue_and_redrive_to_the_dlq(moto_aws, fixture_events, monkeypatch):
    """The consumer reports a failed group; the queue redelivers it until maxReceiveCount, then the DLQ holds it."""
    import boto3

    from aquaops_aws.lambdas.sqs_event import parse_event
    sqs = boto3.client("sqs", region_name=REGION)
    url, arn, dlq = _fifo_queues(sqs, visibility=0, max_receive=2)
    events = _events(fixture_events, 1)
    SQSFifoProducer(sqs, url, sleep=lambda s: None).publish(encode_for_sqs(events, clock=lambda: NOW))
    app, _ = _consumer(QUEUE)
    monkeypatch.setattr(app, "_process_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("poison")))

    receives = 0
    for _ in range(4):
        r = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, MessageSystemAttributeNames=["All"])
        msgs = r.get("Messages", [])
        if not msgs:
            continue
        receives += 1
        out = app.handle(parse_event(_lambda_event(msgs, arn)))
        assert out["batchItemFailures"] == [{"itemIdentifier": msgs[0]["MessageId"]}]
        # Lambda does not delete failed items; they become visible again after the visibility timeout
    assert receives == 2
    moved = sqs.receive_message(QueueUrl=dlq, MaxNumberOfMessages=10).get("Messages", [])
    assert len(moved) == 1 and json.loads(moved[0]["Body"])["event_id"] == events[0]["event_id"]
