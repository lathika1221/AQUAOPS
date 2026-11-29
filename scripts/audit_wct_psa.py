"""Reproducible data-quality audit of the PSA wet-cooling-tower dataset (P3.1).

Reads the original NetCDF files fetched by ``scripts/fetch_wct_psa.py`` (after checking
their SHA-256 against ``manifest.json``) and writes, deterministically:

    reports/p3/wct_psa_dataset_audit.md          the audit report
    reports/p3/wct_psa_data_dictionary.csv       one row per original field
    reports/p3/wct_psa_compatibility_matrix.csv  fields and concepts vs the P0 model
    reports/p3/wct_psa_observations_flagged.csv  original values + campaign + screening flags
    reports/p3/wct_psa_derived_diagnostics.csv   derived quantities, kept apart from measurements
    reports/p3/wct_psa_audit_summary.json        counts and ranges in machine-readable form

Usage::

    python scripts/audit_wct_psa.py [--raw data/raw/external/wct_psa] [--out reports/p3]

No network access. Nothing is fitted; the P0 model is only read for its formulas.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from external import wct_psa as w  # noqa: E402

DATASET_DIR = "wct_pilot_plant_dataset"
EXP2_PUBLISHED_RANGES = {  # archive README, "Experimental campaign 2"
    "Tamb": (9, 39), "HR": (10, 87), "Tin": (33, 41), "q": (6, 23), "w_fan": (21, 94),
}


def verify_against_manifest(raw: Path) -> dict:
    manifest = json.loads((raw / "manifest.json").read_text())
    for e in manifest["files"]:
        if not e["path"].endswith(".nc") and not e["path"].endswith("README.md"):
            continue
        p = raw / "original" / e["path"]
        got = hashlib.sha256(p.read_bytes()).hexdigest()
        if got != e["sha256"]:
            raise SystemExit(f"{p}: SHA-256 {got} does not match manifest {e['sha256']}")
    return manifest


def _fmt(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


def _md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(r[c]).replace("|", "/").replace("\n", " ") for c in cols) + " |")
    return "\n".join(lines)


def build(raw: Path, out: Path) -> dict:
    manifest = verify_against_manifest(raw)
    prov = json.loads((raw / "provenance.json").read_text())
    arc = w.load_archive(raw / "original" / DATASET_DIR / "data")
    obs = w.observations(arc)
    der = w.derived(obs)
    flags = w.flag_records(obs, der, arc.attrs)
    counts = w.reconcile_counts(obs)
    dd = w.data_dictionary(obs, arc.attrs, arc.globals[w.COMPLETE_FILE]["_dtypes"])
    cm = w.compatibility_matrix()

    out.mkdir(parents=True, exist_ok=True)
    # float32 originals are written with their shortest round-trip representation.
    obs_out = obs.copy()
    for n in w.FIELDS:
        obs_out[n] = [np.format_float_positional(np.float32(v), unique=True, trim="-") for v in obs[n]]
    obs_out.merge(flags.drop(columns="campaign"), on="complete_row").to_csv(
        out / "wct_psa_observations_flagged.csv", index=False)
    der.to_csv(out / "wct_psa_derived_diagnostics.csv", index=False, float_format="%.4f")
    dd.to_csv(out / "wct_psa_data_dictionary.csv", index=False, float_format="%.4f")
    cm.to_csv(out / "wct_psa_compatibility_matrix.csv", index=False)

    # ---- per-campaign ranges -------------------------------------------------------
    rng_rows = []
    for n in w.FIELDS:
        row = {"field": f"`{n}` ({arc.attrs[n]['units']})"}
        for c in (*w.CAMPAIGN_FILES, "All (Complete)"):
            s = obs[n] if c.startswith("All") else obs.loc[obs.campaign == c, n]
            row[c] = f"{_fmt(s.min())} - {_fmt(s.max())} (median {_fmt(s.median())})"
        rng_rows.append(row)
    dcols = {"derived_t_wb_stull_c": "wet bulb, Stull (degC)", "derived_range_k": "range Tin-Tout (K)",
             "derived_approach_k": "approach Tout-T_wb (K)", "derived_load_kw": "thermal load (kW)",
             "derived_consumption_to_heat_equiv_ratio": "q_w_lost / heat-equivalent evaporation (-)"}
    for k, label in dcols.items():
        row = {"field": f"derived: {label}"}
        for c in (*w.CAMPAIGN_FILES, "All (Complete)"):
            s = der[k] if c.startswith("All") else der.loc[der.campaign == c, k]
            row[c] = f"{_fmt(s.min())} - {_fmt(s.max())} (median {_fmt(s.median())})"
        rng_rows.append(row)
    ranges = pd.DataFrame(rng_rows)

    e2 = obs[obs.campaign == "Exp2"]
    pub_rows = [{"field": f"`{n}`", "README range": f"[{lo}, {hi}]",
                 "observed in Exp2.nc": f"[{_fmt(e2[n].min())}, {_fmt(e2[n].max())}]"}
                for n, (lo, hi) in EXP2_PUBLISHED_RANGES.items()]
    e2_load = der.loc[der.campaign == "Exp2", "derived_load_kw"]
    pub_rows.append({"field": "thermal load (derived)", "README range": "[27, 178] kW",
                     "observed in Exp2.nc": f"[{_fmt(e2_load.min(), 1)}, {_fmt(e2_load.max(), 1)}] kW"})
    pub = pd.DataFrame(pub_rows)

    # ---- flags --------------------------------------------------------------------
    flag_counts = []
    for f, desc in w.FLAG_DEFINITIONS.items():
        col = flags[f]
        hit = col != "" if f == "outside_declared_valid_range" else col.astype(bool)
        per = {c: int(hit[flags.campaign == c].sum()) for c in w.CAMPAIGN_FILES}
        flag_counts.append({"flag": f"`{f}`", "definition": desc, **per, "total": int(hit.sum())})
    flag_counts = pd.DataFrame(flag_counts)
    vr_detail = flags.loc[flags.outside_declared_valid_range != "", "outside_declared_valid_range"].value_counts()

    keep = ["complete_row", "campaign", "campaign_row", *w.FIELDS]
    strong = flags[(flags.tout_below_wet_bulb | flags.non_positive_range | flags.tamb_equals_tin
                    | flags.small_approach | flags.consumption_above_heat_equiv | flags.consumption_below_heat_equiv)]
    sus = obs.loc[strong.index, keep].copy()
    for n in w.FIELDS:
        sus[n] = sus[n].map(lambda v: _fmt(v))
    sus["approach_K"] = der.loc[strong.index, "derived_approach_k"].map(_fmt)
    sus["ratio"] = der.loc[strong.index, "derived_consumption_to_heat_equiv_ratio"].map(_fmt)
    sus["flags"] = [", ".join(f for f in w.FLAG_DEFINITIONS if f not in ("outside_declared_valid_range",
                                                                        "dup_in_other_campaign_file",
                                                                        "dup_within_campaign_file")
                              and bool(strong.loc[i, f])) for i in strong.index]

    multi = sus[sus["flags"].str.count(",") >= 1]
    multi_notes = "\n".join(
        f"* `{r.campaign}` row {r.campaign_row} (`complete_row` {r.complete_row}) carries several flags ({r.flags}): "
        f"Tin {r.Tin}, Tamb {r.Tamb} degC, approach {r.approach_K} K, consumption ratio {r.ratio}. "
        "It should be excluded or justified before any calibration." for r in multi.itertuples()) or "* No row carries more than one plausibility flag."
    dup_e2 = obs[(obs.campaign == "Exp2") & flags.dup_in_other_campaign_file]
    e1_unique = obs[(obs.campaign == "Exp1") & ~flags.dup_in_other_campaign_file]
    load_all = der["derived_load_kw"]
    ratio = der["derived_consumption_to_heat_equiv_ratio"]

    summary = {
        "dataset_doi": prov["doi"], "version": prov["version"], "archive_md5": manifest["archive_md5"],
        "retrieved_utc": prov["retrieved_utc"], "counts": counts,
        "missing_values": {n: int(obs[n].isna().sum()) for n in w.FIELDS},
        "non_finite_values": {n: int((~np.isfinite(obs[n].to_numpy())).sum()) for n in w.FIELDS},
        "ranges": {n: [float(obs[n].min()), float(obs[n].max())] for n in w.FIELDS},
        "derived_load_kw": [float(load_all.min()), float(load_all.max())],
        "flag_totals": {r["flag"].strip("`"): r["total"] for _, r in flag_counts.iterrows()},
        "exp1_unique_rows": int(len(e1_unique)),
        "exp2_rows_also_in_exp1_exp3": dup_e2["campaign_row"].tolist(),
        "synthetic": False,
    }
    (out / "wct_psa_audit_summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    c = counts
    md = f"""# PSA wet cooling tower dataset: data-quality audit (P3.1)

