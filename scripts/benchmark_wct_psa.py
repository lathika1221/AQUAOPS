"""P3.2: offline, deterministic benchmark of unchanged P0 tower physics on the PSA dataset.

Reads the original NetCDF files through the P3.1 parser (after verifying manifest
checksums) and the pinned ``experiments/p0.yaml`` (after verifying its SHA-256), then writes:

    reports/p3/wct_psa_benchmark.md
    reports/p3/wct_psa_benchmark_summary.json
    reports/p3/wct_psa_benchmark_observations.csv
    reports/p3/wct_psa_benchmark_metrics.csv
    reports/p3/wct_psa_benchmark_uncertainty.csv

Usage::

    python scripts/benchmark_wct_psa.py [--raw data/raw/external/wct_psa] [--out reports/p3]

Nothing is fitted. No network access.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from audit_wct_psa import DATASET_DIR, verify_against_manifest  # noqa: E402
from external import wct_psa as w  # noqa: E402
from external import wct_psa_benchmark as bm  # noqa: E402


def _f(x, nd: int = 2) -> str:
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{nd}f}"


def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    out += ["| " + " | ".join(str(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join(out)


def _clean(v):
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def run(raw: Path, out: Path, config: Path) -> dict:
    manifest = verify_against_manifest(raw)
    p0 = bm.load_p0(config)
    arc = w.load_archive(raw / "original" / DATASET_DIR / "data")
    obs = w.observations(arc)
    flags = w.flag_records(obs, w.derived(obs), arc.attrs)
    c = bm.build_cohort(obs, flags, arc.attrs)
    a = bm.benchmark_temperature(c, p0)
    b = bm.benchmark_evaporation(c, p0)
    j = bm.joined(c, a, b, p0)
    m = bm.metrics_table(j)
    u = bm.uncertainty(c, a, b, p0)

    out.mkdir(parents=True, exist_ok=True)
    o = j.copy()
    for n in w.FIELDS:  # originals in their shortest float32 round-trip form
        o[n] = [np.format_float_positional(np.float32(v), unique=True, trim="-") for v in c[n]]
    o = o.drop(columns=["range_p0_k"])
    o.to_csv(out / "wct_psa_benchmark_observations.csv", index=False, float_format="%.6f")
    m.to_csv(out / "wct_psa_benchmark_metrics.csv", index=False, float_format="%.6f")
    u.to_csv(out / "wct_psa_benchmark_uncertainty.csv", index=False, float_format="%.6f")

    def row(view, subset, qty):
        r = m[(m.view == view) & (m.subset == subset) & (m.quantity == qty) & (m.band_variable == "")]
        return r.iloc[0].to_dict()

    dist = j[j.in_combined_distinct]
    dup = c[c.is_duplicate_copy]
    dup_rec = []
    for _, d in dup.iterrows():
        kept = c[(c.dup_group == d.dup_group) & ~c.is_duplicate_copy].iloc[0]
        dup_rec.append({"excluded": {"complete_row": int(d.complete_row), "campaign": d.campaign,
                                     "campaign_row": int(d.campaign_row)},
                        "kept": {"complete_row": int(kept.complete_row), "campaign": kept.campaign,
                                 "campaign_row": int(kept.campaign_row)}})
    n_rated = int(dist.rated_flow.sum())
    within = {}
    um = u[c.in_combined_distinct.to_numpy()]
    for s in bm.SCENARIOS:
        e = um[f"e_within_k2__{s}"].dropna()
        within[s] = {"tout_within_k2": int(um[f"tout_within_k2__{s}"].sum()), "tout_n": int(len(um)),
                     "evaporation_within_k2": int(e.sum()), "evaporation_n": int(len(e))}
    fq = dist["f_evap_implied"].quantile([0.05, 0.25, 0.5, 0.75, 0.95])
    summary = {
        "phase": "P3.2 benchmark (evaluation only, nothing fitted)",
        "dataset_doi": "10.5281/zenodo.10806201", "archive_md5": manifest["archive_md5"],
        "p0_baseline_commit": bm.P0_BASELINE_COMMIT, "p0_config_sha256": p0.config_sha256,
        "p0_parameters": p0.table(),
        "makeup_density_kg_per_l": bm.makeup_kg_per_l(),
        "cohort": {
            "rows_exp2": int((c.campaign == "Exp2").sum()), "rows_exp3": int((c.campaign == "Exp3").sum()),
            "rows_total": int(len(c)), "combined_distinct": int(c.in_combined_distinct.sum()),
            "exp2_dev": int(c.in_exp2_dev.sum()), "exp3_holdout": int(c.in_exp3_holdout.sum()),
            "duplicates": dup_rec, "rated_flow_retained": n_rated,
            "rated_flow_excluded": int(len(dist) - n_rated),
            "p31_flagged": int(dist.p31_plausibility_flag.sum()),
            "floor_active_rows": int(dist.floor_active.sum()),
        },
        "headline": {f"{v}/{s}/{q}": {k: _clean(val) for k, val in row(v, s, q).items()
                                      if k in bm.METRIC_KEYS}
                     for v in bm.VIEWS for s in bm.SUBSETS for q in bm.QUANTITIES},
        "f_evap_implied_quantiles": {str(k): float(v) for k, v in fq.items()},
        "f_evap_p0_range": [float(dist.f_evap_p0.min()), float(dist.f_evap_p0.max())],
        "uncertainty_consistency_k2": within,
        "synthetic": False,
    }
    (out / "wct_psa_benchmark_summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    # ------------------------------------------------------------------ report
    def mtab(view, quantities, unit_note=True):
        rows = []
        for s in bm.SUBSETS:
            for q in quantities:
                r = row(view, s, q)
                rows.append([s, q, r["unit"], r["n"], _f(r["bias"]), _f(r["mae"]), _f(r["rmse"]),
                             _f(r["wape"], 3), _f(r["median_ae"]), _f(r["p90_ae"]), _f(r["p95_ae"])])
        return _md(pd.DataFrame(rows, columns=["subset", "quantity", "unit", "n", "bias", "MAE", "RMSE",
                                               "WAPE", "median AE", "P90 AE", "P95 AE"]))

    def btab(var, quantities):
        sub = m[(m.band_variable == var) & m.quantity.isin(quantities)]
        rows = [[r.band, r.quantity, r.n, _f(r.bias), _f(r.mae), _f(r.rmse)] for r in sub.itertuples()]
        return _md(pd.DataFrame(rows, columns=[f"{var} band", "quantity", "n", "bias", "MAE", "RMSE"]))

    def views_tab(qty):
        rows = []
        for v in bm.VIEWS:
            for s in bm.SUBSETS:
                r = row(v, s, qty)
                rows.append([v, s, r["n"], _f(r["bias"]), _f(r["mae"]), _f(r["rmse"]), _f(r["wape"], 3)])
        return _md(pd.DataFrame(rows, columns=["view", "subset", "n", "bias", "MAE", "RMSE", "WAPE"]))

    h = summary["headline"]
    co = summary["cohort"]
    par = p0.table()
    tout, tin = h["full/combined_distinct/Tout"], h["full/combined_distinct/Tin"]
    rng, ev = h["full/combined_distinct/range"], h["full/combined_distinct/evaporation"]
    fe = h["full/combined_distinct/f_evap"]
    evr = h["rated_flow/combined_distinct/evaporation"]
    md_s = within["metadata"]
    md_r = within["readme"]
    floor_n = co["floor_active_rows"]
    appr = dist["approach_meas_k"]
    ed = dist["e_err_kg_h"]
    e_se = float(ed.std(ddof=1) / np.sqrt(len(ed)))
    n_f_above = int((dist["f_evap_implied"] > dist["f_evap_p0"]).sum())
    ut_lo = float(min(um["u_tin_k"].min(), um["u_tout_k"].min()))
    ut_hi = float(max(um["u_tin_k"].max(), um["u_tout_k"].max()))
    flagged = dist[dist.p31_plausibility_flag][["complete_row", "campaign", "campaign_row", "p31_flags"]]

    md = f"""# PSA wet cooling tower: benchmark of the unchanged P0 tower physics (P3.2)

