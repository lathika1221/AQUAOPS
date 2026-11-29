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


@dataclass
class Result:
    path: str
    rule: str
    status: str  # "identical", "match_with_volatile", "checked", "missing", "unexpected", "deleted", "different", "unclassified"
    details: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("identical", "match_with_volatile", "checked")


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


def scan(tree: Path, scan_dirs: list[str]) -> set[str]:
    """Files directly inside each scanned directory (non-recursive), as posix paths relative to ``tree``."""
    found: set[str] = set()
    for d in scan_dirs:
        base = tree / d
        if base.is_dir():
            for f in base.iterdir():
                if f.is_file() and f.name not in PLACEHOLDER_NAMES:
                    found.add(f"{d}/{f.name}")
    return found


def _is_number(s: str) -> bool:
    try:
        float(s)
    except ValueError:
        return False
    return True


def _parse_csv(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))


# --------------------------------------------------------------------------------- rules
def compare_csv_strict(expected: bytes, actual: bytes) -> list[str]:
    """Empty list when byte-identical; otherwise a structured description of every kind of difference."""
    if expected == actual:
        return []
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
            abs_d, rel_d, nan_mismatch = 0.0, 0.0, 0
            for i in diffs:
                a, b = (float(a_col[i]) if a_col[i] != "" else math.nan), (float(e_col[i]) if e_col[i] != "" else math.nan)
                if math.isnan(a) or math.isnan(b):
                    nan_mismatch += int(math.isnan(a) != math.isnan(b))
                    continue
                abs_d = max(abs_d, abs(a - b))
                rel_d = max(rel_d, abs(a - b) / abs(b) if b != 0 else math.inf)
            problems.append(f"numeric: column {c!r} {len(diffs)} cell(s) differ, max_abs={abs_d:.6g}, "
                            f"max_rel={rel_d:.6g}, missing/NaN mismatches={nan_mismatch}; {ex}")
        else:
            problems.append(f"text: column {c!r} {len(diffs)} cell(s) differ; {ex}")
    if not problems:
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


# --------------------------------------------------------------------------------- gate
def compare_trees(expected: Path, actual: Path, contract: dict[str, Any]) -> list[Result]:
    expected, actual = Path(expected), Path(actual)
    rules = contract_paths(contract)
    exp_files, act_files = scan(expected, contract["scan_dirs"]), scan(actual, contract["scan_dirs"])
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
            probs = compare_csv_strict(e, a)
            results.append(Result(path, rule, "different" if probs else "identical", probs))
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
    lines = ["# P0 reproducibility gate", "",
             f"**Result: {'PASS' if summary['passed'] else 'FAIL'}**. "
             f"{summary['n_csv_tables_identical']}/{summary['n_csv_tables_expected']} CSV tables byte-identical; "
             f"{summary['n_outputs']} outputs checked; counts {summary['counts']}.", "",
             "| status | rule | path | details |", "|---|---|---|---|"]
    for r in sorted(summary["results"], key=lambda r: (r["status"] in ("identical", "match_with_volatile", "checked"), r["path"])):
        det = "; ".join(r["details"]).replace("|", "\\|")
        lines.append(f"| {r['status']} | {r['rule']} | `{r['path']}` | {det} |")
    return "\n".join(lines) + "\n"


def snapshot(ref: str, out: Path, contract: dict[str, Any]) -> list[str]:
    """Copy the committed files of the scanned directories at ``ref`` into ``out``."""
    out = Path(out)
    copied = []
    for d in contract["scan_dirs"]:
        listing = subprocess.run(["git", "ls-tree", ref, "--", d + "/"], cwd=ROOT, capture_output=True,
                                 text=True, check=True).stdout.splitlines()
        for line in listing:
            meta, p = line.split("\t", 1)
            if meta.split()[1] != "blob":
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
    args = ap.parse_args(argv)
    contract = load_contract(args.contract)
    if args.cmd == "snapshot":
        copied = snapshot(args.ref, args.out, contract)
        print(f"snapshot of {len(copied)} committed files at {args.ref} -> {args.out}")
        return 0
    summary = summarise(compare_trees(args.expected, args.actual, contract))
    md = render_markdown(summary)
    for p, txt in ((args.summary_json, json.dumps(summary, indent=2)), (args.summary_md, md)):
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(txt, encoding="utf-8")
    print(md)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
