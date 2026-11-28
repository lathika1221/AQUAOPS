"""AWS-side CDC reconciliation: Aurora rows (RDS Data API) vs lake snapshot rows (Athena). Not executed here."""
from __future__ import annotations

import os
from typing import Any


def reconcile_all() -> list[dict[str, Any]]:  # pragma: no cover - needs AWS
    import awswrangler as wr                   # Athena/S3 reader; installed in the Airflow image for the aws target
    import boto3

    from aquaops_aws.cdc.reconcile import reconcile_table
    from aquaops_aws.cdc.tables import PRIMARY_KEYS
    rds = boto3.client("rds-data")
    arn, secret, db = os.environ["AQUAOPS_AURORA_CLUSTER_ARN"], os.environ["AQUAOPS_AURORA_SECRET_ARN"], os.environ.get("AQUAOPS_AURORA_DATABASE", "aquaops")
    out = []
    for table, pk in PRIMARY_KEYS.items():
        r = rds.execute_statement(resourceArn=arn, secretArn=secret, database=db, sql=f"SELECT * FROM ops.{table}",
                                  formatRecordsAs="JSON")
        import json
        src = json.loads(r["formattedRecords"])
        tgt = wr.athena.read_sql_query(f"SELECT * FROM ops_{table} WHERE NOT _deleted", database=f"aquaops_{os.environ.get('AQUAOPS_ENV', 'dev')}_silver").to_dict("records")
        out.append(reconcile_table(table, src, tgt, pk, list(src[0].keys()) if src else []))
    return out