Generated by `python scripts/audit_wct_psa.py` from the original files. Do not edit by hand;
re-run the script. All values are **real experimental measurements** (`synthetic=false`).
Derived quantities are labelled *derived* and are never written back into the records.
No AQUAOPS parameter was fitted or changed.

## 1. Source

| | |
|---|---|
| Dataset | {prov['dataset']} |
| DOI / version | `{prov['doi']}` / {prov['version']} (published {prov['publication_date']}) |
| License | {prov['license']} |
| Archive | `{manifest['archive']}`, {prov['archive']['bytes']} bytes, MD5 `{manifest['archive_md5']}` (matches the record and the order) |
| Retrieved | {prov['retrieved_utc']} (GitHub Actions run of `fetch-wct-psa`; the cloud sandbox cannot reach zenodo.org) |
| Files audited | `Exp1.nc`, `Exp2.nc`, `Exp3.nc`, `Complete.nc` (NetCDF-4/HDF5, SHA-256 checked against `manifest.json`) |

## 2. Structure and observation count

Each file has one dimension `value` and the same seven float32 variables: {", ".join(f"`{n}`" for n in w.FIELDS)}.
There is **no timestamp, no test identifier, no campaign column and no operating-mode field**.
Campaign membership is recovered from the per-campaign files: `Complete.nc` is exactly
`Exp1.nc` + `Exp2.nc` + `Exp3.nc` concatenated in that order (checked value by value).

