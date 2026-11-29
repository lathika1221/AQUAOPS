"""Reproducibility comparison for the P3 generated reports.

The P3 scripts write rounded numbers (CSV ``%.6f`` or ``%.4f``, rounded JSON/YAML/Markdown
values). Different CPUs can produce floating-point results that differ in the last few bits,
and a value close to a rounding boundary then prints with its last digit one unit apart
(observed on a GitHub runner: ``199.963234`` vs ``199.963233``). A byte comparison fails on
that, although nothing has changed.

``assert_same_report`` therefore allows exactly that and nothing more:

* All text that is not a number must be identical, and both files must contain the same
  sequence of numbers.
* A number written without a decimal point or exponent (counts, rows, seeds, dates, ids)
  must be identical.
* A number written with decimals may differ from the committed value by at most one unit
  in the committed value's last written decimal place (``1e-6`` for ``%.6f``).

Any real change (a different count, a value moved by two or more units in its last
written place, a changed word, an added or removed value) still fails.
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _last_place(token: str) -> Decimal:
    """One unit in the last written place of ``token`` (0 for integer-formatted numbers)."""
    mant, _, exp = token.lower().partition("e")
    if "." not in mant and not exp:
        return Decimal(0)
    decimals = len(mant.split(".")[1]) if "." in mant else 0
    return Decimal(1).scaleb(-decimals + (int(exp) if exp else 0))


def compare_report_text(new: str, committed: str) -> list[str]:
    """Return human-readable differences beyond the allowed last-digit rounding flip."""
    new_parts, old_parts = _NUM.split(new), _NUM.split(committed)
    new_nums, old_nums = _NUM.findall(new), _NUM.findall(committed)
    if len(new_nums) != len(old_nums) or new_parts != old_parts:
        for i, (a, b) in enumerate(zip(new_parts, old_parts)):
            if a != b:
                return [f"text differs near number #{i}: {a[:60]!r} != {b[:60]!r}"]
        return [f"number count differs: {len(new_nums)} != {len(old_nums)}"]
    problems = []
    for i, (a, b) in enumerate(zip(new_nums, old_nums)):
        if a == b:
            continue
        ulp = _last_place(b)
        if ulp == 0 or _last_place(a) != ulp or abs(Decimal(a) - Decimal(b)) > ulp:
            problems.append(f"number #{i}: {a} != {b} (allowed difference {ulp})")
    return problems


def assert_same_report(new_file: Path, committed_file: Path) -> None:
    problems = compare_report_text(new_file.read_text(encoding="utf-8"),
                                   committed_file.read_text(encoding="utf-8"))
    assert not problems, f"{committed_file.name} differs: " + "; ".join(problems[:5])
