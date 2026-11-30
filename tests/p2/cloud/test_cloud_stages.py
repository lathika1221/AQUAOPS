"""OPTIONAL stage-gated cloud validation (docs/P2_AWS_DEPLOYMENT_STAGES.md, stage 5 protocol).

    AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<approved id> AQUAOPS_CLOUD_STAGE=<1..4> \
      eval "$(scripts/p2_env_from_terraform.sh)" && python -m pytest -q tests/p2/cloud -rs

Each test runs only when the deployed stage includes the feature it checks (AQUAOPS_CLOUD_STAGE).
These checks are read-only apart from what test_cloud_integration.py already does (Kinesis records,
one Glue job run). They have NOT been run: no AWS account has been provided. CI skips them.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AQUAOPS_CLOUD_TESTS") != "1",
                                reason="cloud tests are opt-in (AQUAOPS_CLOUD_TESTS=1, approved account)")
STAGE = int(os.environ.get("AQUAOPS_CLOUD_STAGE", "0") or 0)
ENV = os.environ.get("AQUAOPS_ENV", "dev")
PREFIX = f"aquaops-{ENV}"


def stage(n: int):
    return pytest.mark.skipif(STAGE < n, reason=f"needs AQUAOPS_CLOUD_STAGE >= {n}")


@pytest.fixture(scope="module")
def aws():
    boto3 = pytest.importorskip("boto3")
    want = os.environ.get("AQUAOPS_CLOUD_ACCOUNT")
    got = boto3.client("sts").get_caller_identity()["Account"]
    if not want or want != got:
        pytest.fail(f"credentials are for account {got}, expected the approved AQUAOPS_CLOUD_ACCOUNT={want}")
    return boto3


# ------------------------------------------------------------------ stage 1: foundation
@stage(1)
def test_stage1_inventory_is_tagged_and_in_the_approved_region(aws):
    tag = aws.client("resourcegroupstaggingapi")
    arns = [r["ResourceARN"] for page in tag.get_paginator("get_resources").paginate(
        TagFilters=[{"Key": "project", "Values": ["aquaops"]}, {"Key": "environment", "Values": [ENV]}])
        for r in page["ResourceTagMappingList"]]
    region = os.environ["AWS_REGION"]
    assert arns, "no tagged resources found"
    wrong = [a for a in arns if a.split(":")[3] not in ("", region)]
    assert not wrong, f"resources outside {region}: {wrong}"
    print({"tagged_resources": len(arns)})


@stage(1)
def test_stage1_kinesis_dynamodb_ecr(aws):
    s = aws.client("kinesis").describe_stream_summary(StreamName=os.environ["AQUAOPS_KINESIS_STREAM"])["StreamDescriptionSummary"]
    assert s["StreamStatus"] == "ACTIVE" and s["OpenShardCount"] == int(os.environ.get("AQUAOPS_EXPECTED_SHARDS", "1"))
    ddb = aws.client("dynamodb")
    for t in (os.environ["AQUAOPS_STATE_TABLE"], os.environ["AQUAOPS_LEDGER_TABLE"]):
        assert ddb.describe_table(TableName=t)["Table"]["TableStatus"] == "ACTIVE", t
    repos = aws.client("ecr").describe_repositories()["repositories"]
    ours = [r for r in repos if r["repositoryName"].startswith(PREFIX)]
    assert ours and all(r["imageTagMutability"] == "IMMUTABLE" for r in ours)


@stage(1)
def test_stage1_lake_buckets_block_public_access_and_have_lifecycle(aws):
    s3 = aws.client("s3")
    b = os.environ["AQUAOPS_LAKE_BUCKET"]
    pab = s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"]
    assert all(pab.values()), pab
    assert s3.get_bucket_lifecycle_configuration(Bucket=b)["Rules"]


@stage(1)
def test_stage1_budget_exists(aws):
    acct = os.environ["AQUAOPS_CLOUD_ACCOUNT"]
    budgets = aws.client("budgets").describe_budgets(AccountId=acct).get("Budgets", [])
    assert any(b["BudgetName"].startswith(PREFIX) for b in budgets), "no AQUAOPS budget"


# ------------------------------------------------------------------ stage 2: Lambda + Kinesis
@stage(2)
def test_stage2_lambdas_run_the_expected_immutable_image(aws):
    lam = aws.client("lambda")
    want = os.environ.get("AQUAOPS_EXPECTED_LAMBDA_IMAGE")
    for f in ("raw-archiver", "stream-processor"):
        code = lam.get_function(FunctionName=f"{PREFIX}-{f}")["Code"]
        assert code.get("ImageUri"), f
        if want:
            assert code["ImageUri"] == want, (f, code["ImageUri"])


@stage(2)
def test_stage2_event_source_mappings_have_failure_handling(aws):
    lam = aws.client("lambda")
    for f in ("raw-archiver", "stream-processor"):
        maps = lam.list_event_source_mappings(FunctionName=f"{PREFIX}-{f}")["EventSourceMappings"]
        assert maps, f
        for m in maps:
            assert m["State"] in ("Enabled", "Enabling"), (f, m["State"])
            assert m.get("BisectBatchOnFunctionError") is True, f
            assert m.get("MaximumRetryAttempts", -1) >= 0, f
            assert m.get("DestinationConfig", {}).get("OnFailure", {}).get("Destination", "").startswith("arn:aws:sqs:"), f


@stage(2)
def test_stage2_on_failure_queue_is_empty_after_a_clean_run(aws):
    sqs = aws.client("sqs")
    url = sqs.get_queue_url(QueueName=f"{PREFIX}-stream-on-failure")["QueueUrl"]
    n = int(sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]
            ["ApproximateNumberOfMessages"])
    assert n == 0, f"{n} failed batches in the on-failure queue: inspect before continuing"


# ------------------------------------------------------------------ stage 3: Glue + EMR
@stage(3)
def test_stage3_glue_data_quality_ruleset_and_emr_application(aws):
    glue = aws.client("glue")
    rules = glue.list_data_quality_rulesets()["Rulesets"]
    assert any(r["Name"].startswith(PREFIX) for r in rules)
    app = aws.client("emr-serverless").get_application(applicationId=os.environ["AQUAOPS_EMR_APP_ID"])["application"]
    assert app["state"] in ("CREATED", "STARTED", "STOPPED"), app["state"]
    job = os.environ.get("AQUAOPS_EMR_JOB_RUN_ID")
    if job:
        run = aws.client("emr-serverless").get_job_run(applicationId=app["applicationId"], jobRunId=job)["jobRun"]
        assert run["state"] == "SUCCESS", run.get("stateDetails")


# ------------------------------------------------------------------ stage 4: Aurora, DMS, Redshift
@stage(4)
def test_stage4_aurora_dms_redshift_available(aws):
    rds = aws.client("rds")
    c = rds.describe_db_clusters(DBClusterIdentifier=f"{PREFIX}-ops")["DBClusters"][0]
    assert c["Status"] == "available"
    inst = aws.client("dms").describe_replication_instances(
        Filters=[{"Name": "replication-instance-id", "Values": [f"{PREFIX}-dms"]}])["ReplicationInstances"]
    assert inst and inst[0]["ReplicationInstanceStatus"] == "available"
    wg = aws.client("redshift-serverless").get_workgroup(workgroupName=os.environ["AQUAOPS_REDSHIFT_WORKGROUP"])["workgroup"]
    assert wg["status"] == "AVAILABLE"


@stage(4)
def test_stage4_cdc_heartbeat_latency_is_reported(aws):
    """DMS publishes CDCLatencySource/Target per task; a measured value must exist during the window."""
    cw = aws.client("cloudwatch")
    end = dt.datetime.now(dt.timezone.utc)
    pts = cw.get_metric_statistics(Namespace="AWS/DMS", MetricName="CDCLatencySource",
                                   Dimensions=[{"Name": "ReplicationInstanceIdentifier", "Value": f"{PREFIX}-dms"}],
                                   StartTime=end - dt.timedelta(hours=1), EndTime=end, Period=300, Statistics=["Maximum"])
    assert pts["Datapoints"], "no CDC latency datapoints in the last hour (is the task running?)"
    print({"cdc_latency_source_max_s": max(p["Maximum"] for p in pts["Datapoints"])})


# ------------------------------------------------------------------ cost (any stage; Cost Explorer bills $0.01 per request)
@stage(1)
def test_cost_explorer_figures_are_captured(aws):
    if os.environ.get("AQUAOPS_CLOUD_COST") != "1":
        pytest.skip("set AQUAOPS_CLOUD_COST=1 to query Cost Explorer (one paid request)")
    ce = aws.client("ce", region_name="us-east-1")
    end = dt.date.today()
    r = ce.get_cost_and_usage(TimePeriod={"Start": str(end - dt.timedelta(days=7)), "End": str(end)}, Granularity="DAILY",
                              Metrics=["UnblendedCost"], Filter={"Tags": {"Key": "project", "Values": ["aquaops"]}},
                              GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
    print({"cost_explorer": r["ResultsByTime"]})
