# P0 reproducibility gate

The manual `experiment` workflow (`.github/workflows/experiment.yml`) runs the full P0
experiment, `python experiments/run_p0.py --config experiments/p0.yaml`, and then compares
every output with the committed version using `scripts/p0_output_gate.py`. The job **fails**
when any output is missing, deleted, unexpected or different beyond the rule written for it
in `experiments/p0_output_contract.json`. The earlier comparison step printed `DIFF` lines but
always exited 0.

All facility data are synthetic (synthetic=true). The gate checks that the published synthetic
results can be regenerated from the committed code, configuration, seed and weather cache. It
says nothing about real-world validity.

## Workflow steps

1. Install the P0 dependencies with pip constraints taken from the P0 block of
   `requirements-p1.txt` (numpy 2.5.3, pandas 3.0.5, scipy 1.18.1, scikit-learn 1.9.1,
   matplotlib 3.11.2, PyYAML 6.0.3, requests 2.34.2). These are the versions the committed
   outputs were produced with. Before this change the workflow installed the unpinned
   `requirements.txt`.
2. Record the runner, CPU model, Python, `pip freeze`, numpy's active SIMD dispatch, the
   OpenBLAS kernel architecture and the matplotlib font in `gate/environment.txt`.
3. **Self-test:** `pytest tests/test_p0_output_gate.py`. These tests feed the gate deliberate
   mismatches and fail if it accepts any of them.
4. Snapshot the committed outputs from `git HEAD` before the run overwrites them.
5. Run the full experiment (or `--quick` when `quick=true`).
6. Log sha256 checksums of every output, plus decoded-pixel hashes of the figures
   (`gate/sha256.txt`, `gate/figure_pixels_sha256.txt`).
7. **Negative controls:** on copies of this run's outputs, (a) add a digit to `mdl_point_lph`
   in `minimum_detectable_leak.csv`, and (b) change `mean_coc` in `climate_comparison.csv` by
   1e-9 relative, which is 100 times the CPU contract below. The gate must fail both, on any
   runner.
8. **Gate:** compare the real outputs with the snapshot. The summary goes to the job log, the
   job summary page, and `gate/summary.md` and `gate/summary.json`.
9. Check that `reports/p1`, `reports/p2`, `reports/p3` and `reports/local-demo` are untouched.
10. Upload the `aquaops-p0-results` artifact, even when an earlier step failed. It contains
    every P0 output, including the gitignored `.csv.gz` files, plus `gate/`.

With `quick=true` the outputs differ by design (smaller Monte Carlo), so steps 7 and 8 are
skipped and a notice says so.

## Rules

The gate walks `reports/` and `data/processed/` **recursively**. The only allowed
sub-directory is `reports/figures/`. The P1 to P3 report directories `reports/p1`, `reports/p2`
and `reports/p3`, and the local demonstration evidence in `reports/local-demo`, are explicitly excluded, because `run_p0.py` does not write them, and the
workflow checks separately that they are untouched. The exclusion matches those exact paths,
so `reports/p1_extra/` is not excluded. Every file found below the roots must be listed in the
contract, including files in new sub-directories, hidden files and symlinks. Any other
directory, even an empty one, fails the gate. `.gitkeep` placeholders are ignored as files,
but a directory that holds one is still reported. The committed snapshot is taken the same way
(`git ls-tree -r`, skipping the excluded directories).

| Rule | Files | Check |
|---|---|---|
| `csv_strict` | the 18 result tables (11 in `reports/`, 7 in `data/processed/`) | Byte-identical. On a different CPU, the float columns listed below may differ by up to 1e-11 relative (see "CPU contract"). When a table differs, the gate reports the kind of difference: columns missing, added or reordered, row count, a column changing between numeric and text, text cells, numeric cells (count, max absolute and relative difference, missing-value mismatches), or formatting only. |
| `png_render_sensitive` | the 5 figures in `reports/figures/` | Both the produced and the committed figure must always pass a full PNG integrity check: signature, every chunk's length and CRC, a valid IHDR, IDAT and IEND, nothing after IEND, and an image stream that decompresses completely and holds exactly one filtered row per scanline. Truncated, corrupt or padded files fail everywhere. Beyond that, figures are byte-identical in the baseline environment. Only in a positively detected different environment does the gate compare structure without pixels, and it reports how many pixels differ (see "Figures"). |
| `json_volatile_keys` | `reports/run_metadata.json` | Parsed JSON identical, including key order, except the volatile keys below. A volatile key must still be present and match its pattern. |
| `text_volatile_patterns` | `reports/RESULTS.md` | Identical after masking the commit hash and the runtime. Each pattern must match exactly once, and the masked value must equal the same run's `run_metadata.json` value. The masking applies on every machine, with no CPU or render exception, so every number published at 3 significant figures is checked exactly. |
| `uncommitted_csv_gz` | 12 `data/processed/{clean,eval}_*.csv.gz` and `reports/monte_carlo_episodes.csv.gz` | Gitignored because they are large, so there is no committed baseline. The gate checks that each file decompresses and has the expected header and row count (26,304 hourly rows and 52 columns, or 129,600 Monte Carlo episodes). **Their values are not compared.** |