| File | Rows |
|---|---|
| `Exp1.nc` | {c['rows_per_file']['Exp1']} |
| `Exp2.nc` | {c['rows_per_file']['Exp2']} |
| `Exp3.nc` | {c['rows_per_file']['Exp3']} |
| `Complete.nc` | {c['rows_per_file']['Complete']} |
| distinct rows in `Complete.nc` | {c['distinct_rows_complete']} ({c['exact_duplicate_rows_complete']} exact duplicates) |

**Reconciliation with the published 132 points.** `Complete.nc` holds {c['rows_per_file']['Complete']} rows, not 132.
`Exp2` + `Exp3` = {c['rows_exp2_plus_exp3']} rows, which matches the published count, so the 132 points are most
plausibly campaigns 2 and 3 (this is an inference from the counts; the files do not say so). Further:

* {c['exp1_rows_also_in_exp3']} rows of `Exp1.nc` also appear in `Exp3.nc` (`Exp3.nc` equals the first rows of `Exp1.nc`: {c['exp3_equals_first_rows_of_exp1']}).
  The README says Exp3 tests are "different from the ones taken for experimental campaigns 1 and 2",
  so either the Exp3 rows were also stored in `Exp1.nc`, or the README description is inexact.
* The other {len(e1_unique)} `Exp1.nc` rows form a 4 x 4 grid (flow about 7.9 / 11.8 / 17.8 / 22.2 m3/h
  x fan 25 / 50 / 75 / 100 %), consistent with the water-to-air ratio campaign; the README speaks of
  19 Exp1 tests, which these 16 (or 33) rows do not reproduce.
