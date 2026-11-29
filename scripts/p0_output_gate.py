"""Pass/fail reproducibility gate for the full P0 experiment.

Compares the outputs of ``python experiments/run_p0.py --config experiments/p0.yaml`` (the
*actual* tree) with the committed outputs (the *expected* tree, normally a snapshot of
``git HEAD``) according to ``experiments/p0_output_contract.json``. Exit status is 0 only when
every expected output is present and matches its rule and no unexpected output exists;
otherwise 1. Rules and the reasons for them are documented in ``docs/P0_REPRODUCIBILITY.md``.

Usage::

    # copy the committed P0 outputs out of git before running the experiment
    python scripts/p0_output_gate.py snapshot --ref HEAD --out /tmp/expected
    python experiments/run_p0.py --config experiments/p0.yaml
    python scripts/p0_output_gate.py compare --expected /tmp/expected --actual . \
        --summary-md gate/summary.md --summary-json gate/summary.json

Only the standard library is used, so the gate itself cannot drift with numpy/pandas.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTRACT = ROOT / "experiments" / "p0_output_contract.json"
PLACEHOLDER_NAMES = {".gitkeep"}  # empty directory markers, not outputs
MAX_EXAMPLES = 5
# identical / match_with_volatile / checked hold on any machine. within_cpu_contract and
# structure_only can only occur when the run's environment differs from the documented baseline
# environment (see the contract's "baseline_environment" and docs/P0_REPRODUCIBILITY.md).
OK_STATUSES = ("identical", "match_with_volatile", "checked", "within_cpu_contract", "structure_only")


@dataclass
class Result:
    path: str
    rule: str
    status: str  # one of OK_STATUSES, or "missing", "unexpected", "deleted", "different", "unclassified"
    details: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in OK_STATUSES


# --------------------------------------------------------------------------------- helpers
def load_contract(path: Path = DEFAULT_CONTRACT) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def contract_paths(contract: dict[str, Any]) -> dict[str, str]:
    """Map every expected output path to its rule name."""
    out: dict[str, str] = {}
    for rule, spec in contract["outputs"].items():
        for p in (spec if isinstance(spec, list) else spec.keys()):
            if p in out:
                raise ValueError(f"{p} is listed under two rules ({out[p]}, {rule})")
            out[p] = rule
    return out


def _layout(contract: dict[str, Any]) -> tuple[list[str], set[str], set[str]]:
    lay = contract["output_layout"]
    return list(lay["scan_roots"]), set(lay["allowed_subdirs"]), set(lay["excluded_dirs"])


def scan(tree: Path, contract: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Walk every scan root recursively. Returns (files, unexpected directories) as posix paths
    relative to ``tree``. Excluded directories (P1 to P3 reports, documented in the contract) are
    skipped with everything below them; any other sub-directory that is not an allowed output
    directory is reported, and every file found anywhere else is returned for classification."""
    roots, allowed, excluded = _layout(contract)
    files: set[str] = set()
    bad_dirs: set[str] = set()
    tree = Path(tree)
    for root in roots:
        base = tree / root
        if not base.is_dir():
            continue
        stack = [base]
        while stack:
            d = stack.pop()
            for f in sorted(d.iterdir()):
                rel = f.relative_to(tree).as_posix()
                if f.is_dir() and not f.is_symlink():
                    if rel in excluded:
                        continue
                    if rel not in allowed:
                        bad_dirs.add(rel)
                    stack.append(f)
                elif f.name not in PLACEHOLDER_NAMES or f.is_symlink():
                    files.add(rel)
    return files, bad_dirs


def _is_number(s: str) -> bool:
    try:
        float(s)
    except ValueError:
        return False
    return True


def _is_float_text(s: str) -> bool:
    """A value written as a float (with a decimal point or exponent), not an integer count."""
    return any(ch in s for ch in ".eE") or s.lower() in ("nan", "inf", "-inf")


def _parse_csv(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))