Generated by `python scripts/benchmark_wct_psa.py`; do not edit by hand. Offline and deterministic.
**This is an evaluation only. No parameter was fitted, tuned or changed.** The tower is a
~0.2 MWth pilot plant cooling a steam surface condenser at a solar research facility; it is not a
data-centre cooling plant, and nothing here validates P1 streaming, leak detection or fault
classification.

Provenance labels used below: **measured** (original dataset field), **derived** (computed from
measured fields with a stated formula), **predicted** (P0 function output), **inferred** (an
interpretation, with its source).

## 1. Executive summary

* **Outlet temperature (Benchmark A).** P0 prescribes `Tout = max(T_wb + {par['chiller.tower_approach_c']}, {par['chiller.min_condenser_water_c']})`.
  On the {co['combined_distinct']} distinct observations it under-predicts by {_f(-tout['bias'])} K on average
  (MAE {_f(tout['mae'])} K, RMSE {_f(tout['rmse'])} K). The measured approach to the derived wet bulb has median
  {_f(appr.median(), 1)} K (range {_f(appr.min(), 1)} to {_f(appr.max(), 1)} K) against P0's fixed 4 K; the 18 C floor is active
  in {floor_n} rows. No row agrees within the combined measurement uncertainty (k = 2). The error is a
  property of the fixed P0 approach assumption, not of instrument uncertainty ({_f(ut_lo)} to {_f(ut_hi)} K for water
  temperatures, {_f(float(um['u_twb_k__metadata'].min()), 1)} to {_f(float(um['u_twb_k__metadata'].max()), 1)} K for the derived wet bulb with metadata HR uncertainty).
