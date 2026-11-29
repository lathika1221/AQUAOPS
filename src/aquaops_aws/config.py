"""Platform settings for one environment (dev, test, ...), read from environment variables.

Resource names follow ``aquaops-<env>-<purpose>`` and are created by Terraform
(``infra/terraform``); the Terraform outputs are exported into these variables by
``scripts/p2_env_from_terraform.sh``. No credentials are read or stored here: boto3
uses its normal credential chain (profile, SSO, instance role).
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class PlatformConfig:
    env: str
    region: str
    lake_root: str                   # s3://aquaops-<env>-lake-<suffix>  or a local directory
    stream_name: str
    state_table: str
    ledger_table: str
    pipeline: str
    glue_database_prefix: str
    aws_endpoint_url: str | None     # only for emulators (Moto server); None means real AWS endpoints

    @classmethod
    def from_env(cls) -> "PlatformConfig":
        e = _env("AQUAOPS_ENV", "dev")
        return cls(
            env=e,
            region=_env("AWS_REGION", _env("AWS_DEFAULT_REGION", "us-east-1")),
            lake_root=_env("AQUAOPS_LAKE_ROOT", f"s3://aquaops-{e}-lake"),
            stream_name=_env("AQUAOPS_KINESIS_STREAM", f"aquaops-{e}-telemetry"),
            state_table=_env("AQUAOPS_STATE_TABLE", f"aquaops-{e}-state"),
            ledger_table=_env("AQUAOPS_LEDGER_TABLE", f"aquaops-{e}-event-ledger"),
            pipeline=_env("AQUAOPS_PIPELINE", "aws-stream-processor-v1"),
            glue_database_prefix=_env("AQUAOPS_GLUE_DB_PREFIX", f"aquaops_{e}"),
            aws_endpoint_url=os.environ.get("AQUAOPS_AWS_ENDPOINT_URL") or None,
        )

    def client(self, service: str):           # pragma: no cover - thin boto3 wrapper
        import boto3
        return boto3.client(service, region_name=self.region, endpoint_url=self.aws_endpoint_url)

    def glue_db(self, zone: str) -> str:
        return f"{self.glue_database_prefix}_{zone}"