# --------------------------------------------------------------------------------- rules
def compare_csv_strict(expected: bytes, actual: bytes, cpu_contract: dict[str, Any] | None = None,
                       notes: list[str] | None = None) -> list[str]:
    """Empty list when byte-identical (or, with ``cpu_contract``, when the only differences are in its
    listed float columns and within its ``max_rel``; those are appended to ``notes``). Otherwise a
    structured description of every kind of difference."""
    if expected == actual:
        return []
    allowed = set(cpu_contract["columns"]) if cpu_contract else set()
    problems: list[str] = []
    try:
        e_rows, a_rows = _parse_csv(expected), _parse_csv(actual)
    except (UnicodeDecodeError, csv.Error) as exc:
        return [f"not parseable as UTF-8 CSV: {exc}"]
    e_head, a_head = (e_rows[0] if e_rows else []), (a_rows[0] if a_rows else [])
    e_body, a_body = e_rows[1:], a_rows[1:]
    if e_head != a_head:
        missing = [c for c in e_head if c not in a_head]
        added = [c for c in a_head if c not in e_head]
        if missing:
            problems.append(f"schema: columns missing {missing}")
        if added:
            problems.append(f"schema: columns added {added}")
        if not missing and not added:
            problems.append(f"schema: column order differs: {a_head} != {e_head}")
    if len(e_body) != len(a_body):
        problems.append(f"row count: {len(a_body)} != expected {len(e_body)}")
    ragged = [i for i, r in enumerate(a_body) if len(r) != len(a_head)]
    if ragged:
        problems.append(f"ragged rows (field count != header) at data rows {ragged[:MAX_EXAMPLES]}")

    common = [c for c in e_head if c in a_head]
    ei, ai = {c: e_head.index(c) for c in common}, {c: a_head.index(c) for c in common}
    n = min(len(e_body), len(a_body))
    for c in common:
        e_col = [r[ei[c]] if ei[c] < len(r) else "" for r in e_body]
        a_col = [r[ai[c]] if ai[c] < len(r) else "" for r in a_body]
        e_numeric = any(v != "" for v in e_col) and all(v == "" or _is_number(v) for v in e_col)
        a_numeric = any(v != "" for v in a_col) and all(v == "" or _is_number(v) for v in a_col)
        if e_numeric != a_numeric:
            problems.append(f"schema: column {c!r} type {'numeric' if a_numeric else 'text'} != expected "
                            f"{'numeric' if e_numeric else 'text'}")
        diffs = [i for i in range(n) if e_col[i] != a_col[i]]
        if not diffs:
            continue
        ex = ", ".join(f"row {i + 1}: {a_col[i]!r} != {e_col[i]!r}" for i in diffs[:MAX_EXAMPLES])
        if e_numeric and a_numeric:
            abs_d, rel_d, nan_mismatch, int_changed = 0.0, 0.0, 0, 0
            for i in diffs:
                a, b = (float(a_col[i]) if a_col[i] != "" else math.nan), (float(e_col[i]) if e_col[i] != "" else math.nan)
                if math.isnan(a) or math.isnan(b):
                    nan_mismatch += 1
                    continue
                int_changed += int(not _is_float_text(a_col[i]) or not _is_float_text(e_col[i]))
                abs_d = max(abs_d, abs(a - b))
                rel_d = max(rel_d, abs(a - b) / abs(b) if b != 0 else math.inf)
            msg = (f"numeric: column {c!r} {len(diffs)} cell(s) differ, max_abs={abs_d:.6g}, "
                   f"max_rel={rel_d:.6g}, missing/NaN mismatches={nan_mismatch}; {ex}")
            if (c in allowed and cpu_contract and nan_mismatch == 0 and int_changed == 0
                    and rel_d <= float(cpu_contract["max_rel"])):
                if notes is not None:
                    notes.append(f"within CPU contract (max_rel {cpu_contract['max_rel']}): {msg}")
            else:
                problems.append(msg)
        else:
            problems.append(f"text: column {c!r} {len(diffs)} cell(s) differ; {ex}")
    if not problems and not (notes and cpu_contract):
        # all parsed cells equal, bytes not: quoting, line endings, trailing newline or BOM changed
        problems.append("formatting: parsed cells identical but bytes differ (quoting, line endings, BOM or trailing newline)")
    return problems


def compare_bytes_strict(expected: bytes, actual: bytes) -> list[str]:
    if expected == actual:
        return []
    return [f"bytes differ (size {len(actual)} != expected {len(expected)})"] + _image_diagnostics(expected, actual)


