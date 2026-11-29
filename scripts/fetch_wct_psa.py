"""Fetch the PSA wet-cooling-tower pilot-plant dataset from Zenodo and verify it.

Record: https://zenodo.org/records/10806201 (DOI 10.5281/zenodo.10806201, v1.0.0, CC BY 4.0).

What it does, in order:
1. Reads the Zenodo record metadata (API) and checks that the record still lists the
   expected archive with the expected MD5. A mismatch stops the run: no other dataset or
   version is ever substituted.
2. Downloads the archive to a ``.part`` temporary file with a timeout and retries, hashing
   while it streams, and renames it into place only when the MD5 matches.
3. Extracts every member, unchanged, into ``original/`` (path traversal is rejected) and
   writes ``manifest.json`` (SHA-256 and size of each original file) and
   ``provenance.json`` (DOI, version, creators, license, publication, checksum, dates).

It is idempotent: an archive already present with the right MD5 is not downloaded again,
and extraction is skipped when every original file already matches the manifest.

Usage::

    python scripts/fetch_wct_psa.py                 # writes data/raw/external/wct_psa/
    python scripts/fetch_wct_psa.py --dest DIR --force

Only the standard library and ``requests`` are used.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable

RECORD_ID = "10806201"
DOI = "10.5281/zenodo.10806201"
EXPECTED_VERSION = "1.0.0"
ARCHIVE_NAME = "wct_pilot_plant_dataset.zip"
EXPECTED_MD5 = "ac94e0076a9217b58e032a2545bf9fc4"
RECORD_API_URL = f"https://zenodo.org/api/records/{RECORD_ID}"
ARCHIVE_URL = f"https://zenodo.org/records/{RECORD_ID}/files/{ARCHIVE_NAME}?download=1"
PUBLICATION = {
    "citation": "Serrano et al., 'Wet Cooling Tower Performance Prediction in CSP Plants: A Comparison "
    "Between Artificial Neural Networks and Poppe's Model', Energy 303 (2024) 131844",
    "doi": "10.1016/j.energy.2024.131844",
}
DEFAULT_DEST = Path(__file__).resolve().parents[1] / "data" / "raw" / "external" / "wct_psa"
CHUNK = 1 << 16


class FetchError(RuntimeError):
    """Raised when the record, the archive or its checksum is not what was ordered."""


def md5_file(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 - integrity check against the checksum Zenodo publishes
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _default_session() -> Any:
    import requests

    s = requests.Session()
    s.headers["User-Agent"] = "aquaops-dataset-fetch/1.0"
    return s


def with_retries(fn: Callable[[], Any], retries: int, backoff_s: float, what: str,
                 sleep: Callable[[float], None] = time.sleep) -> Any:
    """Call ``fn`` up to ``retries`` times with exponential backoff. FetchError is not retried."""
    last: Exception | None = None
    for i in range(retries):
        try:
            return fn()
        except FetchError:
            raise
        except Exception as e:  # noqa: BLE001 - network errors are retried, then re-raised
            last = e
            if i < retries - 1:
                sleep(backoff_s * 2**i)
    raise FetchError(f"{what} failed after {retries} attempts: {last!r}")


def fetch_record(session: Any, timeout: float, retries: int, backoff_s: float,
                 sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    def go() -> dict[str, Any]:
        r = session.get(RECORD_API_URL, timeout=timeout)
        r.raise_for_status()
        return r.json()

    return with_retries(go, retries, backoff_s, "Zenodo record request", sleep)


def check_record(record: dict[str, Any]) -> dict[str, Any]:
    """Confirm the record is the ordered one and return its archive file entry."""
    if str(record.get("id")) != RECORD_ID:
        raise FetchError(f"record id {record.get('id')!r} != {RECORD_ID}")
    doi = record.get("doi") or record.get("metadata", {}).get("doi")
    if doi and doi.lower() != DOI:
        raise FetchError(f"record DOI {doi!r} != {DOI}")
    version = record.get("metadata", {}).get("version")
    if version != EXPECTED_VERSION:
        raise FetchError(f"record version {version!r} != {EXPECTED_VERSION}")
    files = record.get("files") or []
    entry = next((f for f in files if f.get("key") == ARCHIVE_NAME), None)
    if entry is None:
        raise FetchError(f"{ARCHIVE_NAME} not listed in record; files={[f.get('key') for f in files]}")
    checksum = str(entry.get("checksum", ""))
    if checksum.removeprefix("md5:") != EXPECTED_MD5:
        raise FetchError(f"record lists checksum {checksum!r}, expected md5:{EXPECTED_MD5}")
    return entry


def download_archive(session: Any, url: str, target: Path, expected_md5: str, timeout: float,
                     retries: int, backoff_s: float,
                     sleep: Callable[[float], None] = time.sleep) -> bool:
    """Download ``url`` to ``target`` atomically. Returns False if a verified copy already existed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if md5_file(target) == expected_md5:
            return False
        target.unlink()  # a stale or corrupt copy is replaced, never trusted
    part = target.with_name(target.name + ".part")

    def go() -> None:
        h = hashlib.md5()  # noqa: S324
        try:
            with session.get(url, timeout=timeout, stream=True) as r:
                r.raise_for_status()
                with open(part, "wb") as f:
                    for block in r.iter_content(CHUNK):
                        if block:
                            f.write(block)
                            h.update(block)
            got = h.hexdigest()
            if got != expected_md5:
                raise FetchError(f"downloaded MD5 {got} != expected {expected_md5}")
            os.replace(part, target)
        finally:
            if part.exists():
                part.unlink()

    with_retries(go, retries, backoff_s, f"download of {url}", sleep)
    return True


