"""Shared fixtures for the P2 tests.

AWS APIs are emulated with Moto only where Moto implements them (Kinesis, S3, DynamoDB).
Passing tests here show the code is correct against Moto's model of those APIs, NOT that
the services were exercised on AWS. Real-AWS checks live in tests/p2/cloud (opt-in).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from aquaops_aws.objectstore import read_jsonl_gz

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixture_events() -> list[dict]:
    return list(read_jsonl_gz((FIXTURES / "telemetry_events_v1.jsonl.gz").read_bytes()))


@pytest.fixture()
def aws_env(monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")          # Moto-only dummy values, never real credentials
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.delenv("AWS_CA_BUNDLE", raising=False)
    yield os.environ


@pytest.fixture()
def moto_aws(aws_env):
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        yield
