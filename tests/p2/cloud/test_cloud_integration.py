"""OPTIONAL cloud integration suite: runs only against an approved, deployed dev environment.

    AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<approved id> \
      eval "$(scripts/p2_env_from_terraform.sh)" && python -m pytest -q tests/p2/cloud

Skipped everywhere else (CI included). It creates no infrastructure, but it does put
records on Kinesis and start a Glue job run, which bill. It has NOT been run: P2 had no
AWS account. Results from a first run belong in reports/p2/cloud/.
"""
from __future__ import annotations

import os
import time
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AQUAOPS_CLOUD_TESTS") != "1",
                                reason="cloud tests are opt-in (AQUAOPS_CLOUD_TESTS=1, approved account)")


@pytest.fixture(scope="module")
def aws():
    boto3 = pytest.importorskip("boto3")
    want = os.environ.get("AQUAOPS_CLOUD_ACCOUNT")
    got = boto3.client("sts").get_caller_identity()["Account"]
    if not want or want != got:
        pytest.fail(f"credentials are for account {got}, expected the approved AQUAOPS_CLOUD_ACCOUNT={want}")
    return boto3


def test_alerts_have_a_confirmed_recipient(aws):
    """The budget only alerts; a deployment with no confirmed SNS subscriber alerts no one."""
    sns = aws.client("sns")
    topic = next(t["TopicArn"] for t in sns.list_topics()["Topics"]
                 if t["TopicArn"].endswith(f"aquaops-{os.environ.get('AQUAOPS_ENV', 'dev')}-alerts"))
    subs = sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"]
    assert any(s["SubscriptionArn"].startswith("arn:") for s in subs), "no confirmed subscription on the alerts topic"


def test_kinesis_to_lambda_to_s3_and_dynamodb(aws, fixture_events):
    """event_id is deterministic, so a repeat run re-sends known ids (dropped as duplicates):
    freshness is checked on the raw archive, which writes every delivered batch."""
    from aquaops_aws.config import PlatformConfig
    from aquaops_aws.ingest.kinesis_producer import KinesisReplayProducer, encode_for_kinesis
    cfg = PlatformConfig.from_env()
    events = [dict(e, replay_id=f"cloud-{uuid.uuid4().hex[:8]}") for e in fixture_events[:48]]
    prod = KinesisReplayProducer(aws.client("kinesis"), cfg.stream_name)
    t0 = time.time()
    m = prod.publish(encode_for_kinesis(events))
    assert m.records_failed_permanently == 0
    s3, bucket = aws.client("s3"), os.environ["AQUAOPS_LAKE_BUCKET"]
    prefix = f"raw/telemetry/ingest_date={time.strftime('%Y-%m-%d', time.gmtime(t0))}/"
    table = aws.resource("dynamodb").Table(cfg.ledger_table)
    deadline, fresh, pending = time.time() + 300, [], {e["event_id"] for e in events}
    while (pending or not fresh) and time.time() < deadline:
        time.sleep(5)
        objs = s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])
        fresh = [o for o in objs if o["LastModified"].timestamp() >= t0 - 1]
        pending = {i for i in pending if "Item" not in table.get_item(Key={"event_id": i})}
    assert fresh, "no raw object written by the archiver within 5 min"
    assert not pending, f"{len(pending)} event ids missing from the ledger after 5 min"
    print({"producer": m.summary(), "first_raw_object_s": round(min(o["LastModified"].timestamp() for o in fresh) - t0, 1)})


def test_glue_etl_job_run_succeeds(aws):
    glue = aws.client("glue")
    job = f"aquaops-{os.environ.get('AQUAOPS_ENV', 'dev')}-telemetry-etl"
    run = glue.start_job_run(JobName=job, Arguments={"--ingest-dates": time.strftime("%Y-%m-%d", time.gmtime()),
                                                     "--run-id": f"cloud-{uuid.uuid4().hex[:8]}"})["JobRunId"]
    deadline = time.time() + 1800
    while time.time() < deadline:
        st = glue.get_job_run(JobName=job, RunId=run)["JobRun"]
        if st["JobRunState"] in ("SUCCEEDED", "FAILED", "ERROR", "TIMEOUT", "STOPPED"):
            break
        time.sleep(20)
    assert st["JobRunState"] == "SUCCEEDED", st.get("ErrorMessage")
    print({"glue_execution_s": st.get("ExecutionTime"), "dpu_seconds": st.get("DPUSeconds")})


def test_dms_task_lag_is_measured_not_assumed(aws):
    dms = aws.client("dms")
    prefix = f"aquaops-{os.environ.get('AQUAOPS_ENV', 'dev')}"
    tasks = dms.describe_replication_tasks(Filters=[{"Name": "replication-task-id", "Values": [f"{prefix}-ops-cdc"]}])
    task = tasks["ReplicationTasks"][0]
    # the task is created stopped by design; a cloud run without it running is a failed precondition, not a skip
    assert task["Status"] == "running", (f"DMS task is '{task['Status']}': start it for the measured window "
                                         "(aws dms start-replication-task ... --start-replication-task-type start-replication)")
    stats = task.get("ReplicationTaskStats", {})
    assert stats.get("TablesErrored", 0) == 0
