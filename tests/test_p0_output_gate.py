"""Tests for the P0 reproducibility gate (scripts/p0_output_gate.py).

Each test builds a small expected tree and an actual tree from a miniature contract that
uses every rule of the real contract, changes one thing, and checks the gate's verdict.
The real contract is checked against the committed files as well.
"""
from __future__ import annotations

import copy
import csv
import io
import gzip
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("p0_output_gate", ROOT / "scripts" / "p0_output_gate.py")
gate = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["p0_output_gate"] = gate  # dataclasses look the module up by name
_spec.loader.exec_module(gate)

COMMIT_A, COMMIT_B = "a" * 40, "b" * 40
CSV = b"site,mode,detector,threshold,detected\nphoenix,chiller_tower,physics_residual,0.123456789,True\ndublin,warm_water,static_threshold,2.5,False\n"
META = {"config": "experiments/p0.yaml", "git_commit": COMMIT_A, "quick": False, "seed": 20261130,
        "runtime_s": 412.0, "python": "3.13.18", "weather": {"phoenix": {"model": "era5"}}}
RESULTS = ("# AQUAOPS P0 results\n\n* Git commit: `{c}`; seed 20261130; quick mode: False; runtime {r} s.\n"
           "* MDL phoenix 12.5 L/h.\n")
GZ_HEADER = ["site", "leak_lph", "detected"]

CONTRACT = {
    "output_layout": {"scan_roots": ["reports", "data/processed"], "allowed_subdirs": ["reports/figures"],
                      "excluded_dirs": {"reports/p1": "", "reports/p2": "", "reports/p3": ""}},
    "outputs": {
        "csv_strict": ["reports/table.csv", "data/processed/events.csv"],
        "bytes_strict": ["reports/figures/plot.png"],
        "json_volatile_keys": {"reports/run_metadata.json": {
            "git_commit": {"pattern": "^([0-9a-f]{40}|unknown)$"},
            "runtime_s": {"pattern": "^[0-9]+(\\.[0-9]+)?$"}}},
        "text_volatile_patterns": {"reports/RESULTS.md": [
            {"name": "git_commit", "regex": "Git commit: `([0-9a-f]{40}|unknown)`", "metadata_key": "git_commit"},
            {"name": "runtime_s", "regex": "runtime ([0-9]+(?:\\.[0-9]+)?) s\\.", "metadata_key": "runtime_s"}]},
        "uncommitted_csv_gz": {"reports/episodes.csv.gz": {"header": GZ_HEADER, "rows": 2}},
        "png_render_sensitive": ["reports/figures/real.png"],
    },
    "baseline_environment": {"numpy_simd_includes": ["X86_V4"], "blas_architecture": "SkylakeX",
                             "matplotlib_rc_non_default": {"font.family": ["Inter"]}},
    "cpu_sensitive_columns": {"reports/table.csv": {"columns": ["threshold"], "max_rel": 1e-11}},
}
BASELINE_ENV = {"numpy_simd": ["X86_V3", "X86_V4"], "blas_architectures": ["SkylakeX"],
                "matplotlib_rc_non_default": {"font.family": ["Inter"]}}
AVX2_ENV = dict(BASELINE_ENV, numpy_simd=["X86_V3"])              # e.g. AMD EPYC 7763 runner
ZEN_BLAS_ENV = dict(BASELINE_ENV, blas_architectures=["Zen"])
DEFAULT_RC_ENV = dict(BASELINE_ENV, matplotlib_rc_non_default={})  # GitHub runner, no system matplotlibrc


def _write_tree(root: Path, *, commit: str = COMMIT_A, runtime: float = 412.0, committed: bool = True) -> Path:
    (root / "reports" / "figures").mkdir(parents=True)
    (root / "data" / "processed").mkdir(parents=True)
    (root / "reports" / "table.csv").write_bytes(CSV)
    (root / "data" / "processed" / "events.csv").write_bytes(CSV)
    (root / "data" / "processed" / ".gitkeep").write_bytes(b"")
    (root / "reports" / "figures" / "plot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-image")
    (root / "reports" / "figures" / "real.png").write_bytes(_png())
    meta = dict(META, git_commit=commit, runtime_s=runtime)
    (root / "reports" / "run_metadata.json").write_text(json.dumps(meta, indent=2))
    (root / "reports" / "RESULTS.md").write_text(RESULTS.format(c=commit, r=runtime))
    if not committed:  # only a run produces the gitignored outputs
        body = "site,leak_lph,detected\nphoenix,0,False\nphoenix,10,True\n"
        (root / "reports" / "episodes.csv.gz").write_bytes(gzip.compress(body.encode()))
    return root