Statuses that pass:
* `identical`: byte-identical.
* `match_with_volatile`: equal apart from the documented volatile fields.
* `checked`: the structure-only rule for uncommitted files passed.
* `within_cpu_contract`: allowed only on a CPU unlike the baseline.
* `structure_only`: allowed only outside the baseline environment.

Statuses that fail:
* `different`.
* `missing`: an expected output was not produced, or it has no committed baseline.
* `deleted`: a committed output was not produced.
* `unexpected`: an output that is not in the contract.
* `unclassified`: a committed file that is not in the contract.

The verdict line says `PASS (strict)` when no relaxed status was needed. It says `PASS under
the documented platform contract` when one was, and lists the environment differences that
triggered it.

## Volatile fields

These are the only fields excluded from exact comparison. Each was observed to change between
runs whose result tables were identical.

| Field | Where | Evidence |
|---|---|---|
| `git_commit` | `run_metadata.json`, `RESULTS.md` | `git rev-parse HEAD` of the checkout. The committed file says `baee633…` and main is `bc8fba9…`. It changes with every commit, even one that touches no output. |
| `runtime_s` | `run_metadata.json`, `RESULTS.md` | Wall-clock time. Committed 412.0 s; full runs on 2026-11-29 took 438.7 to 465.5 s locally and 310 to 428 s on GitHub runners. |
| `python` | `run_metadata.json` | The committed outputs were produced on Python 3.13.18, and the workflow uses 3.12. A local full run on Python 3.12.3 with the same pins reproduced every output byte-for-byte, including the figures, so the interpreter version does not change any result. |

`numpy` and `pandas` in `run_metadata.json` are **not** volatile. The workflow pins them, so
a different version fails the gate. A local run with unpinned numpy 2.5.5 and pandas 3.1.1 gave
byte-identical tables and figures, but the gate still failed it on those two fields, as
intended.

## Baseline environment

The committed outputs were produced in a Claude cloud container: Intel Xeon with AVX-512,
numpy dispatching its `X86_V4` (AVX-512) kernels, OpenBLAS selecting `SkylakeX` kernels, and a
system matplotlib configuration (`MATPLOTLIBRC=/etc/matplotlib`) that sets
`font.family: Inter, sans-serif, DejaVu Sans`, `text.hinting: no_hinting` and
`figure.dpi: 200`. These properties are recorded under `baseline_environment` in the contract.
The gate detects the same properties in the environment it runs in. The workflow runs the gate
in the same job as the experiment.

**Detection is fail-closed.** A relaxed rule applies only when a difference was positively
detected:
* The CPU contract needs both numpy's SIMD dispatch list and the OpenBLAS kernel architecture
  to be detected. Each must be a non-empty list of names, and `None` or `unknown` is not
  accepted.
* The figure contract additionally needs matplotlib's rcParams.

If any part is missing, malformed or failed to import, the gate records it under `unknown`,
prints it in the summary, and compares that output strictly. On a runner that differs from
the baseline, that strict comparison fails the gate explicitly instead of passing it silently.
`--assume-baseline-environment` forces this strict mode.

## CPU contract (platform-sensitive tables)

**Observation.** GitHub assigns runners with different CPUs. On runners with AVX-512, all 18
tables were byte-identical: Intel Xeon 8370C (runs 46282339965 and 46283194210) and AMD EPYC
9V74 (run 46284535939). On an AMD EPYC 7763 runner
(run 46281344133), which has no AVX-512, 5 tables differed only in the last bits of some float
columns: max relative difference 1.8e-12, and all but one column at or below 7.1e-14.

**Cause, isolated on the baseline machine.**