def _image_diagnostics(expected: bytes, actual: bytes) -> list[str]:
    """Diagnostics only (never changes the verdict): where two PNGs differ once decoded."""
    if not (expected.startswith(b"\x89PNG") and actual.startswith(b"\x89PNG")):
        return []
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return ["(install Pillow for decoded-pixel diagnostics)"]
    try:
        a, e = (Image.open(io.BytesIO(x)).convert("RGBA") for x in (actual, expected))
    except Exception as exc:  # noqa: BLE001 - diagnostics must never break the gate
        return [f"(could not decode PNG for diagnostics: {exc})"]
    if a.size != e.size:
        return [f"image size {a.size} != expected {e.size}"]
    diff = ImageChops.difference(a, e)
    bbox = diff.getbbox(alpha_only=False)
    if bbox is None:
        return ["decoded pixels identical (only the PNG encoding differs)"]
    r, g, b, al = diff.split()
    n = sum(ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(b, al)).histogram()[1:])
    return [f"{n} of {a.size[0] * a.size[1]} pixels differ, bounding box (left, top, right, bottom) {bbox}, "
            f"max channel difference {max(hi for _, hi in diff.getextrema())}"]


def compare_json_volatile(expected: bytes, actual: bytes, volatile: dict[str, dict[str, str]]) -> tuple[list[str], dict[str, Any]]:
    """Return (problems, masked actual volatile values)."""
    try:
        e, a = json.loads(expected), json.loads(actual)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [f"not valid JSON: {exc}"], {}
    if not isinstance(e, dict) or not isinstance(a, dict):
        return ["top level is not a JSON object"], {}
    problems: list[str] = []
    masked: dict[str, Any] = {}
    for key, spec in volatile.items():
        for name, obj in (("actual", a), ("expected", e)):
            if key not in obj:
                problems.append(f"volatile key {key!r} missing from {name}")
            elif not re.fullmatch(spec["pattern"], str(obj[key])):
                problems.append(f"volatile key {key!r} in {name} = {obj[key]!r} does not match {spec['pattern']!r}")
        if key in a:
            masked[key] = a[key]
    for k in sorted(set(e) | set(a)):
        if k in volatile:
            continue
        if k not in a:
            problems.append(f"key {k!r} missing")
        elif k not in e:
            problems.append(f"unexpected key {k!r}")
        elif a[k] != e[k]:
            problems.append(f"key {k!r}: {json.dumps(a[k])[:200]} != expected {json.dumps(e[k])[:200]}")
    if list(k for k in a) != list(k for k in e) and not problems:
        problems.append("key order differs")
    return problems, masked


def compare_text_volatile(expected: bytes, actual: bytes, patterns: list[dict[str, str]],
                          metadata: dict[str, Any] | None) -> list[str]:
    try:
        e, a = expected.decode("utf-8"), actual.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"not UTF-8 text: {exc}"]
    problems: list[str] = []
    for p in patterns:
        rx = re.compile(p["regex"])
        for name, txt in (("actual", a), ("expected", e)):
            n = len(rx.findall(txt))
            if n != 1:
                problems.append(f"volatile pattern {p['name']!r} matched {n} times in {name} (must match exactly once)")
        m = rx.search(a)
        if m and metadata is not None and p.get("metadata_key"):
            want = metadata.get(p["metadata_key"])
            if want is None or str(want) != m.group(1):
                problems.append(f"volatile value {p['name']!r} = {m.group(1)!r} does not equal run_metadata.json "
                                f"{p['metadata_key']} = {want!r}")
        e, a = rx.sub(f"<{p['name']}>", e), rx.sub(f"<{p['name']}>", a)
    if problems:
        return problems
    if e != a:
        el, al = e.splitlines(), a.splitlines()
        diff_lines = [i for i in range(max(len(el), len(al)))
                      if (el[i] if i < len(el) else None) != (al[i] if i < len(al) else None)]
        if len(el) != len(al):
            problems.append(f"line count {len(al)} != expected {len(el)}")
        for i in diff_lines[:MAX_EXAMPLES]:
            problems.append(f"line {i + 1}: {(al[i] if i < len(al) else '<none>')[:160]!r} != "
                            f"{(el[i] if i < len(el) else '<none>')[:160]!r}")
        problems.append(f"{len(diff_lines)} line(s) differ after masking volatile fields")
    return problems