@pytest.fixture()
def trees(tmp_path: Path) -> tuple[Path, Path]:
    return _write_tree(tmp_path / "expected"), _write_tree(tmp_path / "actual", committed=False)


def _run(expected: Path, actual: Path, contract: dict | None = None, run_env: dict | None = None) -> dict:
    return gate.summarise(gate.compare_trees(expected, actual, contract or CONTRACT, run_env))


def _status(summary: dict, path: str) -> str:
    return next(r["status"] for r in summary["results"] if r["path"] == path)


def _details(summary: dict, path: str) -> str:
    return " ".join(next(r["details"] for r in summary["results"] if r["path"] == path))


# 1. identical outputs pass ---------------------------------------------------------------
def test_identical_outputs_pass(trees):
    s = _run(*trees)
    assert s["passed"], gate.render_markdown(s)
    assert s["n_csv_tables_identical"] == s["n_csv_tables_expected"] == 2
    assert _status(s, "reports/episodes.csv.gz") == "checked"
    assert _status(s, "reports/run_metadata.json") == "identical"


def test_cli_exit_codes_and_summary_files(trees, tmp_path):
    exp, act = trees
    cfile = tmp_path / "contract.json"
    cfile.write_text(json.dumps(CONTRACT))
    args = ["compare", "--expected", str(exp), "--actual", str(act), "--contract", str(cfile),
            "--summary-json", str(tmp_path / "s.json"), "--summary-md", str(tmp_path / "s.md")]
    assert gate.main(args) == 0
    assert json.loads((tmp_path / "s.json").read_text())["passed"] is True
    assert "**Result: PASS (strict)**" in (tmp_path / "s.md").read_text()
    (act / "reports" / "table.csv").write_bytes(CSV.replace(b"2.5", b"2.6"))
    assert gate.main(args) == 1
    assert "**Result: FAIL**" in (tmp_path / "s.md").read_text()


# 2. changed numeric values fail ----------------------------------------------------------
@pytest.mark.parametrize("old,new", [(b"0.123456789", b"0.123456788"),   # last digit only
                                     (b"2.5", b"2.50"),                    # same value, different text
                                     (b"2.5", b"")])                       # value became missing
def test_changed_numeric_value_fails(trees, old, new):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(CSV.replace(old, new))
    s = _run(exp, act)
    assert not s["passed"]
    assert _status(s, "reports/table.csv") == "different"
    assert "numeric: column 'threshold'" in _details(s, "reports/table.csv")


def test_numeric_diff_reports_magnitude(trees):
    exp, act = trees
    (act / "data" / "processed" / "events.csv").write_bytes(CSV.replace(b"2.5", b"2.75"))
    d = _details(_run(exp, act), "data/processed/events.csv")
    assert "max_abs=0.25" in d and "max_rel=0.1" in d


# 3. changed text or schema fails -------------------------------------------------------
def test_changed_text_field_fails(trees):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(CSV.replace(b"static_threshold", b"static_thresh"))
    s = _run(exp, act)
    assert not s["passed"] and "text: column 'detector'" in _details(s, "reports/table.csv")


def test_boolean_text_change_fails(trees):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(CSV.replace(b"True", b"False"))
    assert not _run(exp, act)["passed"]