* **Inlet temperature.** `Tin_pred = Tout_pred + {par['tower.range_c']}` (derived comparison value, not a P0 output):
  bias {_f(tin['bias'])} K, MAE {_f(tin['mae'])} K. Almost all of it is inherited from the outlet error;
  the measured range has median {_f(dist['range_meas_k'].median())} K (range {_f(dist['range_meas_k'].min())} to
  {_f(dist['range_meas_k'].max())} K) against the fixed {par['tower.range_c']} K (range error MAE {_f(rng['mae'])} K).
* **Evaporation (Benchmark B, conditioned on measured water-side duty).** P0 under-predicts the
  makeup-flow evaporation proxy by {_f(-ev['bias'], 1)} kg/h on average (MAE {_f(ev['mae'], 1)} kg/h,
  RMSE {_f(ev['rmse'], 1)} kg/h, WAPE {_f(ev['wape'] * 100, 1)} %). The implied experimental evaporative fraction has
  median {_f(summary['f_evap_implied_quantiles']['0.5'], 3)} (5-95 %: {_f(summary['f_evap_implied_quantiles']['0.05'], 3)} to
  {_f(summary['f_evap_implied_quantiles']['0.95'], 3)}) against P0's {_f(summary['f_evap_p0_range'][0], 3)} to {_f(summary['f_evap_p0_range'][1], 3)}.
  On the rated-flow cohort ({co['rated_flow_retained']} rows) the bias is {_f(evr['bias'], 1)} kg/h. With first-order
  instrument uncertainty, {md_s['evaporation_within_k2']} of {md_s['evaporation_n']} rated-flow rows (metadata
  uncertainties) or {md_r['evaporation_within_k2']} of {md_r['evaporation_n']} (README uncertainties) agree within k = 2,
  but the bias is systematic in sign, which random instrument error does not explain.
* Exp2 (development candidate) and Exp3 (provisional hold-out) give similar errors (section 6).

## 2. Data, cohort and duplicate policy

* Source: Zenodo `10.5281/zenodo.10806201` v1.0.0, archive MD5 `{manifest['archive_md5']}`; NetCDF
  files read through the P3.1 parser after their SHA-256 matched `manifest.json`. Originals are not modified.
* Population: `Exp2.nc` ({co['rows_exp2']} rows) + `Exp3.nc` ({co['rows_exp3']} rows) = {co['rows_total']} rows, which is the
  published count of 132. `Exp1.nc` is not used.
* Duplicate reconciliation: {len(dup_rec)} observation is identical in all seven fields in both files.
  Kept: `{dup_rec[0]['kept']['campaign']}` row {dup_rec[0]['kept']['campaign_row']} (`complete_row` {dup_rec[0]['kept']['complete_row']}).
  Excluded from the development set: `{dup_rec[0]['excluded']['campaign']}` row {dup_rec[0]['excluded']['campaign_row']}
  (`complete_row` {dup_rec[0]['excluded']['complete_row']}). Both rows stay in `wct_psa_benchmark_observations.csv`
  with `is_duplicate_copy`.
* Subsets: `combined_distinct` = {co['combined_distinct']}, `exp2_dev` = {co['exp2_dev']}, `exp3_holdout` = {co['exp3_holdout']}
  ({co['exp2_dev']} + {co['exp3_holdout']} = {co['combined_distinct']}).
