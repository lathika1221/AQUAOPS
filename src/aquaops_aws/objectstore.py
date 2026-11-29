"""Minimal object-store interface: S3 in AWS, a local directory for development.

Only ``put``/``get``/``list`` are needed by the Lambdas and the reconciliation tools.
Spark jobs read and write the lake through Spark's own filesystem layer instead.
"""
from __future__ import annotations

import gzip
import io
import json
from pathlib import Path
from typing import Any, Iterable, Iterator, Protocol


class ObjectStore(Protocol):
    root: str

    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None: ...
    def get(self, key: str) -> bytes: ...
    def list(self, prefix: str) -> list[str]: ...


class S3Store:
    def __init__(self, client: Any, bucket: str, prefix: str = ""):
        self.client, self.bucket, self.prefix = client, bucket, prefix.strip("/")
        self.root = f"s3://{bucket}" + (f"/{self.prefix}" if self.prefix else "")

    def _k(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
        self.client.put_object(Bucket=self.bucket, Key=self._k(key), Body=body, ContentType=content_type)

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()

    def list(self, prefix: str) -> list[str]:
        out: list[str] = []
        kw: dict[str, Any] = {"Bucket": self.bucket, "Prefix": self._k(prefix)}
        while True:
            r = self.client.list_objects_v2(**kw)
            out += [o["Key"][len(self.prefix) + 1:] if self.prefix else o["Key"] for o in r.get("Contents", [])]
            if not r.get("IsTruncated"):
                return sorted(out)
            kw["ContinuationToken"] = r["NextContinuationToken"]


class LocalStore:
    def __init__(self, root: str | Path):
        self.path = Path(root)
        self.root = str(self.path)

    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
        p = self.path / key
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(p)                      # atomic rename: readers never see a partial object

    def get(self, key: str) -> bytes:
        return (self.path / key).read_bytes()

    def list(self, prefix: str) -> list[str]:
        base = self.path / prefix
        if not base.exists():
            return []
        return sorted(str(p.relative_to(self.path)) for p in base.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))


def store_for(root: str, client_factory: Any = None) -> ObjectStore:
    if root.startswith("s3://"):
        bucket, _, prefix = root[5:].partition("/")
        return S3Store(client_factory("s3"), bucket, prefix)
    return LocalStore(root)


def jsonl_gz(rows: Iterable[dict[str, Any]]) -> bytes:
    """Deterministic gzip (mtime=0) of JSON lines, so identical rows give identical bytes."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        for r in rows:
            gz.write(json.dumps(r, separators=(",", ":"), sort_keys=True, default=str).encode() + b"\n")
    return buf.getvalue()


def read_jsonl_gz(body: bytes) -> Iterator[dict[str, Any]]:
    for line in gzip.decompress(body).splitlines():
        if line.strip():
            yield json.loads(line)
