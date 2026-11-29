"""P3.1 offline tests: Zenodo fetch utility, NetCDF parser and audit of the PSA tower dataset.

No network access: the fetcher is driven by an in-memory fake HTTP session and a
deterministic fixture archive; parser tests write small NetCDF fixtures to tmp_path.
The real-data tests use the original files committed under data/raw/external/wct_psa.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from external import wct_psa as w
from p3_repro import assert_same_report, compare_report_text

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "external" / "wct_psa"


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


fetch_mod = _load_script("fetch_wct_psa")
audit_mod = _load_script("audit_wct_psa")


# ---------------------------------------------------------------- fetch fixtures
def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(zipfile.ZipInfo(name, date_time=(2024, 6, 26, 11, 57, 34)), data)
    return buf.getvalue()


FIXTURE_ZIP = _zip_bytes({
    "wct_pilot_plant_dataset/README.md": b"# fixture readme\n",
    "wct_pilot_plant_dataset/data/Exp1.nc": b"\x89HDF\r\n\x1a\nfixture",
})
FIXTURE_MD5 = hashlib.md5(FIXTURE_ZIP).hexdigest()  # noqa: S324


def _record(md5: str = FIXTURE_MD5, version: str = "1.0.0") -> dict:
    return {
        "id": int(fetch_mod.RECORD_ID), "doi": fetch_mod.DOI,
        "metadata": {"title": "fixture", "version": version, "publication_date": "2024-06-21",
                     "creators": [{"name": "A"}], "license": {"id": "cc-by-4.0"}},
        "files": [{"key": fetch_mod.ARCHIVE_NAME, "checksum": f"md5:{md5}", "size": len(FIXTURE_ZIP)}],
    }


class FakeResponse:
    def __init__(self, payload=None, body: bytes = b""):
        self.payload, self.body = payload, body

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    """Serves the record JSON and the archive; can fail the first N archive requests."""

    def __init__(self, record=None, body=FIXTURE_ZIP, fail_archive=0):
        self.record = record or _record()
        self.body, self.fail_archive = body, fail_archive
        self.calls: list[tuple[str, float]] = []

    def get(self, url, timeout=None, stream=False):
        self.calls.append((url, timeout))
        if url == fetch_mod.RECORD_API_URL:
            return FakeResponse(payload=self.record)
        if self.fail_archive > 0:
            self.fail_archive -= 1
            raise ConnectionError("simulated network failure")
        return FakeResponse(body=self.body)

    @property
    def archive_calls(self) -> int:
        return sum(1 for u, _ in self.calls if u == fetch_mod.ARCHIVE_URL)


@pytest.fixture()
def fixture_md5(monkeypatch):
    monkeypatch.setattr(fetch_mod, "EXPECTED_MD5", FIXTURE_MD5)
    return FIXTURE_MD5


# ---------------------------------------------------------------- fetch tests
def test_fetch_verifies_extracts_and_records_provenance(tmp_path, fixture_md5):
    s = FakeSession()
    out = fetch_mod.fetch(tmp_path, session=s, timeout=7.0, sleep=lambda _: None)
    assert out["archive_md5"] == fixture_md5 and out["downloaded"] and out["extracted"]
    assert all(t == 7.0 for _, t in s.calls)                      # timeout passed to every request
    readme = tmp_path / "original" / "wct_pilot_plant_dataset" / "README.md"
    assert readme.read_bytes() == b"# fixture readme\n"           # byte-for-byte original
    man = json.loads((tmp_path / "manifest.json").read_text())
    assert {e["path"] for e in man["files"]} == {"wct_pilot_plant_dataset/README.md",
                                                 "wct_pilot_plant_dataset/data/Exp1.nc"}
    assert all(e["sha256"] == hashlib.sha256((tmp_path / "original" / e["path"]).read_bytes()).hexdigest()
               for e in man["files"])
    prov = json.loads((tmp_path / "provenance.json").read_text())
    assert prov["doi"] == "10.5281/zenodo.10806201" and prov["license"] == "cc-by-4.0"
    assert prov["archive"]["md5_verified"] == fixture_md5 and prov["synthetic"] is False
    assert not list(tmp_path.rglob("*.part"))


def test_fetch_is_idempotent(tmp_path, fixture_md5):
    fetch_mod.fetch(tmp_path, session=FakeSession(), sleep=lambda _: None)
    prov_before = (tmp_path / "provenance.json").read_text()
    s2 = FakeSession()
    out = fetch_mod.fetch(tmp_path, session=s2, sleep=lambda _: None)
    assert s2.archive_calls == 0 and not out["downloaded"] and not out["extracted"]
    assert (tmp_path / "provenance.json").read_text() == prov_before


def test_fetch_retries_transient_failures_with_backoff(tmp_path, fixture_md5):
    slept: list[float] = []
    s = FakeSession(fail_archive=2)
    fetch_mod.fetch(tmp_path, session=s, retries=4, backoff_s=1.5, sleep=slept.append)
    assert s.archive_calls == 3 and slept == [1.5, 3.0]


def test_fetch_gives_up_after_retries(tmp_path, fixture_md5):
    with pytest.raises(fetch_mod.FetchError, match="after 2 attempts"):
        fetch_mod.fetch(tmp_path, session=FakeSession(fail_archive=5), retries=2, sleep=lambda _: None)
    assert not (tmp_path / "archive" / fetch_mod.ARCHIVE_NAME).exists()


def test_checksum_mismatch_leaves_no_file_and_is_not_retried(tmp_path, fixture_md5):
    s = FakeSession(body=FIXTURE_ZIP + b"tampered")
    with pytest.raises(fetch_mod.FetchError, match="MD5"):
        fetch_mod.fetch(tmp_path, session=s, retries=4, sleep=lambda _: None)
    assert s.archive_calls == 1
    assert not list((tmp_path / "archive").iterdir())             # neither archive nor .part
    assert not (tmp_path / "original").exists()


@pytest.mark.parametrize("record, msg", [
    (_record(version="2.0.0"), "version"),
    (_record(md5="0" * 32), "checksum"),
    ({**_record(), "files": [{"key": "other.zip", "checksum": "md5:x"}]}, "not listed"),
    ({**_record(), "id": 1}, "record id"),
])
def test_wrong_record_is_refused_before_download(tmp_path, fixture_md5, record, msg):
    s = FakeSession(record=record)
    with pytest.raises(fetch_mod.FetchError, match=msg):
        fetch_mod.fetch(tmp_path, session=s, sleep=lambda _: None)
    assert s.archive_calls == 0


def test_corrupt_cached_archive_is_replaced(tmp_path, fixture_md5):
    cached = tmp_path / "archive" / fetch_mod.ARCHIVE_NAME
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"corrupt")
    s = FakeSession()
    out = fetch_mod.fetch(tmp_path, session=s, sleep=lambda _: None)
    assert out["downloaded"] and s.archive_calls == 1 and fetch_mod.md5_file(cached) == fixture_md5


@pytest.mark.parametrize("name", ["../evil.txt", "/abs.txt", "a/../../b.txt", "C:/x.txt"])
def test_path_traversal_members_are_rejected(tmp_path, name):
    z = tmp_path / "bad.zip"
    z.write_bytes(_zip_bytes({name: b"x"}))
    with pytest.raises(fetch_mod.FetchError, match="unsafe path"):
        fetch_mod.extract_archive(z, tmp_path / "out")


def test_project_constants_match_the_order():
    assert fetch_mod.EXPECTED_MD5 == "ac94e0076a9217b58e032a2545bf9fc4"
    assert fetch_mod.DOI == "10.5281/zenodo.10806201" and fetch_mod.EXPECTED_VERSION == "1.0.0"
    assert fetch_mod.ARCHIVE_NAME == "wct_pilot_plant_dataset.zip"


# ---------------------------------------------------------------- parser fixtures
ATTRS = {
    "Tin": {"units": "degC", "valid_range": [0.0, 100.0]},
    "Tout": {"units": "degC", "valid_range": [0.0, 100.0]},
    "Tamb": {"units": "degC", "valid_range": [-40.0, 60.0]},
    "HR": {"units": "%", "valid_range": [0.0, 98.0]},
    "q": {"units": "m3 h-1", "valid_range": [9.8, 25.0]},
    "w_fan": {"units": "%"},
    "q_w_lost": {"units": "l h-1", "valid_range": [5.0, 2000.0]},
}
ROW_A = dict(Tin=40.0, Tout=32.0, Tamb=25.0, HR=40.0, q=15.0, w_fan=30.0, q_w_lost=180.0)
ROW_B = dict(Tin=38.0, Tout=30.0, Tamb=20.0, HR=50.0, q=12.0, w_fan=25.0, q_w_lost=150.0)
ROW_C = dict(Tin=37.0, Tout=30.0, Tamb=37.0, HR=20.0, q=8.0, w_fan=90.0, q_w_lost=400.0)   # suspicious


def _write_nc(path: Path, rows: list[dict], units_override: dict | None = None) -> None:
    from netCDF4 import Dataset

    with Dataset(path, "w", format="NETCDF4") as d:
        d.createDimension("value", len(rows))
        d.title = "fixture"
        for n in w.FIELDS:
            v = d.createVariable(n, "f4", ("value",))
            a = dict(ATTRS[n])
            if units_override and n in units_override:
                a["units"] = units_override[n]
            for k, val in a.items():
                v.setncattr(k, np.asarray(val, dtype="f8") if k == "valid_range" else val)
            v[:] = np.array([r[n] for r in rows], dtype="f4")


def _fixture_archive(tmp_path: Path, exp1=None, exp2=None, exp3=None, complete=None, **kw) -> Path:
    exp1 = [ROW_A, ROW_B] if exp1 is None else exp1
    exp2 = [ROW_C] if exp2 is None else exp2
    exp3 = [ROW_A] if exp3 is None else exp3
    complete = exp1 + exp2 + exp3 if complete is None else complete
    for name, rows in (("Exp1", exp1), ("Exp2", exp2), ("Exp3", exp3), ("Complete", complete)):
        _write_nc(tmp_path / f"{name}.nc", rows, **kw)
    return tmp_path


# ---------------------------------------------------------------- parser tests
def test_parser_labels_campaigns_and_keeps_values(tmp_path):
    arc = w.load_archive(_fixture_archive(tmp_path))
    obs = w.observations(arc)
    assert obs["campaign"].tolist() == ["Exp1", "Exp1", "Exp2", "Exp3"]
    assert obs["campaign_row"].tolist() == [0, 1, 0, 0]
    assert obs["Tin"].dtype == np.float32 and float(obs.loc[0, "Tin"]) == 40.0
    before = obs[list(w.FIELDS)].copy()
    der = w.derived(obs)
    w.flag_records(obs, der, arc.attrs)
    pd.testing.assert_frame_equal(obs[list(w.FIELDS)], before)    # originals untouched


def test_parser_rejects_unexpected_units(tmp_path):
    with pytest.raises(w.SchemaError, match="units"):
        w.load_archive(_fixture_archive(tmp_path, units_override={"q": "l s-1"}))


def test_parser_rejects_complete_that_is_not_the_concatenation(tmp_path):
    arc = w.load_archive(_fixture_archive(tmp_path, complete=[ROW_A, ROW_B, ROW_C, ROW_B]))
    with pytest.raises(w.SchemaError, match="concatenated"):
        w.observations(arc)


def test_flags_and_counts_on_fixture(tmp_path):
    arc = w.load_archive(_fixture_archive(tmp_path))
    obs = w.observations(arc)
    der = w.derived(obs)
    fl = w.flag_records(obs, der, arc.attrs)
    assert fl["dup_in_other_campaign_file"].tolist() == [True, False, False, True]
    assert fl["tamb_equals_tin"].tolist() == [False, False, True, False]
    assert fl["outside_declared_valid_range"].tolist() == ["", "", "q", ""]
    assert fl["consumption_above_heat_equiv"].tolist() == [False, False, True, False]
    assert len(obs) == 4 and len(fl) == 4                         # nothing dropped
    c = w.reconcile_counts(obs)
    assert c["distinct_rows_complete"] == 3 and c["exact_duplicate_rows_complete"] == 1
    assert c["rows_exp2_plus_exp3"] == 2 and c["exp3_equals_first_rows_of_exp1"]


def test_derived_load_matches_hand_calculation(tmp_path):
    arc = w.load_archive(_fixture_archive(tmp_path))
    der = w.derived(w.observations(arc))
    from physics.properties import water_density_kg_m3

    expected = 15.0 * float(water_density_kg_m3(40.0)) / 3600.0 * 4.186 * 8.0   # ~138.8 kW
    assert der.loc[0, "derived_load_kw"] == pytest.approx(expected, rel=1e-9)
    assert 135 < expected < 142


def test_compatibility_matrix_covers_every_measured_field():
    cm = w.compatibility_matrix()
    measured = cm[cm.kind == "measured field"]
    assert measured["item"].tolist() == list(w.FIELDS)
    classes = {w.DIRECT, w.CONVERSION, w.DERIVABLE, w.NOT_REPRESENTED, w.INSUFFICIENT}
    assert set(measured["mapping_status"]) <= classes
    assert set(cm["mapping_status"]) <= classes | {w.NOT_IN_DATASET}
    assert (cm["rationale"].str.len() > 20).all()


# ---------------------------------------------------------------- real archive (committed, offline)
real = pytest.mark.skipif(not (RAW / "manifest.json").exists(), reason="PSA dataset not fetched")


@real
def test_real_archive_counts_and_schema():
    arc = w.load_archive(RAW / "original" / "wct_pilot_plant_dataset" / "data")
    obs = w.observations(arc)
    c = w.reconcile_counts(obs)
    assert c["rows_per_file"] == {"Exp1": 33, "Exp2": 115, "Exp3": 17, "Complete": 165}
    assert c["rows_exp2_plus_exp3"] == w.PUBLISHED_N_POINTS == 132
    assert c["distinct_rows_complete"] == 147 and c["exp3_equals_first_rows_of_exp1"]
    assert int(obs[list(w.FIELDS)].isna().sum().sum()) == 0


@real
def test_real_manifest_matches_committed_originals():
    man = json.loads((RAW / "manifest.json").read_text())
    assert man["archive_md5"] == "ac94e0076a9217b58e032a2545bf9fc4"
    audit_mod.verify_against_manifest(RAW)                        # raises on any mismatch


@real
def test_audit_is_reproducible(tmp_path):
    audit_mod.build(RAW, tmp_path)
    committed = ROOT / "reports" / "p3"
    for f in sorted(tmp_path.iterdir()):
        assert_same_report(f, committed / f.name)   # numbers: at most one unit in the last written digit


def test_report_comparison_allows_only_a_last_digit_rounding_flip():
    ok = "a,b\n199.963234,7,0.9122\n"
    assert compare_report_text("a,b\n199.963233,7,0.9122\n", ok) == []          # seen on a CI runner
    assert compare_report_text("a,b\n199.963235,7,0.9122\n", ok) == []
    assert compare_report_text("a,b\n199.963232,7,0.9122\n", ok)                # two units: real change
    assert compare_report_text("a,b\n199.963234,8,0.9122\n", ok)                # integers are exact
    assert compare_report_text("a,b\n199.96323,7,0.9122\n", ok)                 # precision changed
    assert compare_report_text("a,c\n199.963234,7,0.9122\n", ok)                # text changed
    assert compare_report_text("a,b\n199.963234,7,0.9122,1\n", ok)              # value added
    assert compare_report_text("x 1.25e-03 y", "x 1.26e-03 y") == []
    assert compare_report_text("x 1.27e-03 y", "x 1.25e-03 y")