def check_uncommitted_csv_gz(actual: bytes, spec: dict[str, Any]) -> list[str]:
    try:
        text = gzip.decompress(actual).decode("utf-8")
    except (OSError, EOFError, UnicodeDecodeError) as exc:
        return [f"not a readable gzip CSV: {exc}"]
    rows = list(csv.reader(io.StringIO(text, newline="")))
    problems = []
    if not rows:
        return ["empty file"]
    if spec.get("header") is not None and rows[0] != spec["header"]:
        problems.append(f"header {rows[0]} != expected {spec['header']}")
    if spec.get("rows") is not None and len(rows) - 1 != spec["rows"]:
        problems.append(f"row count {len(rows) - 1} != expected {spec['rows']}")
    if len(rows) < 2:
        problems.append("no data rows")
    return problems


# --------------------------------------------------------------------------------- environment
def detect_run_environment() -> dict[str, Any]:
    """Numerics and rendering environment of this interpreter (run the gate where the experiment ran).

    A part that cannot be detected is left out and its error recorded under ``detection_errors``;
    ``environment_differences`` then treats that part as unknown, which never relaxes a rule."""
    env: dict[str, Any] = {}
    errors: list[str] = []
    try:
        from numpy._core._multiarray_umath import __cpu_dispatch__, __cpu_features__
        env["numpy_simd"] = [k for k in __cpu_dispatch__ if __cpu_features__.get(k)]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"numpy SIMD: {type(exc).__name__}: {exc}")
    try:
        import numpy  # noqa: F401  (loads numpy's OpenBLAS)
        import scipy.linalg  # noqa: F401  (loads scipy's OpenBLAS)
        import threadpoolctl
        env["blas_architectures"] = sorted({str(i.get("architecture")) for i in threadpoolctl.threadpool_info()
                                            if i.get("user_api") == "blas"})
    except Exception as exc:  # noqa: BLE001
        errors.append(f"BLAS: {type(exc).__name__}: {exc}")
    try:
        import matplotlib
        env["matplotlib_rc_non_default"] = {k: v for k, v in matplotlib.rcParams.items()
                                            if k != "backend" and matplotlib.rcParamsDefault.get(k) != v}
    except Exception as exc:  # noqa: BLE001
        errors.append(f"matplotlib: {type(exc).__name__}: {exc}")
    if errors:
        env["detection_errors"] = errors
    return env


def _known_simd(env: dict[str, Any]) -> list[str] | None:
    v = env.get("numpy_simd")
    return v if isinstance(v, list) and v and all(isinstance(x, str) and x for x in v) else None


def _known_blas(env: dict[str, Any]) -> list[str] | None:
    v = env.get("blas_architectures")
    ok = isinstance(v, list) and v and all(isinstance(x, str) and x and x.lower() not in ("none", "unknown") for x in v)
    return v if ok else None


def _known_rc(env: dict[str, Any]) -> dict[str, Any] | None:
    v = env.get("matplotlib_rc_non_default")
    return v if isinstance(v, dict) else None


def environment_differences(run_env: dict[str, Any] | None, baseline: dict[str, Any]) -> dict[str, list[str]]:
    """Baseline properties this run positively lacks: {"compute": [...], "render": [...], "unknown": [...]}.

    Fail-closed: a relaxation is activated only by a difference that was actually detected. An
    environment that is unknown (``None``) or incomplete (a part missing, malformed or failed to
    detect) adds that part to ``unknown`` and relaxes nothing. "compute" relaxes the CPU contract
    only when *both* numpy SIMD and BLAS were detected; "render" relaxes figures only when
    matplotlib rcParams, numpy SIMD and BLAS were all detected."""
    out: dict[str, list[str]] = {"compute": [], "render": [], "unknown": []}
    if run_env is None:
        out["unknown"].append("run environment not provided")
        return out
    out["unknown"] += [f"detection failed: {e}" for e in run_env.get("detection_errors", [])]
    simd, archs, rc = _known_simd(run_env), _known_blas(run_env), _known_rc(run_env)
    for name, val in (("numpy SIMD dispatch", simd), ("OpenBLAS architecture", archs), ("matplotlib rcParams", rc)):
        if val is None:
            out["unknown"].append(f"{name} unknown or malformed ({run_env.get(_ENV_KEYS[name])!r})")
    if simd is not None and archs is not None:
        for feat in baseline.get("numpy_simd_includes", []):
            if feat not in simd:
                out["compute"].append(f"numpy SIMD dispatch lacks {feat} (run: {simd})")
        want = baseline.get("blas_architecture")
        if want and archs != [want]:
            out["compute"].append(f"OpenBLAS kernel architecture {archs} != baseline {want!r}")
    want_rc = baseline.get("matplotlib_rc_non_default")
    if rc is not None and simd is not None and archs is not None and want_rc is not None and rc != want_rc:
        out["render"].append(f"matplotlib non-default rcParams {rc} != baseline {want_rc}")
    return out