@pytest.mark.parametrize("mutate,needle", [
    (lambda b: b.replace(b"site,mode", b"mode,site", 1).replace(b"phoenix,chiller_tower", b"chiller_tower,phoenix")
     .replace(b"dublin,warm_water", b"warm_water,dublin"), "column order differs"),
    (lambda b: b.replace(b",detected\n", b"\n", 1).replace(b",True\n", b"\n").replace(b",False\n", b"\n"), "columns missing ['detected']"),
    (lambda b: b.replace(b",detected\n", b",detected,extra\n", 1).replace(b"True\n", b"True,1\n").replace(b"False\n", b"False,2\n"),
     "columns added ['extra']"),
    (lambda b: b + b"chennai,warm_water,static_threshold,1.0,True\n", "row count: 3 != expected 2"),
    (lambda b: b.rsplit(b"\n", 2)[0] + b"\n", "row count: 1 != expected 2"),
    (lambda b: b.replace(b"0.123456789", b"n/a"), "type text != expected numeric"),
    (lambda b: b.replace(b"\n", b"\r\n"), "formatting"),
])
def test_schema_and_shape_changes_fail(trees, mutate, needle):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(mutate(CSV))
    s = _run(exp, act)
    assert not s["passed"]
    assert needle in _details(s, "reports/table.csv"), _details(s, "reports/table.csv")


def test_changed_figure_bytes_fail(trees):
    exp, act = trees
    (act / "reports" / "figures" / "plot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-imagf")
    s = _run(exp, act)
    assert _status(s, "reports/figures/plot.png") == "different" and not s["passed"]


def test_results_md_non_volatile_change_fails(trees):
    exp, act = trees
    p = act / "reports" / "RESULTS.md"
    p.write_text(p.read_text().replace("12.5 L/h", "12.6 L/h"))
    s = _run(exp, act)
    assert _status(s, "reports/RESULTS.md") == "different"
    assert "12.6 L/h" in _details(s, "reports/RESULTS.md")


def test_metadata_non_volatile_change_fails(trees):
    exp, act = trees
    p = act / "reports" / "run_metadata.json"
    meta = json.loads(p.read_text())
    meta["quick"] = True
    p.write_text(json.dumps(meta, indent=2))
    s = _run(exp, act)
    assert _status(s, "reports/run_metadata.json") == "different"
    assert "key 'quick'" in _details(s, "reports/run_metadata.json")


# 4. missing and unexpected outputs fail ------------------------------------------------
def test_deleted_committed_output_fails(trees):
    exp, act = trees
    (act / "reports" / "table.csv").unlink()
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/table.csv") == "deleted"


def test_missing_uncommitted_output_fails(trees):
    exp, act = trees
    (act / "reports" / "episodes.csv.gz").unlink()
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/episodes.csv.gz") == "missing"


def test_missing_baseline_fails(trees):
    exp, act = trees
    (exp / "data" / "processed" / "events.csv").unlink()
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "data/processed/events.csv") == "missing"


def test_unexpected_output_fails(trees):
    exp, act = trees
    (act / "reports" / "new_table.csv").write_bytes(CSV)
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/new_table.csv") == "unexpected"


def test_unclassified_committed_file_fails(trees):
    exp, act = trees
    (exp / "reports" / "old_table.csv").write_bytes(CSV)
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/old_table.csv") == "unclassified"


@pytest.mark.parametrize("body,needle", [(b"site,leak_lph,detected\nphoenix,0,False\n", "row count 1 != expected 2"),
                                         (b"site,leak,detected\nphoenix,0,False\nphoenix,1,True\n", "header")])
def test_uncommitted_output_structure_checked(trees, body, needle):
    exp, act = trees
    (act / "reports" / "episodes.csv.gz").write_bytes(gzip.compress(body))
    s = _run(exp, act)
    assert not s["passed"] and needle in _details(s, "reports/episodes.csv.gz")


def test_uncommitted_output_not_gzip_fails(trees):
    exp, act = trees
    (act / "reports" / "episodes.csv.gz").write_bytes(b"plain text")
    assert not _run(exp, act)["passed"]


# 5. volatile metadata handled only per its documented rule ------------------------------
def test_volatile_commit_and_runtime_are_masked(tmp_path):
    exp = _write_tree(tmp_path / "e", commit=COMMIT_A, runtime=412.0)
    act = _write_tree(tmp_path / "a", commit=COMMIT_B, runtime=398.7, committed=False)
    s = _run(exp, act)
    assert s["passed"], gate.render_markdown(s)
    assert _status(s, "reports/run_metadata.json") == "match_with_volatile"
    assert _status(s, "reports/RESULTS.md") == "match_with_volatile"


def test_volatile_value_with_wrong_form_fails(tmp_path):
    exp = _write_tree(tmp_path / "e")
    act = _write_tree(tmp_path / "a", commit="not-a-commit", committed=False)
    s = _run(exp, act)
    assert _status(s, "reports/run_metadata.json") == "different"
    assert not s["passed"]