* Views: `full` (all distinct rows, flags kept); `rated_flow` ({co['rated_flow_retained']} retained, {co['rated_flow_excluded']}
  excluded with `q` below 9.8 m3/h); `excl_p31_flags` ({co['combined_distinct'] - co['p31_flagged']} retained; diagnostic only,
  because two P3.1 flags are computed from the evaporation target). No row is removed because of its
  benchmark error.
* P3.1 plausibility-flagged rows in the cohort:

{_md(flagged)}

## 3. Model equations and exact parameters

P0 baseline commit `{bm.P0_BASELINE_COMMIT}`, `experiments/p0.yaml` SHA-256 `{p0.config_sha256}`
(checked at run time; a different file stops the benchmark).

{_md(pd.DataFrame([[k, v] for k, v in par.items()], columns=["parameter", "value"]))}

| Step | Equation | Implementation |
|---|---|---|
| wet bulb (derived) | Stull (2011) from `Tamb`, `HR`; sea-level pressure assumed | `weather.psychro.stull_wet_bulb_c` |
| outlet prediction | `Tout_pred = max(T_wb + tower_approach_c, min_condenser_water_c)` | `physics.energy.chiller_cop` (second output) |
| inlet comparison value | `Tin_pred = Tout_pred + range_c` | as `t_cw + range` in `physics.energy` |
| water-side duty (derived) | `Q_water = q * rho(Tin) * cp * (Tin - Tout) / 3600` [kW] | `physics.properties.water_density_kg_m3` |
| latent heat | `h_fg(T_mean)`, `T_mean = (Tin + Tout)/2`, clipped to {par['tower.latent_heat_clip_kj_kg']} kJ/kg | `physics.properties.latent_heat_vaporization_kj_kg` |
| P0 evaporative fraction | `f = clip(f_ref + slope*(Tamb - T_ref), f_min, f_max)` | `physics.water.evaporative_fraction` |
| evaporation prediction | `E_pred = f * Q_water * 3600 / h_fg` [kg/h] | `physics.water.evaporation_kg_h` |
| evaporation proxy (measured, inferred meaning) | `E_meas = q_w_lost [L/h] * {_f(bm.makeup_kg_per_l(), 5)} kg/L` (water at {bm.MAKEUP_DENSITY_REF_C:g} C; makeup temperature not recorded) | |
| implied fraction (derived) | `f_implied = E_meas * h_fg / (Q_water * 3600)` | |

Errors are always `predicted - measured`. `Q_water` is a **water-side** duty. The article and the
earlier PSA study report a **steam/condensate-side** thermal power of the surface condenser; the two
are different measurement boundaries and are not equated or scaled here. The P3.1 finding that the
derived water-side duty (48 to 206 kW) does not reproduce the published 27 kW minimum remains unresolved.

`q_w_lost` as evaporation: inferred from Palenzuela et al. (2022), which identifies FT-004 as the
make-up flow meter at the tower inlet and states that, evaluated at steady state, the make-up flow
"can be considered to correspond to the water evaporated in the WCT". Drift, basin-level change and
any blowdown during a test are therefore assumed negligible; the dataset itself does not record them.

## 4. Benchmark A: temperatures

### Error metrics (view `full`)

{mtab('full', ['Tout', 'Tin', 'range', 'approach'])}

`range` compares the fixed {par['tower.range_c']} K with the measured `Tin - Tout`; `approach` compares P0's effective
approach (`Tout_pred - T_wb`, at least 4 K, more when the floor is active) with the measured `Tout - T_wb`.
Since `Tin_pred - Tin = (Tout_pred - Tout) + (range_c - range_meas)`, the inlet error splits exactly into
the outlet (approach/floor) error and the fixed-range error.

### Error by ambient dry bulb, relative humidity and derived wet bulb (view `full`, combined)

{btab('Tamb', ['Tout', 'Tin'])}

{btab('HR', ['Tout', 'Tin'])}

{btab('t_wb_c', ['Tout', 'Tin'])}

The outlet error shrinks at the highest wet bulbs and dry bulbs because the measured approach is
smaller there, not because P0 becomes more physical: P0's approach is a constant and its 18 C floor
binds in {floor_n} of {co['combined_distinct']} rows (wet bulb below 14 C).

