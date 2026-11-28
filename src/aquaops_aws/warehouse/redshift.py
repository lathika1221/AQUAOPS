"""Redshift Serverless helpers (Data API). Not executed in this repository (no AWS account)."""
from __future__ import annotations

import time
from typing import Any, Callable


def data_api_executor(client: Any, workgroup: str, database: str, poll_s: float = 0.25) -> Callable[[str], int]:  # pragma: no cover
    def ex(sql: str) -> int:
        sid = client.execute_statement(WorkgroupName=workgroup, Database=database, Sql=sql)["Id"]
        while True:
            d = client.describe_statement(Id=sid)
            if d["Status"] in ("FINISHED", "FAILED", "ABORTED"):
                break
            time.sleep(poll_s)
        if d["Status"] != "FINISHED":
            raise RuntimeError(d.get("Error", d["Status"]))
        return int(d.get("ResultRows", 0))
    return ex