def test_volatile_key_removed_fails(trees):
    exp, act = trees
    p = act / "reports" / "run_metadata.json"
    meta = json.loads(p.read_text())
    del meta["runtime_s"]
    p.write_text(json.dumps(meta, indent=2))
    assert "volatile key 'runtime_s' missing from actual" in _details(_run(exp, act), "reports/run_metadata.json")


def test_non_listed_metadata_is_not_volatile(trees):
    """Only keys listed in the contract are masked (python is not listed in this test contract)."""
    exp, act = trees
    p = act / "reports" / "run_metadata.json"
    meta = json.loads(p.read_text())
    meta["python"] = "3.12.12"
    p.write_text(json.dumps(meta, indent=2))
    assert _status(_run(exp, act), "reports/run_metadata.json") == "different"


def test_results_md_volatile_must_agree_with_metadata(tmp_path):
    exp = _write_tree(tmp_path / "e")
    act = _write_tree(tmp_path / "a", runtime=398.7, committed=False)
    p = act / "reports" / "RESULTS.md"
    p.write_text(p.read_text().replace("runtime 398.7 s.", "runtime 1.0 s."))
    s = _run(exp, act)
    assert _status(s, "reports/RESULTS.md") == "different"
    assert "does not equal run_metadata.json runtime_s" in _details(s, "reports/RESULTS.md")


def test_results_md_volatile_pattern_must_match_once(trees):
    exp, act = trees
    p = act / "reports" / "RESULTS.md"
    p.write_text(p.read_text() + f"* Git commit: `{COMMIT_A}`; again\n")
    assert "matched 2 times in actual" in _details(_run(exp, act), "reports/RESULTS.md")


def test_volatile_rule_does_not_apply_to_csv(trees):
    """A commit hash appearing in a strict CSV is still compared strictly."""
    exp, act = trees
    (exp / "reports" / "table.csv").write_bytes(CSV.replace(b"2.5", COMMIT_A.encode()))
    (act / "reports" / "table.csv").write_bytes(CSV.replace(b"2.5", COMMIT_B.encode()))
    assert not _run(exp, act)["passed"]


# real contract ---------------------------------------------------------------------------
def test_real_contract_covers_every_committed_p0_output():
    contract = gate.load_contract()
    rules = gate.contract_paths(contract)
    files, dirs = gate.scan(ROOT, contract)
    assert not dirs, f"unexpected directories in the committed tree: {dirs}"
    committed = files - {p for p, r in rules.items() if r == "uncommitted_csv_gz"}
    tracked = {p for p, r in rules.items() if r != "uncommitted_csv_gz"}
    assert tracked <= committed, f"contract lists files that are not committed: {sorted(tracked - committed)}"
    assert len(contract["outputs"]["csv_strict"]) == 18
    assert len(contract["outputs"]["png_render_sensitive"]) == 5
    # numpy/pandas are pinned by the workflow and stay strict; only these three are volatile
    assert set(contract["outputs"]["json_volatile_keys"]["reports/run_metadata.json"]) == {"git_commit", "runtime_s", "python"}


def test_real_contract_passes_committed_tree_against_itself(tmp_path):
    """The committed files compared with themselves pass every committed-output rule."""
    contract = gate.load_contract()
    rules = gate.contract_paths(contract)
    act = tmp_path / "actual"
    for p, rule in rules.items():
        if rule != "uncommitted_csv_gz":
            (act / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / p, act / p)
    c = copy.deepcopy(contract)
    c["outputs"]["uncommitted_csv_gz"] = {}
    s = gate.summarise(gate.compare_trees(ROOT, act, c))
    failing = [r for r in s["results"] if r["status"] not in ("identical", "match_with_volatile")
               and not (r["status"] == "unexpected" or r["status"] == "unclassified")]
    assert not failing, failing


def _png(pixels: dict | None = None, compress_level: int = 6) -> bytes:
    import io as _io
    from PIL import Image
    im = Image.new("RGBA", (20, 10), (255, 255, 255, 255))
    for xy, val in (pixels or {}).items():
        im.putpixel(xy, val)
    buf = _io.BytesIO()
    im.save(buf, format="PNG", compress_level=compress_level)
    return buf.getvalue()


