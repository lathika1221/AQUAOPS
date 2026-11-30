"""Runtime settings, read from environment variables (never from committed secrets).

Credentials have no defaults: a missing password raises instead of silently
falling back to a well-known value. Local development values live in
``.env`` (git-ignored), created from ``.env.example`` by ``scripts/demo.sh``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TOPIC_RAW = "aquaops.telemetry.raw.v1"
TOPIC_DLQ = "aquaops.telemetry.dlq.v1"
TOPIC_ALERTS = "aquaops.alerts.v1"

SITES = ("phoenix", "dublin", "chennai")
MODES = ("chiller_tower", "warm_water")
VARIANTS = ("clean", "eval")          # P0 dataset prefixes: clean_* and eval_* (fault-injected)


def env(name: str, default: str | None = None) -> str:
    """Environment variable ``name``; if unset, the contents of the file named by ``<name>_FILE``
    (Docker secrets in the public deployment), else ``default``."""
    v = os.environ.get(name)
    if v is None and os.environ.get(f"{name}_FILE"):
        v = Path(os.environ[f"{name}_FILE"]).read_text().strip()
    if v is None:
        v = default
    if v is None:
        raise RuntimeError(f"environment variable {name} is required (see .env.example)")
    return v


@dataclass(frozen=True)
class KafkaSettings:
    bootstrap: str
    partitions: int
    replication: int
    topic_raw: str = TOPIC_RAW
    topic_dlq: str = TOPIC_DLQ
    topic_alerts: str = TOPIC_ALERTS

    @classmethod
    def from_env(cls) -> "KafkaSettings":
        # AQUAOPS_TOPIC_SUFFIX isolates test runs (e.g. ".it-1234"); production uses the plain names
        sfx = env("AQUAOPS_TOPIC_SUFFIX", "")
        return cls(env("AQUAOPS_KAFKA_BOOTSTRAP", "localhost:19092"), int(env("AQUAOPS_TOPIC_PARTITIONS", "6")),
                   int(env("AQUAOPS_TOPIC_REPLICATION", "1")), TOPIC_RAW + sfx, TOPIC_DLQ + sfx, TOPIC_ALERTS + sfx)


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str

    @classmethod
    def from_env(cls, role: str = "app") -> "DbSettings":
        """role: 'app' (consumer/producer, DML only), 'reader' (dashboard), 'owner' (migrations),
        'public' (public read-only demo dashboard: SELECT on aquaops_public views only)."""
        prefix = {"app": "AQUAOPS_DB_APP", "reader": "AQUAOPS_DB_READER", "owner": "AQUAOPS_DB_OWNER",
                  "public": "AQUAOPS_DB_PUBLIC"}[role]
        return cls(env("AQUAOPS_DB_HOST", "localhost"), int(env("AQUAOPS_DB_PORT", "55432")), env("AQUAOPS_DB_NAME", "aquaops"),
                   env(f"{prefix}_USER"), env(f"{prefix}_PASSWORD"))

    def conninfo(self) -> str:
        # psycopg conninfo; the password is passed as a keyword so it never appears in a logged DSN
        return f"host={self.host} port={self.port} dbname={self.dbname} user={self.user}"

    def connect_kwargs(self) -> dict[str, object]:
        return {"conninfo": self.conninfo(), "password": self.password, "connect_timeout": 5,
                "application_name": "aquaops"}

    def redacted(self) -> str:
        return f"postgresql://{self.user}:***@{self.host}:{self.port}/{self.dbname}"


def public_readonly() -> bool:
    """True in the public demonstration deployment (deploy/p1): read-only dashboard, no review controls."""
    return os.environ.get("AQUAOPS_PUBLIC_READONLY", "") == "1"


def p0_config_path() -> Path:
    return Path(env("AQUAOPS_P0_CONFIG", str(ROOT / "experiments" / "p0.yaml")))


def processed_dir() -> Path:
    return Path(env("AQUAOPS_PROCESSED_DIR", str(ROOT / "data" / "processed")))


def models_dir() -> Path:
    return Path(env("AQUAOPS_MODELS_DIR", str(ROOT / "models")))