**Assumption vs. measurement.** Water temperatures carry {_f(ut_lo)} to {_f(ut_hi)} K (stated Pt100 limits)
and the derived wet bulb {_f(float(um['u_twb_k__metadata'].min()))} to {_f(float(um['u_twb_k__metadata'].max()))} K (metadata HR) or
{_f(float(um['u_twb_k__readme'].min()))} to {_f(float(um['u_twb_k__readme'].max()))} K (README HR), plus 0.3 K formula error; the outlet
errors have median {_f(tout['median_ae'], 1)} K and P95 {_f(tout['p95_ae'], 1)} K. The temperature error is therefore dominated by P0's fixed
approach and floor. The pilot tower ran at inlet temperatures typical of a CSP condenser (median
{_f(dist['Tin'].median(), 1)} C) and partial fan speeds, so its approach reflects its own operating points;
a large approach here does not by itself show that 4 K is wrong for a design-point data-centre tower.

## 5. Benchmark B: evaporation and evaporative fraction

### Error metrics (view `full`)

{mtab('full', ['evaporation', 'f_evap'])}

For `f_evap`, "measured" is the derived implied fraction.

### Error by ambient dry bulb, fan frequency and water flow (view `full`, combined)

{btab('Tamb', ['evaporation'])}

{btab('w_fan', ['evaporation'])}

{btab('q', ['evaporation'])}

### Implied experimental evaporative fraction (derived), combined distinct

{_md(pd.DataFrame([[f'{float(k) * 100:.0f} %', _f(v, 3)] for k, v in summary['f_evap_implied_quantiles'].items()], columns=['quantile', 'f_implied']))}

P0 gives {_f(summary['f_evap_p0_range'][0], 3)} to {_f(summary['f_evap_p0_range'][1], 3)} over the same ambient range. A value above 1 means the
makeup flow exceeded what the water-side heat could evaporate; it occurs in the flagged rows and in
some high-fan rows, which is where the steady-state "makeup = evaporation" interpretation is least safe.

## 6. Campaign-level comparison and sensitivity views

### Outlet temperature

{views_tab('Tout')}

### Evaporation (kg/h)

{views_tab('evaporation')}

### Evaporative fraction

{views_tab('f_evap')}

The `rated_flow` view removes the rows whose flow is outside the FT-001 rated range; the
`excl_p31_flags` view removes {co['p31_flagged']} rows and mainly lowers the evaporation RMSE (one row alone,
`complete_row` 99, has a {_f(float(dist.loc[dist.complete_row == 99, 'e_err_kg_h'].iloc[0]), 0)} kg/h error). Exp3 is small ({co['exp3_holdout']} rows),
so its metrics carry wide sampling uncertainty; it was not used for anything other than evaluation.

## 7. Measurement quality and uncertainty

First-order propagation with independent errors; stated instrument limits are used as standard
uncertainties (k = 1) because no source states a coverage factor. Per-row values are in
`wct_psa_benchmark_uncertainty.csv`. Two scenarios are kept separate where sources disagree:

* `metadata`: {bm.SCENARIOS['metadata']}.
* `readme`: {bm.SCENARIOS['readme']}.

| Input | Stated uncertainty | Use |
|---|---|---|
| `Tin`, `Tout` (Pt100) | 0.03 + 0.005*T (NetCDF and README) | {_f(ut_lo)}-{_f(ut_hi)} K |
| `q` (vortex FT-001) | +-0.65 % of reading, rated 9.8-25 m3/h | applied only inside the rated range; **no value is assumed for the {co['rated_flow_excluded']} rows below 9.8 m3/h** |
| `Tamb` (Pt1000) | +-0.4 K | wet bulb and f_evap sensitivity |
| `HR` | +-3 (NetCDF) vs +-3 % of reading (README) | both scenarios |
| `q_w_lost` (paddle wheel FT-004) | +-0.5 % FS (NetCDF) vs +-0.5 % FS + 2.5 % o.r. (README and Palenzuela et al. 2022) | both scenarios, FS = 2000 L/h |
| Stull wet bulb | +-0.3 K (formula) | added to the predicted-outlet uncertainty |
| cp, density, h_fg | not propagated (fixed P0 values; < 0.5 % effect) | |

Not reconciled (recorded only): Palenzuela et al. (2022) give the temperature limit as 0.3 + 0.005*T
and the FT-004 full scale as "10" without a unit, whereas the dataset says 0.03 + 0.005*T and
0.05-2 m3/h. The dataset's own values are used.

Results (rated-flow rows for anything that depends on `q`):

