"""Cost estimate for one P2 test run and for the idle month, from AWS's public price list.

    python scripts/p2_cost_estimate.py --refresh      # download us-east-1 offers, write the price snapshot
    python scripts/p2_cost_estimate.py                # estimate from the committed snapshot

Prices come from the AWS Price List bulk files (https://pricing.us-east-1.amazonaws.com,
no credentials needed), on-demand, us-east-1, USD, excluding tax. The Free Tier is NOT
applied: whether an account still has it, and for which services, varies. Usage
quantities are ASSUMPTIONS (listed in the output); no AWS run has been measured, so the
estimate must be replaced by Cost Explorer figures after the first real run.
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "p2" / "cost"
SNAPSHOT = OUT / "pricing_snapshot_us-east-1.json"
BASE = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/{svc}/current/us-east-1/index.json"

# (key, service offer, usagetype, description must contain (case-insensitive), first tier only)
PRICES = [
    ("kinesis_shard_hour", "AmazonKinesis", "Storage-ShardHour", ""),
    ("kinesis_put_payload_unit", "AmazonKinesis", "PutRequestPayloadUnits", ""),
    ("lambda_gb_second", "AWSLambda", "Lambda-GB-Second", "Tier-1"),
    ("lambda_request", "AWSLambda", "Request", ""),
    ("dynamodb_wru", "AmazonDynamoDB", "WriteRequestUnits", ""),
    ("dynamodb_rru", "AmazonDynamoDB", "ReadRequestUnits", ""),
    ("dynamodb_storage_gb_month", "AmazonDynamoDB", "TimedStorage-ByteHrs", ""),
    ("s3_storage_gb_month", "AmazonS3", "TimedStorage-ByteHrs", "first 50 TB"),
    ("s3_put_request", "AmazonS3", "Requests-Tier1", ""),
    ("s3_get_request", "AmazonS3", "Requests-Tier2", ""),
    ("glue_dpu_hour", "AWSGlue", "USE1-ETL-DPU-Hour", ""),
    ("glue_crawler_dpu_hour", "AWSGlue", "USE1-Crawler-DPU-Hour", ""),
    ("emr_serverless_vcpu_hour", "ElasticMapReduce", "USE1-EMR-SERVERLESS-vCPUHours", ""),
    ("emr_serverless_gb_hour", "ElasticMapReduce", "USE1-EMR-SERVERLESS-MemoryGBHours", ""),
    ("emr_serverless_storage_gb_hour", "ElasticMapReduce", "USE1-EMR-SERVERLESS-StorageGBHours", ""),
    ("aurora_pg_serverless_v2_acu_hour", "AmazonRDS", "Aurora:ServerlessV2Usage", "PostgreSQL"),
    ("aurora_storage_gb_month", "AmazonRDS", "Aurora:StorageUsage", "Aurora PostgreSQL"),
    ("aurora_io_request", "AmazonRDS", "Aurora:StorageIOUsage", "Aurora PostgreSQL"),
    ("dms_t3_micro_hour", "AWSDatabaseMigrationSvc", "InstanceUsg:dms.t3.micro", ""),
    ("dms_gp2_gb_month", "AWSDatabaseMigrationSvc", "DMS:GP2-Storage", ""),
    ("redshift_serverless_rpu_hour", "AmazonRedshift", "USE1-Redshift:ServerlessUsage", ""),
    ("redshift_managed_storage_gb_month", "AmazonRedshift", "USE1-RMS:Serverless", ""),
    ("secret_month", "AWSSecretsManager", "USE1-AWSSecretsManager-Secrets", ""),
    ("vpc_interface_endpoint_hour", "AmazonVPC", "USE1-VpcEndpoint-Hours", ""),
    ("cloudwatch_alarm_month", "AmazonCloudWatch", "CW:AlarmMonitorUsage", "standard resolution"),
    ("cloudwatch_logs_ingest_gb", "AmazonCloudWatch", "USE1-DataProcessing-Bytes", "Standard log class"),
    ("ecr_storage_gb_month", "AmazonECR", "TimedStorage-ByteHrs", ""),
]
HOURS_PER_MONTH = 730


def refresh() -> dict:
    snap: dict = {"source": BASE.format(svc="<service>"), "region": "us-east-1", "currency": "USD",
                  "term": "OnDemand", "publication_dates": {}, "prices": {}}
    offers: dict[str, dict] = {}
    for key, svc, ut, desc in PRICES:
        if svc not in offers:
            with urllib.request.urlopen(BASE.format(svc=svc), timeout=120) as r:
                offers[svc] = json.load(r)
            snap["publication_dates"][svc] = offers[svc]["publicationDate"]
        d = offers[svc]
        found = []
        for sku, p in d["products"].items():
            if p["attributes"].get("usagetype") != ut:
                continue
            for term in d["terms"].get("OnDemand", {}).get(sku, {}).values():
                for dim in term["priceDimensions"].values():
                    usd = float(dim["pricePerUnit"].get("USD", 0))
                    if usd > 0 and desc.lower() in dim["description"].lower():
                        found.append((usd, dim["unit"], dim["description"], sku))
        if not found:
            raise SystemExit(f"price not found: {key} ({svc} {ut} '{desc}')")
        usd, unit, text, sku = max(found)       # first (most expensive) tier when tiered
        snap["prices"][key] = {"usd": usd, "unit": unit, "usagetype": ut, "service": svc, "sku": sku, "description": text}
    OUT.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snap, indent=2) + "\n")
    return snap


# --- usage assumptions for ONE test run (a time-boxed window with every flag on) ----------
RUN = {
    "window_hours": 4.0,             # Kinesis, DMS instance, interface endpoint and Aurora exist this long
    "events": 8928,                  # one local-pipeline replay (2 datasets x 6 streams x 31 days x 24 h)
    "event_kb": 1.0,                 # P1 JSON event, rounded up to one 25 KB payload unit per record
    "lambda_invocations": 2 * 20,    # two consumers, ~20 batches each
    "lambda_seconds_each": 3.0,
    "lambda_gb": {"raw-archiver": 0.5, "stream-processor": 1.0},
    "ddb_writes": 8928 * 3,          # ledger put + latest state + checkpoint per event (upper bound)
    "ddb_reads": 8928 * 2,
    "glue_runs": [("telemetry-etl", 2, 0.25), ("cdc-apply", 2, 0.17), ("crawler", 1, 0.17)],   # (job, DPU, hours incl. 1-min minimum)
    "emr": {"driver_vcpu": 2, "driver_gb": 4, "executors": 4, "exec_vcpu": 4, "exec_gb": 8, "disk_gb_per_worker": 20,
            "hours": 0.25},
    "aurora_acu_avg": 1.0,           # DMS keeps a connection open, so the cluster does not pause in the window
    "aurora_storage_gb": 1.0,
    "redshift_active_minutes": 10.0, # dbt build of 18 models + 45 tests at 8 RPU, 60 s minimum per active period
    "s3_puts": 3000,
    "s3_gets": 10000,
    "s3_gb": 0.5,
    "log_gb": 0.2,
}
IDLE = {                             # resources left in place for a month with nothing running
    "s3_gb": 0.5, "ddb_gb": 0.05, "ecr_gb": 0.9 + 1.5, "alarms": 10, "secrets_if_aurora_and_redshift": 2,
    "aurora_storage_gb": 1.0, "redshift_storage_gb": 0.2, "dms_storage_gb": 20, "az_count": 3,
}

# Staged deployment (docs/P2_AWS_DEPLOYMENT_STAGES.md). Alarm counts come from the offline plans
# reports/p2/terraform/plan_summary_stage<n>.json (a test keeps them in step); the all-flags idle total
# above keeps its older, more conservative assumption of 10 alarms.
STAGES = {
    1: {"name": "foundation", "alarms": 3, "ecr_gb": 0.0, "flags": False,
        "window": ["kinesis (1 shard, window)"]},
    2: {"name": "lambda", "alarms": 5, "ecr_gb": 0.9, "flags": False,
        "window": ["kinesis (1 shard, window)", "lambda (2 consumers)", "dynamodb (on-demand requests)", "s3 requests",
                   "cloudwatch logs ingest"]},
    3: {"name": "batch", "alarms": 5, "ecr_gb": 0.9 + 1.5, "flags": False,
        "window": ["kinesis (1 shard, window)", "lambda (2 consumers)", "dynamodb (on-demand requests)", "s3 requests",
                   "cloudwatch logs ingest", "glue (ETL and crawler, no CDC apply)", "emr serverless (backfill)"]},
    4: {"name": "optional", "alarms": 6, "ecr_gb": 0.9 + 1.5, "flags": True, "window": "all"},
}


def estimate(snap: dict) -> dict:
    p = {k: v["usd"] for k, v in snap["prices"].items()}
    r, h = RUN, RUN["window_hours"]
    emr = r["emr"]
    emr_vcpu_h = (emr["driver_vcpu"] + emr["executors"] * emr["exec_vcpu"]) * emr["hours"]
    emr_gb_h = (emr["driver_gb"] + emr["executors"] * emr["exec_gb"]) * emr["hours"]
    emr_disk_h = (1 + emr["executors"]) * emr["disk_gb_per_worker"] * emr["hours"]
    run = {
        "kinesis (1 shard, window)": h * p["kinesis_shard_hour"] + r["events"] * p["kinesis_put_payload_unit"],
        "lambda (2 consumers)": sum(r["lambda_invocations"] / 2 * r["lambda_seconds_each"] * gb * p["lambda_gb_second"]
                                    for gb in r["lambda_gb"].values()) + r["lambda_invocations"] * p["lambda_request"],
        "dynamodb (on-demand requests)": r["ddb_writes"] * p["dynamodb_wru"] + r["ddb_reads"] * p["dynamodb_rru"],
        "glue (ETL, CDC apply, crawler)": sum(dpu * hrs * (p["glue_crawler_dpu_hour"] if j == "crawler" else p["glue_dpu_hour"])
                                              for j, dpu, hrs in r["glue_runs"]),
        "emr serverless (backfill)": emr_vcpu_h * p["emr_serverless_vcpu_hour"] + emr_gb_h * p["emr_serverless_gb_hour"]
                                     + emr_disk_h * p["emr_serverless_storage_gb_hour"],
        "aurora serverless v2 (window)": h * r["aurora_acu_avg"] * p["aurora_pg_serverless_v2_acu_hour"],
        "dms t3.micro (window)": h * p["dms_t3_micro_hour"],
        "redshift serverless (8 RPU)": 8 * r["redshift_active_minutes"] / 60 * p["redshift_serverless_rpu_hour"],
        "vpc interface endpoint (3 AZ, window)": h * IDLE["az_count"] * p["vpc_interface_endpoint_hour"],
        "s3 requests": r["s3_puts"] * p["s3_put_request"] + r["s3_gets"] * p["s3_get_request"],
        "cloudwatch logs ingest": r["log_gb"] * p["cloudwatch_logs_ingest_gb"],
    }
    # idle month, split by what bills by the hour even when nothing runs
    idle_hourly = {
        "kinesis stream (1 provisioned shard)": HOURS_PER_MONTH * p["kinesis_shard_hour"],
        "dms replication instance (t3.micro) + 20 GB": HOURS_PER_MONTH * p["dms_t3_micro_hour"] + IDLE["dms_storage_gb"] * p["dms_gp2_gb_month"],
        "secrets manager interface endpoint (3 AZ)": HOURS_PER_MONTH * IDLE["az_count"] * p["vpc_interface_endpoint_hour"],
    }
    idle_storage = {
        "s3 lake/artifacts/logs": IDLE["s3_gb"] * p["s3_storage_gb_month"],
        "dynamodb storage": IDLE["ddb_gb"] * p["dynamodb_storage_gb_month"],
        "ecr images (lambda + emr)": IDLE["ecr_gb"] * p["ecr_storage_gb_month"],
        "cloudwatch alarms": IDLE["alarms"] * p["cloudwatch_alarm_month"],
        "aurora storage (paused cluster)": IDLE["aurora_storage_gb"] * p["aurora_storage_gb_month"],
        "redshift managed storage": IDLE["redshift_storage_gb"] * p["redshift_managed_storage_gb_month"],
        "secrets (aurora + redshift admin)": IDLE["secrets_if_aurora_and_redshift"] * p["secret_month"],
    }
    rnd = lambda d: {k: round(v, 4) for k, v in d.items()}          # noqa: E731
    run_extra = {"glue (ETL and crawler, no CDC apply)": sum(
        dpu * hrs * (p["glue_crawler_dpu_hour"] if j == "crawler" else p["glue_dpu_hour"])
        for j, dpu, hrs in r["glue_runs"] if j != "cdc-apply")}
    stages = {}
    for n, st in STAGES.items():
        idle = {"kinesis stream (1 provisioned shard)": idle_hourly["kinesis stream (1 provisioned shard)"],
                "s3 + dynamodb storage": idle_storage["s3 lake/artifacts/logs"] + idle_storage["dynamodb storage"],
                "ecr images": st["ecr_gb"] * p["ecr_storage_gb_month"],
                "cloudwatch alarms": st["alarms"] * p["cloudwatch_alarm_month"]}
        if st["flags"]:
            idle.update({k: v for k, v in idle_hourly.items() if not k.startswith("kinesis")})
            idle.update({k: idle_storage[k] for k in ("aurora storage (paused cluster)", "redshift managed storage",
                                                       "secrets (aurora + redshift admin)")})
        window = run if st["window"] == "all" else {k: {**run, **run_extra}[k] for k in st["window"]}
        stages[f"stage{n}_{st['name']}"] = {
            "idle_month_usd": round(sum(idle.values()), 2), "idle_month_lines_usd": rnd(idle),
            "hourly_while_idle_usd": round(sum(v for k, v in idle.items()
                                               if k.startswith(("kinesis", "dms", "secrets manager"))) / HOURS_PER_MONTH, 4),
            "test_window_4h_usd": round(sum(window.values()), 2), "alarms": st["alarms"]}
    return {
        "note": "ESTIMATE from public on-demand prices and assumed usage; Free Tier not applied; not measured on AWS",
        "price_publication_dates": snap["publication_dates"],
        "assumptions": {"run": RUN, "idle": IDLE},
        "per_test_run_usd": rnd(run), "per_test_run_total_usd": round(sum(run.values()), 2),
        "idle_month_hourly_billed_usd": rnd(idle_hourly), "idle_month_storage_usd": rnd(idle_storage),
        "idle_month_total_usd_all_flags_on": round(sum(idle_hourly.values()) + sum(idle_storage.values()), 2),
        "idle_month_total_usd_defaults": round(idle_hourly["kinesis stream (1 provisioned shard)"]
                                               + sum(v for k, v in idle_storage.items() if not k.startswith(("aurora", "redshift", "secrets"))), 2),
        "stages": stages,
        "not_billed_when_idle": ["Lambda", "Glue jobs and crawlers", "EMR Serverless (no pre-initialized capacity, auto-stop 5 min)",
                                 "Redshift Serverless compute (storage still bills)", "DynamoDB on-demand requests",
                                 "S3 gateway endpoint", "Aurora compute while auto-paused (storage still bills)"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    snap = refresh() if a.refresh else json.loads(SNAPSHOT.read_text())
    est = estimate(snap)
    (OUT / "cost_estimate.json").write_text(json.dumps(est, indent=2) + "\n")
    print(json.dumps({k: est[k] for k in est if k not in ("assumptions", "price_publication_dates")}, indent=2))


if __name__ == "__main__":
    main()
