# P0 reproducibility gate

The manual `experiment` workflow (`.github/workflows/experiment.yml`) runs the full P0
experiment, `python experiments/run_p0.py --config experiments/p0.yaml`, and then compares
every output with the committed version using `scripts/p0_output_gate.py`. The job **fails**
when any output is missing, deleted, unexpected or different beyond the rule written for it
in `experiments/p0_output_contract.json`. The earlier comparison step printed `DIFF` lines but
always exited 0.

All facility data are synthetic (synthetic=true). The gate checks that the published synthetic
results can be regenerated exactly from the committed code, configuration, seed and weather
cache. It says nothing about real-world validity.

## Workflow steps

1. Install the P0 dependencies with pip constraints taken from the P0 block of
   `requirements-p1.txt` (numpy 2.5.3, pandas 3.0.5, scipy 1.18.1, scikit-learn 1.9.1,
   matplotlib 3.11.2, PyYAML 6.0.3, requests 2.34.2). These are the versions the committed
   outputs were produced with. Before this change the workflow installed the unpinned
   `requirements.txt`.
2. Record the runner, CPU, Python version and `pip freeze` in `gate/environment.txt`.
3. **Self-test:** `pytest tests/test_p0_output_gate.py`. These tests feed the gate deliberate
   mismatches and fail if it accepts any of them.
4. Snapshot the committed outputs from `git HEAD` before the run overwrites them.
5. Run the full experiment (or `--quick` when `quick=true`).
6. **Negative control:** copy this run's outputs, add one digit to `mdl_point_lph` in the
   first row of `reports/minimum_detectable_leak.csv`, and require the gate to exit non-zero.
7. **Gate:** compare the real outputs with the snapshot. The summary goes to the job log, the
   job summary page, and `gate/summary.md` and `gate/summary.json`.
8. Check that `reports/p1`, `reports/p2` and `reports/p3` are untouched.
9. Upload the `aquaops-p0-results` artifact, even when an earlier step failed. It contains
   every P0 output, including the gitignored `.csv.gz` files, plus `gate/`.

With `quick=true` the outputs differ by design (smaller Monte Carlo), so steps 6 and 7 are
skipped and a notice says so.

## What is compared, and how

The gate scans `reports/`, `reports/figures/` and `data/processed/` without recursing, so the
P1 to P3 sub-folders are out of scope. Every file found there must be listed in the contract.
`.gitkeep` placeholders are ignored.

| Rule | Files | Check |
|---|---|---|
| `csv_strict` | the 18 result tables (11 in `reports/`, 7 in `data/processed/`) | Byte-identical. When they are not, the gate reports which kind of difference it is: columns missing, added or reordered, row count, a column changing between numeric and text, text cells, numeric cells (count, max absolute and relative difference, missing-value mismatches), or formatting only (quoting, line endings). **No numeric tolerance.** |
| `bytes_strict` | the 5 figures in `reports/figures/` | Byte-identical. |
| `json_volatile_keys` | `reports/run_metadata.json` | Parsed JSON identical, including key order, except the volatile keys below. A volatile key must still be present and match its pattern. |
| `text_volatile_patterns` | `reports/RESULTS.md` | Identical after masking the commit hash and the runtime. Each pattern must match exactly once, and the masked value must equal the same run's `run_metadata.json` value. |
| `uncommitted_csv_gz` | 12 `data/processed/{clean,eval}_*.csv.gz`, `reports/monte_carlo_episodes.csv.gz` | These are gitignored because they are large, so there is no committed baseline. The gate only checks that each file decompresses and has the expected header and row count: 26,304 hourly rows and 52 columns, or 129,600 Monte Carlo episodes. **Their values are not compared.** |

Status meanings: `identical` (byte-identical), `match_with_volatile` (equal apart from the
documented volatile fields), `checked` (structure-only rule passed), and the failures
`different`, `missing` (an expected output was not produced, or has no committed baseline),
`deleted` (a committed output was not produced), `unexpected` (an output not in the contract)
and `unclassified` (a committed file not in the contract).

## Volatile fields and why

Only these fields are excluded from exact comparison. Each was observed to change between
runs that produced identical result tables:

| Field | Where | Evidence |
|---|---|---|
| `git_commit` | `run_metadata.json`, `RESULTS.md` | `git rev-parse HEAD` of the checkout. The committed file says `baee633…` and main is `bc8fba9…`. It changes with every commit, even one that touches no output. |
| `runtime_s` | `run_metadata.json`, `RESULTS.md` | Wall-clock time. Committed 412.0 s; full local runs on 2026-11-29 took 438.7 s and 439.5 s. |
| `python` | `run_metadata.json` | The committed outputs were produced on Python 3.13.18. The workflow uses `setup-python` 3.12. GitHub run 46137604057 (2026-11-28, Python 3.12) reproduced all 18 tables byte-for-byte, and so did the PR #10 verification run. |

`numpy` and `pandas` in `run_metadata.json` are **not** volatile. The workflow pins them, so
a different version fails the gate. A local run with unpinned numpy 2.5.5 and pandas 3.1.1
gave byte-identical tables and figures, but the gate still failed it on those two fields, as
intended. All other metadata, including `config_sha256`, `seed`, `quick` and the weather
provenance, is compared exactly.

## Platform-sensitive outputs

No result table, figure or report line outside the fields above has been observed to differ.
That covers the committed baseline (local), two full local runs (pinned and unpinned
libraries) and the GitHub runner. So no output has a relaxed contract. If a future run shows a
genuine platform difference, the gate fails. The fix is to find the cause and add a narrow,
documented rule here, not a general tolerance.

One historical observation: the 2026-11-28 workflow run (46137604057) reported the five
figures as modified. That run checked out 8b86c31, whose committed figures came from an
earlier run (d16bec2/eeb39ff). It installed the unpinned requirements, and its outputs can no
longer be downloaded. So whether the difference was real could not be determined. The gate
now compares figures byte-for-byte, and the PR #10 verification run settles the question for
the current baseline (see the PR description).

## Running it locally

```bash
python scripts/p0_output_gate.py snapshot --ref HEAD --out /tmp/p0-expected
python experiments/run_p0.py --config experiments/p0.yaml
python scripts/p0_output_gate.py compare --expected /tmp/p0-expected --actual . --summary-md /tmp/gate.md
python -m pytest -q tests/test_p0_output_gate.py
```