_ENV_KEYS = {"numpy SIMD dispatch": "numpy_simd", "OpenBLAS architecture": "blas_architectures",
             "matplotlib rcParams": "matplotlib_rc_non_default"}


_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def png_validate(data: bytes) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    """Fully validate a PNG and return (IHDR payload, ancillary non-IDAT chunks).

    Checks the signature, every chunk's length and CRC, IHDR first and valid, at least one IDAT,
    IEND last with nothing after it, that the concatenated IDAT stream decompresses completely,
    and that it holds exactly one filter byte plus one row of pixels per scanline with valid
    filter types. Raises ValueError on any defect (truncation, corruption, trailing data)."""
    import binascii
    import struct
    import zlib
    if not data.startswith(_PNG_SIG):
        raise ValueError("not a PNG (bad signature)")
    i, chunks = len(_PNG_SIG), []
    while True:
        if i + 12 > len(data):
            raise ValueError(f"truncated: chunk header at byte {i} runs past end of file ({len(data)} bytes)")
        (n,), typ = struct.unpack(">I", data[i:i + 4]), data[i + 4:i + 8]
        if i + 12 + n > len(data):
            raise ValueError(f"truncated: chunk {typ!r} needs {n} bytes at byte {i}")
        body = data[i + 8:i + 8 + n]
        (crc,) = struct.unpack(">I", data[i + 8 + n:i + 12 + n])
        if binascii.crc32(typ + body) & 0xFFFFFFFF != crc:
            raise ValueError(f"corrupt: CRC mismatch in chunk {typ!r} at byte {i}")
        chunks.append((typ, body))
        i += 12 + n
        if typ == b"IEND":
            break
    if i != len(data):
        raise ValueError(f"{len(data) - i} bytes of trailing data after IEND")
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) != 13:
        raise ValueError("IHDR missing or malformed")
    ihdr = chunks[0][1]
    width, height, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    if width == 0 or height == 0 or ctype not in _PNG_CHANNELS or comp or filt or interlace not in (0, 1):
        raise ValueError(f"IHDR invalid: {width}x{height} depth {depth} colour type {ctype} interlace {interlace}")
    if interlace:
        raise ValueError("interlaced PNG not supported by the gate (the P0 figures are not interlaced)")
    idat = b"".join(body for typ, body in chunks if typ == b"IDAT")
    if not idat:
        raise ValueError("no IDAT chunk")
    d = zlib.decompressobj()
    try:
        raw = d.decompress(idat) + d.flush()
    except zlib.error as exc:
        raise ValueError(f"corrupt image data: {exc}") from exc
    if not d.eof:
        raise ValueError("image data stream is incomplete (truncated deflate stream)")
    if d.unused_data:
        raise ValueError("unexpected data after the end of the image data stream")
    row = (width * _PNG_CHANNELS[ctype] * depth + 7) // 8
    if len(raw) != height * (row + 1):
        raise ValueError(f"image data holds {len(raw)} bytes, expected {height * (row + 1)} for {width}x{height}")
    bad = [r for r in range(height) if raw[r * (row + 1)] > 4]
    if bad:
        raise ValueError(f"invalid scanline filter type at rows {bad[:5]}")
    return ihdr, [(t, b) for t, b in chunks if t not in (b"IHDR", b"IDAT", b"IEND")]


def compare_png_render_sensitive(expected: bytes, actual: bytes, env_diff: dict[str, list[str]]) -> tuple[str, list[str]]:
    """Both files must always be complete, valid PNGs. Byte-strict in the baseline environment (or
    when the environment is unknown); otherwise structure only (dimensions, colour type, metadata)."""
    problems = []
    try:
        ha = png_validate(actual)
    except ValueError as exc:
        problems.append(f"actual figure is not a valid PNG: {exc}")
    try:
        he = png_validate(expected)
    except ValueError as exc:
        problems.append(f"committed figure is not a valid PNG: {exc}")
    if problems:
        return "different", problems
    if expected == actual:
        return "identical", []
    if not env_diff["render"] and not env_diff["compute"]:
        return "different", compare_bytes_strict(expected, actual)
    if ha[0] != he[0]:
        problems.append(f"PNG header (width, height, bit depth, colour type) differs: {ha[0].hex()} != {he[0].hex()}")
    if ha[1] != he[1]:
        problems.append(f"PNG metadata chunks differ: {ha[1]} != {he[1]}")
    if problems:
        return "different", problems
    why = env_diff["render"] + env_diff["compute"]
    return "structure_only", ["valid PNG, pixels not compared: environment differs from the baseline that rendered the "
                              "committed figure (" + "; ".join(why) + ")"] + _image_diagnostics(expected, actual)