| Quantity | metadata | readme |
|---|---|---|
| median u(Q_water) / Q_water | {_f(float(um['u_q_water_rel'].median()) * 100, 1)} % | same |
| median u(E_meas) [kg/h] | {_f(float(um['u_e_meas_kg_h__metadata'].median()), 1)} | {_f(float(um['u_e_meas_kg_h__readme'].median()), 1)} |
| median u(f_implied) | {_f(float(um['u_f_implied__metadata'].median()), 3)} | {_f(float(um['u_f_implied__readme'].median()), 3)} |
| Tout rows within k=2 | {md_s['tout_within_k2']} / {md_s['tout_n']} | {md_r['tout_within_k2']} / {md_r['tout_n']} |
| evaporation rows within k=2 | {md_s['evaporation_within_k2']} / {md_s['evaporation_n']} | {md_r['evaporation_within_k2']} / {md_r['evaporation_n']} |

The water-side duty uncertainty is dominated by the temperature difference (small ranges give the
largest relative error), not by flow. For evaporation, individual rows are often within the combined
uncertainty, but the mean error ({_f(ev['bias'], 1)} kg/h) is {_f(abs(ev['bias']) / e_se, 0)} times its standard error
({_f(e_se, 2)} kg/h over {len(ed)} rows), and the implied fraction (median {_f(summary['f_evap_implied_quantiles']['0.5'], 3)},
typical u about {_f(float(um['u_f_implied__metadata'].median()), 2)}) exceeds P0's fraction in {n_f_above} of {len(dist)} rows.
A systematic offset shared by all rows (for example a makeup-meter calibration bias, or drift
counted as evaporation) cannot be separated from a model bias with these data. Correlated
calibration offsets between Tin and Tout, which would cancel in the range, are not modelled.

## 8. Limitations

* One pilot tower (~0.2 MWth) at one site; steady-state points, not a time series. No data-centre,
  IT-load, chiller, blowdown or water-chemistry behaviour is tested.
* Benchmark B is conditioned on measured water-side duty; it tests only the evaporation sub-model.
* `q_w_lost` as evaporation rests on a steady-state statement in the earlier study (inferred, not measured).
* Wet bulb is derived without pressure; the site's elevation is not in the dataset.
* Fan speed and airflow are not inputs to P0, so their effect shows up only as error structure.
* Water-side duty does not reproduce the published minimum thermal load (different boundary; unresolved).
* Exp3 is small (17 rows), and its rows also appear in Exp1, so it is not independent of every campaign.

## 9. Recommendation for P3.3

1. Keep Exp3 as the hold-out and never use it for fitting.
2. If calibration is approved, fit only on Exp2 (development, {co['exp2_dev']} rows, preferably the rated-flow subset)
   and limit it to the two assumptions this benchmark isolates: the latent fraction `f_evap`
   (level and dry-bulb slope) and the outlet-temperature relation. A fixed approach cannot describe
   these data; an approach that depends on load per unit flow and fan speed (or a Merkel-type
   number of transfer units) would be needed, which is a model change and must be approved separately.
3. Report P3.3 results on Exp3 with the same metrics and both uncertainty scenarios, and keep the
   P0 data-centre defaults unchanged unless a separate decision says otherwise.
4. Before fitting, try to obtain the article's per-row thermal-power values to settle the
   water-side vs steam-side load difference.

## References

* Palenzuela P., Roca L., Serrano Rodríguez J.M. (2024). Steady-state operation dataset of an experimental Wet Cooling Tower pilot plant located at Plataforma Solar de Almería (1.0.0). Zenodo. https://doi.org/10.5281/zenodo.10806201
* Serrano J.M., Navarro P., Ruiz J., Palenzuela P., Lucas M., Roca L. (2024). Wet cooling tower performance prediction in CSP plants: a comparison between artificial neural networks and Poppe's model. Energy 303, 131844. https://doi.org/10.1016/j.energy.2024.131844
* Palenzuela P., Roca L., Asfand F., Patchigolla K. (2022). Experimental assessment of a pilot scale hybrid cooling system for water consumption reduction in CSP plants. Energy 242, 122948. https://doi.org/10.1016/j.energy.2021.122948
* Stull R. (2011). Wet-bulb temperature from relative humidity and air temperature. J. Appl. Meteor. Climatol. 50, 2267-2269.
"""
    (out / "wct_psa_benchmark.md").write_text(md)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=ROOT / "data" / "raw" / "external" / "wct_psa")
    ap.add_argument("--out", type=Path, default=ROOT / "reports" / "p3")
    ap.add_argument("--config", type=Path, default=ROOT / "experiments" / "p0.yaml")
    a = ap.parse_args(argv)
    s = run(a.raw, a.out, a.config)
    print(json.dumps(s["cohort"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