def test_figure_pixel_change_fails_with_location(trees):
    exp, act = trees
    (exp / "reports" / "figures" / "plot.png").write_bytes(_png())
    (act / "reports" / "figures" / "plot.png").write_bytes(_png({(7, 3): (250, 255, 255, 255)}))
    s = _run(exp, act)
    assert not s["passed"]
    assert "1 of 200 pixels differ, bounding box (left, top, right, bottom) (7, 3, 8, 4)" in _details(s, "reports/figures/plot.png")


def test_figure_reencoded_with_same_pixels_still_fails(trees):
    """Diagnostics say the pixels match, but bytes_strict is still strict."""
    exp, act = trees
    (exp / "reports" / "figures" / "plot.png").write_bytes(_png(compress_level=1))
    (act / "reports" / "figures" / "plot.png").write_bytes(_png(compress_level=9))
    s = _run(exp, act)
    assert not s["passed"]
    assert "decoded pixels identical" in _details(s, "reports/figures/plot.png")


# 6. platform contract: applies only outside the documented baseline environment ------------
def _bump(csv_bytes: bytes, rel: float) -> bytes:
    return csv_bytes.replace(b"0.123456789", repr(0.123456789 * (1 + rel)).encode())


def test_cpu_column_difference_fails_in_baseline_environment(trees):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(_bump(CSV, 3e-15))
    for env in (None, BASELINE_ENV, DEFAULT_RC_ENV):   # unknown env, baseline, render-only difference
        s = _run(exp, act, run_env=env)
        assert not s["passed"] and _status(s, "reports/table.csv") == "different", env


@pytest.mark.parametrize("env", [AVX2_ENV, ZEN_BLAS_ENV])
def test_cpu_column_last_bits_pass_on_other_cpu(trees, env):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(_bump(CSV, 3e-15))
    s = _run(exp, act, run_env=env)
    assert s["passed"], gate.render_markdown(s)
    assert _status(s, "reports/table.csv") == "within_cpu_contract"
    assert "within CPU contract" in _details(s, "reports/table.csv")


@pytest.mark.parametrize("mutate", [
    lambda b: _bump(b, 1e-9),                                        # beyond max_rel
    lambda b: _bump(b, 3e-15).replace(b"phoenix", b"Phoenix"),       # plus a text change
    lambda b: b.replace(b"True", b"False"),                          # non-listed column
    lambda b: b.replace(b"0.123456789", b""),                        # value went missing
    lambda b: b.replace(b"0.123456789", b"nan"),
])
def test_cpu_contract_never_covers_real_changes(trees, mutate):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(mutate(CSV))
    assert not _run(exp, act, run_env=AVX2_ENV)["passed"]


def test_cpu_contract_does_not_cover_other_files(trees):
    exp, act = trees
    (act / "data" / "processed" / "events.csv").write_bytes(_bump(CSV, 3e-15))
    s = _run(exp, act, run_env=AVX2_ENV)
    assert not s["passed"] and _status(s, "data/processed/events.csv") == "different"


def test_cpu_contract_does_not_cover_integer_cells(trees):
    exp, act = trees
    base = CSV.replace(b"0.123456789", b"100000000000000")
    (exp / "reports" / "table.csv").write_bytes(base)
    (act / "reports" / "table.csv").write_bytes(base.replace(b"100000000000000", b"100000000000001"))
    assert not _run(exp, act, run_env=AVX2_ENV)["passed"]


def test_figure_strict_in_baseline_environment(trees):
    exp, act = trees
    (act / "reports" / "figures" / "real.png").write_bytes(_png({(1, 1): (0, 0, 0, 255)}))
    for env in (None, BASELINE_ENV):
        s = _run(exp, act, run_env=env)
        assert _status(s, "reports/figures/real.png") == "different" and not s["passed"]


@pytest.mark.parametrize("env", [DEFAULT_RC_ENV, AVX2_ENV])
def test_figure_structure_only_outside_baseline_environment(trees, env):
    exp, act = trees
    (act / "reports" / "figures" / "real.png").write_bytes(_png({(1, 1): (0, 0, 0, 255)}))
    s = _run(exp, act, run_env=env)
    assert s["passed"] and _status(s, "reports/figures/real.png") == "structure_only"
    d = _details(s, "reports/figures/real.png")
    assert "pixels not compared" in d and "1 of 200 pixels differ" in d
    assert "PASS under the documented platform contract" in gate.render_markdown(s)


