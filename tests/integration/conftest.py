"""Fixtures for tests against real Redpanda and TimescaleDB (docker compose services or CI containers).

Enabled with AQUAOPS_INTEGRATION=1; credentials come from the environment (.env locally, CI secrets-free
service containers in GitHub Actions). Each test session migrates a fresh, uniquely named database and each
test uses its own topic suffix and consumer group, so runs never see each other's data.
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import replace

import psycopg
import pytest

from aquaops_stream.settings import DbSettings, KafkaSettings

if os.environ.get("AQUAOPS_INTEGRATION") != "1":
    pytest.skip("integration tests need Redpanda + TimescaleDB; set AQUAOPS_INTEGRATION=1", allow_module_level=True)


@pytest.fixture(scope="session")
def dbs():
    from aquaops_stream.storage.migrate import bootstrap_roles, migrate

    owner = DbSettings.from_env("owner")
    name = f"aquaops_it_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(**owner.connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
        c.execute(f'CREATE DATABASE "{name}"')
    o = replace(owner, dbname=name)
    migrate(o)
    bootstrap_roles(o)
    out = {"owner": o, "app": replace(DbSettings.from_env("app"), dbname=name), "reader": replace(DbSettings.from_env("reader"), dbname=name)}
    yield out
    if os.environ.get("AQUAOPS_KEEP_TEST_DB") != "1":
        with psycopg.connect(**owner.connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture()
def ks():
    base = KafkaSettings.from_env()
    sfx = f".it-{uuid.uuid4().hex[:8]}"
    return replace(base, partitions=3, topic_raw=base.topic_raw + sfx, topic_dlq=base.topic_dlq + sfx,
                   topic_alerts=base.topic_alerts + sfx)


@pytest.fixture()
def owner_conn(dbs):
    c = psycopg.connect(**dbs["owner"].connect_kwargs(), autocommit=True)  # type: ignore[arg-type]
    yield c
    c.close()


def wait_for(pred, timeout: float = 60.0, every: float = 0.2) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(every)
    return False