* `Exp2.nc` row(s) {summary['exp2_rows_also_in_exp1_exp3']} are identical to a row in `Exp1.nc` and `Exp3.nc`,
  so `Exp2` + `Exp3` contain {c['distinct_rows_exp2_plus_exp3']} distinct points.
* The README states that the data span 2019-10-15 to 2023-10-18; individual rows carry no date.

No rows were dropped. The duplicates are flagged (section 5) so that P3.2 can decide which set to use.

## 3. Steady state

The README states that every operating point was accepted as steady state under UNE 13741 and the CTI
acceptance test code, with tests shortened to up to 30 minutes, and that each stored value is the mean
over that window. The files do not contain test durations, standard deviations or the stability checks,
so steady state is **asserted by the publishers and cannot be re-verified from the archive**. Each row
is an independent steady-state point and **not** a time-series sample.

## 4. Missing, invalid and out-of-range values

* Missing values (NaN or masked): {", ".join(f"`{n}` {v}" for n, v in summary['missing_values'].items())}.
  No `_FillValue` attribute is defined.
* Non-finite values: none ({sum(summary['non_finite_values'].values())} in total).
* Values outside the variable's own `valid_range` attribute: {", ".join(f"`{k}` in {v} rows" for k, v in vr_detail.items()) or "none"}.
  All are `q` below 9.8 m3/h, the lower end of the vortex meter range quoted in the README; the README
  itself reports Exp1/Exp2 flows down to about 6 to 8 m3/h. These rows are measured outside the stated
  meter range, so their flow uncertainty is not covered by the quoted +-0.65 % of reading.
* `w_fan` has no `valid_range`; observed values lie within 0-100 %.
* Metadata inconsistencies (recorded, not corrected): the `q_w_lost` attribute `valid_range` is
  [5, 2000] l/h while the README gives the FT-004 paddle wheel range as 0.05-2 m3/h (50-2000 l/h);
  its `uncertainty` attribute says +-0.5 % of full scale while the README says +-0.5 % of full scale
  + 2.5 % of reading. No `q_w_lost` value is below 50 l/h, so the range question does not change any flag.

### Ranges by campaign (original units; min - max, median)

{_md_table(ranges)}

Derived rows use: Stull (2011) wet bulb at sea-level pressure (pressure is not in the dataset);
`rho(Tin)` from `physics.properties.water_density_kg_m3` (FT-001 sits on the hot-water line);
cp = {w.CP_WATER_KJ_KGK} kJ/(kg K); h_fg from `physics.properties.latent_heat_vaporization_kj_kg` at the
mean water temperature; `q_w_lost` in l/h taken as kg/h.

### Campaign 2 against the ranges stated in the README

{_md_table(pub)}

The measured fields agree with the README to its integer rounding. The derived thermal load does not:
the derived minimum over all {c['rows_per_file']['Complete']} rows is {_fmt(load_all.min(), 1)} kW and the maximum
{_fmt(load_all.max(), 1)} kW, against the published 27 to 207 kW. The maximum agrees; the minimum does not.
The article's definition of thermal load (for example a heat-source-side measurement) could not be
checked offline, so this is an **unresolved discrepancy**, not an error attributed to either side.

## 5. Screening flags (nothing removed)

{_md_table(flag_counts)}

Rows with a physical-plausibility flag (duplicates and range-only flags omitted here; all flags per row
are in `wct_psa_observations_flagged.csv`):

{_md_table(sus)}

Notes on the flagged rows:

{multi_notes}
* The high-fan `Exp1` grid rows show consumption above the heat-equivalent evaporation. Plausible causes
  are drift at high air speed, basin-level change during a short test, or the portable outlet-air
  instrumentation period; the archive does not let us tell which.
* No row has `Tout` below the derived wet bulb, and none has `Tout >= Tin`.

## 6. Units and conversions

| Field | Original unit | Normalised for AQUAOPS | Conversion |
|---|---|---|---|
{chr(10).join(f"| `{n}` | {arc.attrs[n]['units']} | {s.normalized_unit} | {s.conversion} |" for n, s in w.FIELD_SPECS.items())}

## 7. Available operating conditions