@pytest.mark.parametrize("data", [b"\x89PNG\r\n\x1a\nfake", b"not a png at all"])
def test_figure_structure_must_still_match(trees, data):
    exp, act = trees
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (21, 10)).save(buf, format="PNG")             # different width
    for bad in (buf.getvalue(), data):
        (act / "reports" / "figures" / "real.png").write_bytes(bad)
        assert not _run(exp, act, run_env=DEFAULT_RC_ENV)["passed"]


def test_environment_differences():
    base = CONTRACT["baseline_environment"]
    none = gate.environment_differences(None, base)
    assert none["compute"] == [] and none["render"] == [] and none["unknown"]
    assert gate.environment_differences(BASELINE_ENV, base) == {"compute": [], "render": [], "unknown": []}
    d = gate.environment_differences({"numpy_simd": ["X86_V3"], "blas_architectures": ["Haswell"],
                                      "matplotlib_rc_non_default": {}}, base)
    assert len(d["compute"]) == 2 and len(d["render"]) == 1 and d["unknown"] == []


# A. fail-closed environment detection ----------------------------------------------------
INCOMPLETE_ENVS = {
    "empty": {},
    "simd_missing": {k: v for k, v in AVX2_ENV.items() if k != "numpy_simd"},
    "simd_empty": dict(AVX2_ENV, numpy_simd=[]),
    "simd_malformed": dict(AVX2_ENV, numpy_simd="X86_V3"),
    "blas_missing": {k: v for k, v in AVX2_ENV.items() if k != "blas_architectures"},
    "blas_empty": dict(AVX2_ENV, blas_architectures=[]),
    "blas_none": dict(AVX2_ENV, blas_architectures=["None"]),
    "rc_missing_render": {k: v for k, v in DEFAULT_RC_ENV.items() if k != "matplotlib_rc_non_default"},
    "rc_malformed_render": dict(DEFAULT_RC_ENV, matplotlib_rc_non_default=None),
    "detection_error_only": {"detection_errors": ["numpy SIMD: ImportError: boom"]},
}


@pytest.mark.parametrize("name", sorted(INCOMPLETE_ENVS))
def test_incomplete_environment_never_relaxes_cpu_contract(trees, name):
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(_bump(CSV, 3e-15))
    env = INCOMPLETE_ENVS[name]
    s = _run(exp, act, run_env=env)
    assert not s["passed"] and _status(s, "reports/table.csv") == "different", name
    if name != "rc_missing_render" and name != "rc_malformed_render":
        assert gate.environment_differences(env, CONTRACT["baseline_environment"])["unknown"], name


@pytest.mark.parametrize("name", sorted(INCOMPLETE_ENVS))
def test_incomplete_environment_never_relaxes_figures(trees, name):
    exp, act = trees
    (act / "reports" / "figures" / "real.png").write_bytes(_png({(1, 1): (0, 0, 0, 255)}))
    s = _run(exp, act, run_env=INCOMPLETE_ENVS[name])
    assert not s["passed"] and _status(s, "reports/figures/real.png") == "different", name


def test_partial_detection_with_known_difference_still_strict_for_unknown_part(trees):
    """SIMD positively AVX2 but BLAS unknown: the CPU contract needs both, so it stays off."""
    exp, act = trees
    (act / "reports" / "table.csv").write_bytes(_bump(CSV, 3e-15))
    env = {"numpy_simd": ["X86_V3"], "matplotlib_rc_non_default": {"font.family": ["Inter"]},
           "detection_errors": ["BLAS: ModuleNotFoundError: No module named 'threadpoolctl'"]}
    assert not _run(exp, act, run_env=env)["passed"]