| Local full run (pinned libraries) | Tables different from committed |
|---|---|
| unchanged | 0 |
| numpy `X86_V4` dispatch disabled (`NPY_DISABLE_CPU_FEATURES="X86_V4 AVX512_ICL AVX512_SPR"`) | 5: the same cells as the AMD runner |
| OpenBLAS forced to Zen kernels (`OPENBLAS_CORETYPE=Zen`) | 1: `forecast_performance.csv`, 7 cells, at most 4e-15 relative |
| both | 5: the cell values shown in the AMD runner's log match exactly |

numpy picks AVX-512 or AVX2 reduction kernels at run time, and OpenBLAS picks its kernels per
CPU. A different kernel changes the floating-point summation order. The affected columns are
sums, means, ratios and quantiles over 8,760 to 26,304 hourly values.

**Contract.** Only when the run's environment lacks numpy's `X86_V4` dispatch, or uses an
OpenBLAS kernel other than `SkylakeX`, may these float columns differ from the committed value
by at most **1e-11 relative**:

| Table | Columns |
|---|---|
| `climate_comparison.csv` (both copies) | `withdrawal_m3`, `discharge_m3`, `site_wue_l_per_kwh_it`, `mean_coc` |
| `detector_thresholds.csv` | `threshold` |
| `forecast_performance.csv` | `mae_m3h`, `mape_pct`, `wape_pct`, `mean_actual_m3h` |
| `minimum_detectable_leak.csv` | `mean_makeup_lph`, `mdl_point_pct_of_mean_makeup` |

Every other column stays exact, as do the schema, row count, every text and integer cell, every
missing value, and all other tables. A cell that changes from empty or NaN to a number, or the
reverse, still fails.

**Why 1e-11.** float64 machine epsilon (2.2e-16) times 8,784 (the hours in leap-year 2024) is
1.95e-12. That is the first-order bound for computing one hourly sum in a different order.
`mean_coc` and `site_wue` are ratios of two such sums, then averaged, so they can reach a few
times that bound. The largest value observed, 1.8e-12, is for `mean_coc`. 1e-11 is about 5
times the single-sum bound. It is 9 orders of magnitude finer than the 3 significant figures
published in `RESULTS.md`, which stays strict on every machine. The bound was chosen with the
observed values in view. It is not derived from a formal error analysis of every column.

## Figures

**Observation.** All five figures differed on every GitHub runner, Intel included: 10 to 20 %
of their pixels changed, and so did the layout.

**Cause.** The committed figures were rendered in the cloud container, and its system
matplotlibrc selects the Inter font without hinting. GitHub runners use matplotlib's default
DejaVu Sans. Rendering the two summary figures from the committed CSVs on the baseline machine,
with that system matplotlibrc switched off (`env -u MATPLOTLIBRC`), gave the same decoded
pixels and the same file sha256 as the Intel GitHub runner (for example
`detection_probability_vs_leak.png` → `65d8bb27…`). So the figure pipeline is deterministic
for a given rendering configuration. The committed figures just depend on a font setting that
is not in the repository. Separately, with the numpy AVX-512 kernels off, 81 pixels at the
right edge of `detection_probability_vs_leak.png` changed. That is the CPU effect above,
propagated into a plot.

**Contract.** Every figure must be a complete, valid PNG on every machine. In the baseline
environment (matching matplotlib rcParams and numerics), and whenever the environment is not
fully detected, figures must also be byte-identical. In a positively detected different
environment, the gate checks width, height, bit depth, colour type and the PNG metadata chunks
(which include the matplotlib version), but not pixels. It
reports the number and bounding box of differing pixels, and marks the figure
`structure_only`. **On GitHub runners the figures' pixels are therefore not compared.** The
data behind every figure is checked through the strict tables.

To make figures byte-comparable on GitHub, the committed figures would have to be re-rendered
under a rendering configuration stored in the repository, for example matplotlib defaults or a
committed `matplotlibrc`. That changes committed report files, so it was left for a separate,
explicit decision.

## Running it locally

```bash
python scripts/p0_output_gate.py snapshot --ref HEAD --out /tmp/p0-expected
python experiments/run_p0.py --config experiments/p0.yaml
python scripts/p0_output_gate.py compare --expected /tmp/p0-expected --actual . --summary-md /tmp/gate.md
python -m pytest -q tests/test_p0_output_gate.py
```

Add `--assume-baseline-environment` to `compare` to switch off environment detection. Every
rule then applies at its strictest.