Ambient dry bulb {_fmt(obs.Tamb.min(),1)} to {_fmt(obs.Tamb.max(),1)} degC and RH {_fmt(obs.HR.min(),1)} to {_fmt(obs.HR.max(),1)} %
(derived wet bulb {_fmt(der.derived_t_wb_stull_c.min(),1)} to {_fmt(der.derived_t_wb_stull_c.max(),1)} degC); inlet water {_fmt(obs.Tin.min(),1)} to
{_fmt(obs.Tin.max(),1)} degC; flow {_fmt(obs.q.min(),1)} to {_fmt(obs.q.max(),1)} m3/h; fan {_fmt(obs.w_fan.min(),0)} to {_fmt(obs.w_fan.max(),0)} %;
water consumption {_fmt(obs.q_w_lost.min(),0)} to {_fmt(obs.q_w_lost.max(),0)} l/h; derived range {_fmt(der.derived_range_k.min(),1)} to
{_fmt(der.derived_range_k.max(),1)} K. One small mechanical-draught tower (Jacir S-1209-A-40-Nue, design 204 kWth)
at one site (Plataforma Solar de Almeria) with demineralised makeup water.

## 8. Limitations

* Single pilot-scale tower (about 0.2 MWth) at one site; AQUAOPS P0 models a 10 MW IT facility.
* No timestamps, so no time-based split by date is possible; any split must be by campaign or test.
* No pressure, wet bulb, airflow, fan power, blowdown, drift, conductivity or basin level.
* What `q_w_lost` contains (evaporation only, or also drift and any blowdown) is not stated.
* Operating mode (wet-only vs. combined with the dry cooler) is not recorded per row.
* Thermal load is not stored and the derived range does not reproduce the published minimum.
* These data describe a cooling tower only. They cannot validate AQUAOPS P1 streaming, leak
  detection, fault classification or any data-centre behaviour.
"""
    (out / "wct_psa_dataset_audit.md").write_text(md)

    hdr = ("Generated by `python scripts/audit_wct_psa.py`; do not edit by hand. Mapping classes: "
           "1 directly comparable, 2 comparable after a documented conversion, 3 derivable from other "
           "measured fields, 4 not represented by AQUAOPS, 5 insufficient evidence for mapping. "
           "n/a marks AQUAOPS quantities that the experiment did not measure.\n\n")
    ddm = dd.copy()
    ddm["field"] = "`" + ddm["field"] + "`"
    ddm["observed range"] = [f"{_fmt(a, 3)} - {_fmt(b, 3)}" for a, b in zip(dd.observed_min, dd.observed_max)]
    ddm = ddm[["field", "description", "physical_quantity", "original_unit", "normalized_unit", "conversion",
               "dtype", "missing", "declared_valid_range", "n_outside_declared_range", "observed range",
               "instrument", "uncertainty", "mapping_status"]]
    (out / "wct_psa_data_dictionary.md").write_text(
        "# PSA wet cooling tower dataset: data dictionary\n\n" + hdr
        + f"Source: `Complete.nc` ({len(obs)} rows; identical to Exp1 + Exp2 + Exp3). Descriptions, units, "
          "valid ranges, instruments and uncertainties are copied from the NetCDF variable attributes; "
          "physical quantity and mapping are AQUAOPS annotations.\n\n" + _md_table(ddm) + "\n")
    cmm = cm.copy()
    (out / "wct_psa_compatibility_matrix.md").write_text(
        "# PSA wet cooling tower dataset: compatibility with the AQUAOPS P0 model\n\n" + hdr
        + "Model sources read: `src/physics/energy.py`, `src/physics/water.py`, `src/physics/properties.py`, "
          "`docs/MODEL.md`, `experiments/p0.yaml`. No model code or parameter was changed.\n\n"
        + _md_table(cmm) + "\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=ROOT / "data" / "raw" / "external" / "wct_psa")
    ap.add_argument("--out", type=Path, default=ROOT / "reports" / "p3")
    a = ap.parse_args(argv)
    s = build(a.raw, a.out)
    print(json.dumps(s["counts"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