def _safe_member(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
        raise FetchError(f"unsafe path in archive: {name!r}")
    return p


def extract_archive(archive: Path, out_dir: Path) -> list[dict[str, Any]]:
    """Extract every file member unchanged into ``out_dir``. Returns the manifest entries."""
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            rel = _safe_member(info.filename)
            if info.is_dir():
                continue
            dest = out_dir.joinpath(*rel.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            with z.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.replace(tmp, dest)
            entries.append({
                "path": rel.as_posix(),
                "bytes": dest.stat().st_size,
                "sha256": sha256_file(dest),
                "zip_crc32": f"{info.CRC:08x}",
                "zip_date_time": "%04d-%02d-%02dT%02d:%02d:%02d" % info.date_time,
            })
    return sorted(entries, key=lambda e: e["path"])


def manifest_matches(out_dir: Path, manifest: dict[str, Any]) -> bool:
    for e in manifest.get("files", []):
        p = out_dir.joinpath(*PurePosixPath(e["path"]).parts)
        if not p.is_file() or p.stat().st_size != e["bytes"] or sha256_file(p) != e["sha256"]:
            return False
    return bool(manifest.get("files"))


def provenance_from_record(record: dict[str, Any], entry: dict[str, Any], retrieved_utc: str) -> dict[str, Any]:
    md = record.get("metadata", {})
    return {
        "dataset": md.get("title"),
        "record_url": f"https://zenodo.org/records/{RECORD_ID}",
        "doi": DOI,
        "version": md.get("version"),
        "publication_date": md.get("publication_date"),
        "creators": [{k: c.get(k) for k in ("name", "affiliation", "orcid") if c.get(k)}
                     for c in md.get("creators", [])],
        "license": (md.get("license") or {}).get("id") if isinstance(md.get("license"), dict) else md.get("license"),
        "description_html": md.get("description"),
        "keywords": md.get("keywords"),
        "related_identifiers": md.get("related_identifiers"),
        "accompanying_publication": PUBLICATION,
        "archive": {
            "name": ARCHIVE_NAME,
            "url": ARCHIVE_URL,
            "bytes": entry.get("size"),
            "md5_record": str(entry.get("checksum", "")).removeprefix("md5:"),
            "md5_expected": EXPECTED_MD5,
        },
        "retrieved_utc": retrieved_utc,
        "synthetic": False,
        "note": "Original files in original/ are byte-for-byte copies of the archive members.",
    }


def fetch(dest: Path = DEFAULT_DEST, session: Any | None = None, timeout: float = 60.0, retries: int = 4,
          backoff_s: float = 2.0, force: bool = False, keep_archive: bool = True,
          sleep: Callable[[float], None] = time.sleep,
          now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc)) -> dict[str, Any]:
    """Run the whole acquisition. Returns a short summary dict."""
    dest = Path(dest)
    session = session or _default_session()
    record = fetch_record(session, timeout, retries, backoff_s, sleep)
    entry = check_record(record)

    archive = dest / "archive" / ARCHIVE_NAME
    original = dest / "original"
    manifest_path = dest / "manifest.json"
    if force and archive.exists():
        archive.unlink()
    downloaded = download_archive(session, ARCHIVE_URL, archive, EXPECTED_MD5, timeout, retries, backoff_s, sleep)
    archive_md5 = md5_file(archive)  # re-verified on disk, whether new or cached

    old = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if not force and old.get("archive_md5") == archive_md5 and manifest_matches(original, old):
        extracted = False
        files = old["files"]
    else:
        if original.exists():
            shutil.rmtree(original)
        files = extract_archive(archive, original)
        extracted = True
        manifest_path.write_text(json.dumps({"archive": ARCHIVE_NAME, "archive_md5": archive_md5,
                                             "files": files}, indent=2) + "\n")

    retrieved = now().isoformat(timespec="seconds")
    prov_path = dest / "provenance.json"
    if downloaded or extracted or not prov_path.exists():
        prov = provenance_from_record(record, entry, retrieved)
        prov["archive"]["md5_verified"] = archive_md5
        prov_path.write_text(json.dumps(prov, indent=2, ensure_ascii=False) + "\n")
        (dest / "zenodo_record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    if not keep_archive:
        archive.unlink()
    return {"dest": str(dest), "archive_md5": archive_md5, "downloaded": downloaded,
            "extracted": extracted, "n_files": len(files)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    ap.add_argument("--timeout", type=float, default=60.0, help="seconds per HTTP request")
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--force", action="store_true", help="download and extract again")
    ap.add_argument("--no-keep-archive", action="store_true", help="delete the zip after extraction")
    a = ap.parse_args(argv)
    try:
        s = fetch(a.dest, timeout=a.timeout, retries=a.retries, force=a.force, keep_archive=not a.no_keep_archive)
    except FetchError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print("No substitute dataset is used. Fix access to zenodo.org and run again.", file=sys.stderr)
        return 1
    print(json.dumps(s, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