# --------------------------------------------------------------------------------- gate
def compare_trees(expected: Path, actual: Path, contract: dict[str, Any],
                  run_env: dict[str, Any] | None = None) -> list[Result]:
    """``run_env`` is the environment the experiment ran in (``detect_run_environment()``); None
    means unknown and keeps every rule at its strictest."""
    expected, actual = Path(expected), Path(actual)
    rules = contract_paths(contract)
    env_diff = environment_differences(run_env, contract.get("baseline_environment", {}))
    cpu_columns = contract.get("cpu_sensitive_columns", {})
    (exp_files, exp_dirs), (act_files, act_dirs) = scan(expected, contract), scan(actual, contract)
    results: list[Result] = []

    meta_masked: dict[str, Any] | None = None
    # JSON metadata first so the text rule can cross-check masked values against it
    order = sorted(rules, key=lambda p: (rules[p] != "json_volatile_keys", p))
    for path in order:
        rule = rules[path]
        ef, af = expected / path, actual / path
        committed = rule != "uncommitted_csv_gz"
        if not af.is_file():
            status = "deleted" if committed and ef.is_file() else "missing"
            why = ("committed output was not produced by the run" if status == "deleted"
                   else "expected output was not produced by the run")
            results.append(Result(path, rule, status, [why]))
            continue
        if committed and not ef.is_file():
            results.append(Result(path, rule, "missing", ["no committed baseline for this expected output"]))
            continue
        a = af.read_bytes()
        if rule == "uncommitted_csv_gz":
            probs = check_uncommitted_csv_gz(a, contract["outputs"][rule][path])
            results.append(Result(path, rule, "different" if probs else "checked", probs))
            continue
        e = ef.read_bytes()
        if rule == "csv_strict":
            cc = cpu_columns.get(path) if env_diff["compute"] else None
            notes: list[str] = []
            probs = compare_csv_strict(e, a, cc, notes)
            if probs:
                results.append(Result(path, rule, "different", probs))
            elif notes:
                results.append(Result(path, rule, "within_cpu_contract", ["; ".join(env_diff["compute"])] + notes))
            else:
                results.append(Result(path, rule, "identical", []))
        elif rule == "png_render_sensitive":
            status, probs = compare_png_render_sensitive(e, a, env_diff)
            results.append(Result(path, rule, status, probs))
        elif rule == "bytes_strict":
            probs = compare_bytes_strict(e, a)
            results.append(Result(path, rule, "different" if probs else "identical", probs))
        elif rule == "json_volatile_keys":
            probs, masked = compare_json_volatile(e, a, contract["outputs"][rule][path])
            meta_masked = masked if path.endswith("run_metadata.json") else meta_masked
            status = "different" if probs else ("identical" if e == a else "match_with_volatile")
            results.append(Result(path, rule, status, probs or [f"volatile: {masked}"]))
        elif rule == "text_volatile_patterns":
            probs = compare_text_volatile(e, a, contract["outputs"][rule][path], meta_masked)
            status = "different" if probs else ("identical" if e == a else "match_with_volatile")
            results.append(Result(path, rule, status, probs))
        else:
            results.append(Result(path, rule, "different", [f"unknown rule {rule!r} in contract"]))

    for d in sorted(act_dirs):
        results.append(Result(d + "/", "-", "unexpected", ["directory not listed in the contract's output_layout"]))
    for d in sorted(exp_dirs - act_dirs):
        results.append(Result(d + "/", "-", "unclassified", ["committed directory not listed in the contract's output_layout"]))
    for path in sorted(act_files - set(rules)):
        results.append(Result(path, "-", "unexpected", ["output not listed in the contract"]))
    for path in sorted(exp_files - set(rules) - act_files):
        results.append(Result(path, "-", "unclassified", ["committed file not listed in the contract and not produced by the run"]))
    return results