@pytest.mark.parametrize("blocked", ["numpy._core._multiarray_umath", "threadpoolctl", "matplotlib"])
def test_detect_run_environment_records_import_errors(monkeypatch, blocked):
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == blocked or name.startswith(blocked + "."):
            raise ImportError(f"blocked {name}")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    env = gate.detect_run_environment()
    assert env.get("detection_errors"), env
    key = {"numpy._core._multiarray_umath": "numpy_simd", "threadpoolctl": "blas_architectures",
           "matplotlib": "matplotlib_rc_non_default"}[blocked]
    assert key not in env
    d = gate.environment_differences(env, CONTRACT["baseline_environment"])
    assert d["unknown"]
    if blocked != "matplotlib":
        assert d["compute"] == [] and d["render"] == []


def test_markdown_reports_unknown_environment(trees, tmp_path):
    exp, act = trees
    s = _run(exp, act, run_env={})
    s["environment_differences"] = gate.environment_differences({}, CONTRACT["baseline_environment"])
    md = gate.render_markdown(s)
    assert "PASS (strict)" in md and "(unknown)" in md


# B. PNG integrity --------------------------------------------------------------------------
def _corruptions(good: bytes) -> dict[str, bytes]:
    import struct
    import zlib
    idat = good.index(b"IDAT")
    iend = good.index(b"IEND")
    flipped = bytearray(good)
    flipped[idat + 10] ^= 0xFF                                  # a byte inside IDAT: CRC no longer matches
    # rebuild a PNG whose chunks are valid but whose image data is too short (CRC recomputed)
    import binascii
    (n,) = struct.unpack(">I", good[idat - 4:idat])
    raw = zlib.decompress(good[idat + 4:idat + 4 + n])
    short = zlib.compress(raw[: len(raw) // 2])
    short_chunk = struct.pack(">I", len(short)) + b"IDAT" + short + struct.pack(">I", binascii.crc32(b"IDAT" + short) & 0xFFFFFFFF)
    short_png = good[: idat - 4] + short_chunk + good[iend - 4:]
    cut = good[idat + 4:idat + 4 + n][: n - 6]                   # deflate stream cut short, CRC recomputed
    cut_chunk = struct.pack(">I", len(cut)) + b"IDAT" + cut + struct.pack(">I", binascii.crc32(b"IDAT" + cut) & 0xFFFFFFFF)
    cut_png = good[: idat - 4] + cut_chunk + good[iend - 4:]
    crcflip = bytearray(good)
    crcflip[8 + 8 + 13] ^= 0x01                                   # IHDR's CRC field only; data still decodes
    noadler = good[idat + 4:idat + 4 + n][:-4]                    # complete pixels, zlib trailer missing
    noadler_chunk = (struct.pack(">I", len(noadler)) + b"IDAT" + noadler
                     + struct.pack(">I", binascii.crc32(b"IDAT" + noadler) & 0xFFFFFFFF))
    return {
        "crc_field_flipped": bytes(crcflip),
        "zlib_trailer_missing": good[: idat - 4] + noadler_chunk + good[iend - 4:],
        "truncated_half": good[: len(good) // 2],
        "truncated_before_iend": good[: iend - 4],
        "missing_last_byte": good[:-1],
        "crc_mismatch": bytes(flipped),
        "too_few_rows": short_png,
        "deflate_cut": cut_png,
        "trailing_garbage": good + b"junk",
        "bad_signature": b"\x89PNX" + good[5:],
        "empty": b"",
    }


@pytest.mark.parametrize("kind", sorted(_corruptions(_png()).keys()))
@pytest.mark.parametrize("env", [None, BASELINE_ENV, DEFAULT_RC_ENV, AVX2_ENV], ids=["unknown", "baseline", "render", "avx2"])
def test_corrupt_or_truncated_figure_always_fails(trees, kind, env):
    exp, act = trees
    (act / "reports" / "figures" / "real.png").write_bytes(_corruptions(_png())[kind])
    s = _run(exp, act, run_env=env)
    assert not s["passed"] and _status(s, "reports/figures/real.png") == "different", (kind, env)
    assert "not a valid PNG" in _details(s, "reports/figures/real.png")


def test_corrupt_committed_figure_fails(trees):
    exp, act = trees
    (exp / "reports" / "figures" / "real.png").write_bytes(_png()[:-3])
    s = _run(exp, act, run_env=DEFAULT_RC_ENV)
    assert not s["passed"] and "committed figure is not a valid PNG" in _details(s, "reports/figures/real.png")


def test_png_validate_accepts_real_figures():
    for f in sorted((ROOT / "reports" / "figures").glob("*.png")):
        ihdr, other = gate.png_validate(f.read_bytes())
        assert len(ihdr) == 13 and any(t == b"tEXt" for t, _ in other), f


# C. output discovery -----------------------------------------------------------------------
@pytest.mark.parametrize("rel", ["reports/extra/hidden.csv", "reports/figures/sub/plot.png", "data/processed/x/y/z.csv",
                                 "reports/p4/new.csv", "reports/figures/extra.png", "data/processed/.hidden.csv"])
def test_nested_or_hidden_unexpected_files_fail(trees, rel):
    exp, act = trees
    (act / rel).parent.mkdir(parents=True, exist_ok=True)
    (act / rel).write_bytes(CSV)
    s = _run(exp, act)
    assert not s["passed"]
    assert _status(s, rel) == "unexpected"


@pytest.mark.parametrize("rel", ["reports/extra", "data/processed/empty/deeper"])
def test_unexpected_empty_directory_fails(trees, rel):
    exp, act = trees
    (act / rel).mkdir(parents=True)
    s = _run(exp, act)
    assert not s["passed"]
    assert any(r["status"] == "unexpected" and r["path"].startswith(rel.split("/")[0]) and r["path"].endswith("/")
               for r in s["results"])


def test_gitkeep_in_unexpected_directory_still_flags_directory(trees):
    exp, act = trees
    (act / "reports" / "sneaky").mkdir()
    (act / "reports" / "sneaky" / ".gitkeep").write_bytes(b"")
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/sneaky/") == "unexpected"


def test_symlink_counts_as_unexpected(trees):
    exp, act = trees
    (act / "reports" / "link.csv").symlink_to(act / "reports" / "table.csv")
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/link.csv") == "unexpected"


def test_legitimate_p1_p3_report_directories_are_excluded(trees):
    exp, act = trees
    for root in (exp, act):
        for d in ("p1", "p2/terraform/nested", "p3"):
            (root / "reports" / d).mkdir(parents=True, exist_ok=True)
            (root / "reports" / d / "report.csv").write_bytes(CSV)
    (act / "reports" / "p2" / "terraform" / "nested" / "only_in_actual.json").write_text("{}")
    s = _run(exp, act)
    assert s["passed"], gate.render_markdown(s)
    assert not any(r["path"].startswith("reports/p") for r in s["results"])


def test_excluded_dir_prefix_does_not_hide_lookalikes(trees):
    exp, act = trees
    (act / "reports" / "p1_extra").mkdir()
    (act / "reports" / "p1_extra" / "x.csv").write_bytes(CSV)
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/p1_extra/x.csv") == "unexpected"


def test_unclassified_committed_nested_file_fails(trees):
    exp, act = trees
    (exp / "reports" / "old").mkdir()
    (exp / "reports" / "old" / "table.csv").write_bytes(CSV)
    s = _run(exp, act)
    assert not s["passed"] and _status(s, "reports/old/table.csv") == "unclassified"


def test_snapshot_is_recursive_and_skips_excluded(tmp_path):
    copied = gate.snapshot("HEAD", tmp_path / "snap", gate.load_contract())
    assert "reports/figures/detection_probability_vs_leak.png" in copied
    assert not any(p.startswith(("reports/p1/", "reports/p2/", "reports/p3/")) for p in copied)
    assert len([p for p in copied if p.endswith(".csv")]) == 18


def test_detect_run_environment_reports_all_parts():
    env = gate.detect_run_environment()
    assert {"numpy_simd", "blas_architectures", "matplotlib_rc_non_default"} <= set(env)


def test_real_contract_cpu_columns_are_float_columns_of_strict_tables():
    contract = gate.load_contract()
    strict = set(contract["outputs"]["csv_strict"])
    for path, spec in contract["cpu_sensitive_columns"].items():
        assert path in strict
        assert spec["max_rel"] <= 1e-11
        rows = list(csv.reader(open(ROOT / path, newline="")))
        for col in spec["columns"]:
            j = rows[0].index(col)
            vals = [r[j] for r in rows[1:] if r[j] != ""]
            assert vals and all("." in v or "e" in v.lower() for v in vals), (path, col)
