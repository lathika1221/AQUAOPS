"""Cost model for the SQS-first MVP in Asia Pacific (Sydney), ap-southeast-2.

    python scripts/p2_sqs_mvp_cost.py --refresh   # download the ap-southeast-2 offers, write the price snapshot
    python scripts/p2_sqs_mvp_cost.py             # estimate from the committed snapshot

Prices: the official AWS Price List bulk offer files for ap-southeast-2
(https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/<service>/current/ap-southeast-2/index.json,
public, no credentials), on-demand, USD, excluding tax. The Free Tier is NOT applied: for every
usage type the first *paid* price row is used, so the "first 1 million SQS requests", "first 25 GB
DynamoDB storage", "first 1,000 SNS e-mails" and "20,000 KMS requests" rows are skipped.

Usage quantities are ASSUMPTIONS (written into the output), deliberately upper bounds where the
behaviour is not documented. Nothing has run on AWS; replace these figures with Cost Explorer
data after the first approved test window. Resource counts come from the committed offline plans
(reports/p2/terraform/plan_summary_mvp_sqs_only*.json).
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "p2" / "cost"
REGION = "ap-southeast-2"
SNAPSHOT = OUT / f"pricing_snapshot_{REGION}.json"
ESTIMATE = OUT / "sqs_mvp_cost_estimate.json"
TF = ROOT / "reports" / "p2" / "terraform"
BASE = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/{svc}/current/" + REGION + "/index.json"
CEILING_USD = 10.0
HOURS_PER_MONTH = 730

# (key, service offer code, exact usagetype)
PRICES = [
    ("sqs_fifo_request", "AWSQueueService", "APS2-Requests-FIFO-Tier1"),
    ("lambda_gb_second_x86", "AWSLambda", "APS2-Lambda-GB-Second"),
    ("lambda_request", "AWSLambda", "APS2-Request"),
    ("dynamodb_wru", "AmazonDynamoDB", "APS2-WriteRequestUnits"),
    ("dynamodb_rru", "AmazonDynamoDB", "APS2-ReadRequestUnits"),
    ("dynamodb_storage_gb_month", "AmazonDynamoDB", "APS2-TimedStorage-ByteHrs"),
    ("s3_standard_gb_month", "AmazonS3", "APS2-TimedStorage-ByteHrs"),
    ("s3_put_request", "AmazonS3", "APS2-Requests-Tier1"),
    ("s3_get_request", "AmazonS3", "APS2-Requests-Tier2"),
    ("cloudwatch_logs_ingest_gb", "AmazonCloudWatch", "APS2-DataProcessing-Bytes"),
    ("cloudwatch_logs_storage_gb_month", "AmazonCloudWatch", "APS2-TimedStorage-ByteHrs"),
    ("cloudwatch_alarm_month", "AmazonCloudWatch", "APS2-CW:AlarmMonitorUsage"),
    ("ecr_storage_gb_month", "AmazonECR", "APS2-TimedStorage-ByteHrs"),
    ("kms_request", "awskms", "ap-southeast-2-KMS-Requests"),
    ("sns_email", "AmazonSNS", "APS2-DeliveryAttempts-SMTP"),
    # for comparison only: what the Kinesis path would add while it exists
    ("kinesis_shard_hour", "AmazonKinesis", "APS2-Storage-ShardHour"),
]


def refresh() -> dict:
    snap: dict = {"source": BASE.format(svc="<service>"), "region": REGION, "currency": "USD", "term": "OnDemand",
                  "free_tier": "not applied (first paid price row per usage type)",
                  "publication_dates": {}, "prices": {}}
    offers: dict[str, dict] = {}
    for key, svc, ut in PRICES:
        if svc not in offers:
            with urllib.request.urlopen(BASE.format(svc=svc), timeout=120) as r:
                offers[svc] = json.load(r)
            snap["publication_dates"][svc] = offers[svc]["publicationDate"]
        d = offers[svc]
        rows = []
        for sku, p in d["products"].items():
            if p["attributes"].get("usagetype") != ut:
                continue
            for term in d["terms"].get("OnDemand", {}).get(sku, {}).values():
                for dim in term["priceDimensions"].values():
                    usd = float(dim["pricePerUnit"].get("USD", 0))
                    if usd > 0:          # skips free-tier rows
                        rows.append((float(dim["beginRange"]), usd, dim["unit"], dim["description"], sku))
        if not rows:
            raise SystemExit(f"price not found: {key} ({svc} {ut})")
        begin, usd, unit, text, sku = min(rows)                     # first paid tier
        snap["prices"][key] = {"usd": usd, "unit": unit, "usagetype": ut, "service": svc, "sku": sku,
                               "tier_begin": begin, "description": text}
    OUT.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snap, indent=2) + "\n")
    return snap


# --- assumptions -------------------------------------------------------------------------------
IDLE = {                              # SQS MVP stage left in place for a month, event source mapping disabled
    "s3_gb": 0.1,                     # a few test windows of raw + processed JSONL.gz (lifecycle expires them)
    "dynamodb_gb": 0.05,
    "ecr_image_gb": 0.9,              # Lambda image size noted in the P2 build (to be measured after the push)
    "ecr_images_kept": 1,             # the lifecycle policy keeps at most 5; only one push is planned
    "log_storage_gb": 0.05,           # 14-day retention
    "kms_requests": 2000,             # AWS managed keys (DynamoDB SSE, SNS); data keys are cached
    # Terraform remote state (docs/p2/TERRAFORM_STATE.md): one versioned SSE-S3 bucket in ap-southeast-2
    # holding aquaops/dev and aquaops/account state. Upper bounds: 0.01 GB with every version kept,
    # 100 init/plan/apply runs a month x (2 LIST + 3 PUT incl. the lock object = 5 PUT-class, 3 GET).
    "tf_state_gb": 0.01,
    "tf_state_runs": 100,
    "tf_state_put_class_per_run": 5,  # ListBucket is billed at the PUT/COPY/POST/LIST rate
    "tf_state_get_per_run": 3,
}
POLLING = {                           # Lambda's standard-mode SQS pollers while the mapping is ENABLED
    "pollers_assumed": 5,             # not documented for FIFO; AWS documents scaling down to as few as 2
    "pollers_upper": 10,              # sensitivity bound used for the ceiling check
    "long_poll_seconds": 20,          # each empty receive waits up to 20 s
}
WINDOW = {                            # one realistic 4-hour test window with the SQS image deployed
    "hours": 4.0,
    "events": 8928,                   # same replay size as the Kinesis estimate (2 datasets x 6 streams x 31 days x 24 h)
    "sqs_requests_per_event": 3,      # upper bound: send + receive + delete each billed separately (batching lowers it)
    "lambda_invocations": 8928,       # upper bound: one invocation per message (FIFO batches of up to 10 lower it)
    "lambda_seconds_each": 1.0,
    "lambda_gb": 1.0,                 # sqs-stream-processor memory_size = 1024 MB, x86_64
    "lambda_cold_starts": 10,
    "lambda_init_seconds": 10.0,      # container-image INIT, billed
    "ddb_wru_per_event": 20,          # ledger + checkpoint in a transaction (2x WRU) + latest state, items up to 4 KB
    "ddb_rru_per_event": 5,
    "s3_puts_per_event": 4,           # raw + scores + dq + dlq objects per message (upper bound)
    "s3_gets": 0,                     # the consumer never reads S3
    "log_gb": 0.05,
    "kms_requests": 2000,
    "alert_emails": 20,
}


def _plan_counts() -> dict:
    out = {}
    for name in ("plan_summary_mvp_sqs_only.json", "plan_summary_mvp_sqs_only_window.json"):
        path = TF / name
        if path.exists():
            s = json.loads(path.read_text())
            out[name] = {"resources_to_create": s["resources_to_create"], "by_type": s["by_type"]}
    return out


def estimate(snap: dict) -> dict:
    p = {k: v["usd"] for k, v in snap["prices"].items()}
    plans = _plan_counts()
    alarms_idle = plans.get("plan_summary_mvp_sqs_only.json", {}).get("by_type", {}).get("aws_cloudwatch_metric_alarm", 2)
    alarms_window = plans.get("plan_summary_mvp_sqs_only_window.json", {}).get("by_type", {}).get(
        "aws_cloudwatch_metric_alarm", 3)

    idle = {
        "s3 storage (3 buckets)": IDLE["s3_gb"] * p["s3_standard_gb_month"],
        "dynamodb storage (state + ledger)": IDLE["dynamodb_gb"] * p["dynamodb_storage_gb_month"],
        "ecr storage (lambda image)": IDLE["ecr_image_gb"] * IDLE["ecr_images_kept"] * p["ecr_storage_gb_month"],
        "cloudwatch alarms": alarms_window * p["cloudwatch_alarm_month"],    # the larger count, kept all month
        "cloudwatch logs storage": IDLE["log_storage_gb"] * p["cloudwatch_logs_storage_gb_month"],
        "kms requests (aws managed keys)": IDLE["kms_requests"] * p["kms_request"],
        "s3 terraform state storage (versioned)": IDLE["tf_state_gb"] * p["s3_standard_gb_month"],
        "s3 terraform state requests": IDLE["tf_state_runs"] * (IDLE["tf_state_put_class_per_run"] * p["s3_put_request"]
                                                                + IDLE["tf_state_get_per_run"] * p["s3_get_request"]),
        "sqs requests (mapping disabled)": 0.0,
        "lambda (no invocations)": 0.0,
    }
    receives_per_poller_month = HOURS_PER_MONTH * 3600 / POLLING["long_poll_seconds"]
    polling_month = {n: n * receives_per_poller_month * p["sqs_fifo_request"]
                     for n in (POLLING["pollers_assumed"], POLLING["pollers_upper"])}

    w = WINDOW
    window_empty_receives = POLLING["pollers_upper"] * w["hours"] * 3600 / POLLING["long_poll_seconds"]
    window = {
        "sqs fifo requests": (w["events"] * w["sqs_requests_per_event"] + window_empty_receives) * p["sqs_fifo_request"],
        "lambda compute (x86, 1 GB)": (w["lambda_invocations"] * w["lambda_seconds_each"]
                                       + w["lambda_cold_starts"] * w["lambda_init_seconds"]) * w["lambda_gb"]
                                      * p["lambda_gb_second_x86"],
        "lambda requests": w["lambda_invocations"] * p["lambda_request"],
        "dynamodb on-demand requests": w["events"] * (w["ddb_wru_per_event"] * p["dynamodb_wru"]
                                                      + w["ddb_rru_per_event"] * p["dynamodb_rru"]),
        "s3 requests": w["events"] * w["s3_puts_per_event"] * p["s3_put_request"] + w["s3_gets"] * p["s3_get_request"],
        "cloudwatch logs ingest": w["log_gb"] * p["cloudwatch_logs_ingest_gb"],
        "kms requests": w["kms_requests"] * p["kms_request"],
        "sns alert e-mails": w["alert_emails"] * p["sns_email"],
    }
    idle_total = sum(idle.values())
    window_total = sum(window.values())
    month_idle_plus_4_windows = idle_total + 4 * window_total
    worst_polling_left_on = idle_total + polling_month[POLLING["pollers_upper"]] + 4 * window_total
    rnd = lambda d: {k: round(v, 4) for k, v in d.items()}            # noqa: E731
    return {
        "note": ("ESTIMATE from the official AWS Price List (ap-southeast-2, on-demand, USD, excl. tax) and assumed "
                 "usage; Free Tier NOT applied; nothing measured on AWS"),
        "region": REGION,
        "price_publication_dates": snap["publication_dates"],
        "prices_used_usd": {k: {"usd": v["usd"], "unit": v["unit"], "usagetype": v["usagetype"]}
                            for k, v in snap["prices"].items()},
        "assumptions": {"idle": IDLE, "polling": POLLING, "window": WINDOW,
                        "alarms_idle_plan": alarms_idle, "alarms_window_plan": alarms_window},
        "offline_plans": plans,
        "idle_month_lines_usd": rnd(idle),
        "idle_month_usd": round(idle_total, 2),
        "polling_left_enabled_month_usd": {f"{n}_pollers": round(v, 2) for n, v in polling_month.items()},
        "test_window_4h_lines_usd": rnd(window),
        "test_window_4h_usd": round(window_total, 2),
        "month_idle_plus_4_windows_usd": round(month_idle_plus_4_windows, 2),
        "month_worst_case_polling_on_plus_4_windows_usd": round(worst_polling_left_on, 2),
        "ceiling_usd": CEILING_USD,
        "within_ceiling": worst_polling_left_on <= CEILING_USD,
        "windows_affordable_under_ceiling": int((CEILING_USD - idle_total - polling_month[POLLING["pollers_upper"]])
                                                // window_total) if window_total else None,
        "comparison_kinesis_1_shard_month_usd": round(HOURS_PER_MONTH * p["kinesis_shard_hour"], 2),
        "not_strictly_cappable": [
            "SQS requests: every SendMessage/ReceiveMessage/DeleteMessage is billed; volume is set by whoever holds "
            "sqs:SendMessage on the queue, and AWS has no per-queue spend limit",
            "Lambda SQS pollers: while the event source mapping is enabled, Lambda long-polls even an empty queue and "
            "each empty receive is a billed SQS request (poller count is managed by AWS, not configurable in standard mode)",
            "Lambda compute: bounded per hour by the event source mapping's maximum concurrency 2 x 1 GB (about "
            "USD 0.12/hour at the x86 rate), not per month; the function is unreserved (account quota 10 leaves no "
            "room to reserve, since AWS keeps 100 units unreserved)",
            "DynamoDB on-demand: requests and storage scale with traffic; no monthly cap",
            "S3 and CloudWatch Logs: storage and ingest grow with traffic (lifecycle and 14-day log retention bound "
            "storage, not ingest)",
            "ECR storage: up to 5 images kept by the lifecycle policy",
            "Data transfer out of AWS and tax (none expected for this design, but not capped)",
            "AWS Budgets: alerts only, evaluated a few times a day; it never stops resources or spend",
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="download the current ap-southeast-2 price list first")
    a = ap.parse_args()
    snap = refresh() if a.refresh else json.loads(SNAPSHOT.read_text())
    est = estimate(snap)
    ESTIMATE.write_text(json.dumps(est, indent=2) + "\n")
    print(json.dumps({k: est[k] for k in est if k not in ("assumptions", "prices_used_usd", "offline_plans",
                                                          "price_publication_dates")}, indent=2))


if __name__ == "__main__":
    main()