def summarise(results: list[Result]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    failed = [r for r in results if not r.ok]
    return {"passed": not failed, "n_outputs": len(results), "counts": counts,
            "n_csv_tables_identical": sum(1 for r in results if r.rule == "csv_strict" and r.status == "identical"),
            "n_csv_tables_expected": sum(1 for r in results if r.rule == "csv_strict"),
            "results": [{"path": r.path, "rule": r.rule, "status": r.status, "details": r.details} for r in results]}


def render_markdown(summary: dict[str, Any]) -> str:
    c = summary["counts"]
    relaxed = c.get("within_cpu_contract", 0) + c.get("structure_only", 0)
    if not summary["passed"]:
        verdict = "FAIL"
    elif relaxed:
        verdict = (f"PASS under the documented platform contract ({c.get('within_cpu_contract', 0)} table(s) within "
                   f"the CPU contract, {c.get('structure_only', 0)} figure(s) structure-only)")
    else:
        verdict = "PASS (strict)"
    lines = ["# P0 reproducibility gate", "",
             f"**Result: {verdict}**. "
             f"{summary['n_csv_tables_identical']}/{summary['n_csv_tables_expected']} CSV tables byte-identical; "
             f"{summary['n_outputs']} outputs checked; counts {c}.", ""]
    diffs = summary.get("environment_differences") or {}
    for kind in ("compute", "render", "unknown"):
        for d in diffs.get(kind, []):
            lines.append(f"* Environment differs from baseline ({kind}): {d}")
    if any(diffs.get(k) for k in ("compute", "render")):
        lines.append("")
    lines += ["| status | rule | path | details |", "|---|---|---|---|"]
    for r in sorted(summary["results"], key=lambda r: (r["status"] in ("identical", "match_with_volatile", "checked"), r["path"])):
        det = "; ".join(r["details"]).replace("|", "\\|")
        lines.append(f"| {r['status']} | {r['rule']} | `{r['path']}` | {det} |")
    return "\n".join(lines) + "\n"


def snapshot(ref: str, out: Path, contract: dict[str, Any]) -> list[str]:
    """Copy every committed file below the scan roots at ``ref`` into ``out`` (recursively, skipping
    the excluded P1 to P3 directories), so the comparison sees exactly what is committed."""
    out = Path(out)
    roots, _allowed, excluded = _layout(contract)
    copied = []
    for d in roots:
        listing = subprocess.run(["git", "ls-tree", "-r", ref, "--", d + "/"], cwd=ROOT, capture_output=True,
                                 text=True, check=True).stdout.splitlines()
        for line in listing:
            meta, p = line.split("\t", 1)
            if meta.split()[1] != "blob" or any(p == x or p.startswith(x + "/") for x in excluded):
                continue
            blob = subprocess.run(["git", "cat-file", "blob", f"{ref}:{p}"], cwd=ROOT, capture_output=True, check=True)
            (out / p).parent.mkdir(parents=True, exist_ok=True)
            (out / p).write_bytes(blob.stdout)
            copied.append(p)
    return copied


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="copy committed P0 outputs at a git ref into a directory")
    s.add_argument("--ref", default="HEAD")
    s.add_argument("--out", required=True, type=Path)
    s.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    c = sub.add_parser("compare", help="compare an output tree with the expected tree; exit 1 on any unexpected difference")
    c.add_argument("--expected", required=True, type=Path)
    c.add_argument("--actual", required=True, type=Path)
    c.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    c.add_argument("--summary-json", type=Path)
    c.add_argument("--summary-md", type=Path)
    c.add_argument("--assume-baseline-environment", action="store_true",
                   help="do not detect the environment: apply every rule at its strictest (no CPU or render contract)")
    args = ap.parse_args(argv)
    contract = load_contract(args.contract)
    if args.cmd == "snapshot":
        copied = snapshot(args.ref, args.out, contract)
        print(f"snapshot of {len(copied)} committed files at {args.ref} -> {args.out}")
        return 0
    run_env = None if args.assume_baseline_environment else detect_run_environment()
    summary = summarise(compare_trees(args.expected, args.actual, contract, run_env))
    summary["run_environment"] = run_env
    summary["environment_differences"] = environment_differences(run_env, contract.get("baseline_environment", {}))
    md = render_markdown(summary)
    for p, txt in ((args.summary_json, json.dumps(summary, indent=2)), (args.summary_md, md)):
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(txt, encoding="utf-8")
    print(md)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
