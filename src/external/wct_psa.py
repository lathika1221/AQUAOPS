"""Reader, schema check and data-quality audit for the PSA wet-cooling-tower dataset.

Dataset: Zenodo 10.5281/zenodo.10806201 v1.0.0 (CC BY 4.0), fetched and verified by
``scripts/fetch_wct_psa.py`` into ``data/raw/external/wct_psa/original/``.

The archive holds four NetCDF-4 files with one dimension ``value`` and seven float32
variables: ``Exp1.nc`` (33 rows), ``Exp2.nc`` (115), ``Exp3.nc`` (17) and ``Complete.nc``
(165, the three files concatenated in that order). Each row is one steady-state
operating point (a test of up to 30 min averaged under UNE 13741 / CTI acceptance-test
rules, per the archive README). There are no timestamps, no campaign column and no
per-row stability statistics.

Rules kept here:
* Original values are never modified, dropped or imputed. Rows are only *flagged*.
* Derived quantities (wet bulb, thermal load, heat-equivalent evaporation) are computed
  in separate, clearly named ``derived_*`` columns and never written back as measurements.
* No parameter of the AQUAOPS P0 model is fitted or changed here (no calibration).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from physics.properties import latent_heat_vaporization_kj_kg, water_density_kg_m3
from weather.psychro import stull_wet_bulb_c

CAMPAIGN_FILES = ("Exp1", "Exp2", "Exp3")
COMPLETE_FILE = "Complete"
FIELDS = ("Tin", "Tout", "Tamb", "HR", "q", "w_fan", "q_w_lost")
PUBLISHED_N_POINTS = 132                 # README / article: "A total of 132 steady-state experimental points"
PUBLISHED_LOAD_KW = (27.0, 207.0)        # README / article: thermal loads from 27 kW to 207 kW
CP_WATER_KJ_KGK = 4.186                  # same value as experiments/p0.yaml tower.cp_water_kj_kgk

# Screening thresholds. They flag records for review; nothing is removed because of them.
SMALL_APPROACH_K = 2.0
RATIO_HIGH = 1.2
RATIO_LOW = 0.6

# Mapping classes required by the P3.1 order.
DIRECT, CONVERSION, DERIVABLE, NOT_REPRESENTED, INSUFFICIENT = (
    "1 Directly comparable",
    "2 Comparable after a documented conversion",
    "3 Derivable from other measured fields",
    "4 Not represented by AQUAOPS",
    "5 Insufficient evidence for mapping",
)
# For AQUAOPS quantities the experiment did not measure (the five classes apply to measured fields).
NOT_IN_DATASET = "n/a Not measured in the dataset"


@dataclass(frozen=True)
class FieldSpec:
    """What the archive declares for a variable, plus the AQUAOPS mapping judgement."""

    units: str                   # units attribute expected in the NetCDF file
    quantity: str
    normalized_unit: str
    conversion: str
    mapping: str
    aquaops: str
    rationale: str


FIELD_SPECS: dict[str, FieldSpec] = {
    "Tin": FieldSpec(
        "degC", "Water temperature entering the tower (hot water, TT-001)", "degC", "none (degC)",
        CONVERSION, "tower hot-water temperature = t_cw + range_c (energy.chiller_cop; not a P0 output column)",
        "P0 has no hot-water column; it is t_cw + tower.range_c with a fixed range_c = 5.5 K, so the "
        "comparison is of the derived inlet temperature, not of a modelled state variable."),
    "Tout": FieldSpec(
        "degC", "Water temperature leaving the tower (cold water, TT-006)", "degC", "none (degC)",
        DIRECT, "t_cw: condenser water leaving the tower = max(T_wb + tower_approach_c, min_condenser_water_c)",
        "Same quantity and unit. P0 prescribes it from wet bulb and a fixed approach (4 K); it is not "
        "computed from airflow or load, so a comparison tests the fixed-approach assumption only."),
    "Tamb": FieldSpec(
        "degC", "Ambient dry-bulb air temperature (Pt1000)", "degC", "none (degC)",
        DIRECT, "weather t_db_c (Open-Meteo ERA5 2 m dry bulb)",
        "Same quantity and unit. P0 uses reanalysis grid values, the dataset a local sensor."),
    "HR": FieldSpec(
        "%", "Ambient relative humidity (capacitive sensor)", "%", "none (%)",
        DIRECT, "weather rh_pct",
        "Same quantity and unit (percent, 0-100)."),
    "q": FieldSpec(
        "m3 h-1", "Cooling-water volumetric flow to the tower (vortex meter FT-001)", "kg h-1",
        "kg/h = q [m3/h] * rho(Tin) [kg/m3], rho from physics.properties.water_density_kg_m3",
        CONVERSION, "water.circulation_kg_h = Q_tower / (cp * range_c)",
        "Mass flow after a density conversion. P0 never measures circulation; it infers it from heat "
        "load and a fixed range, so measured q tests that inference, not a P0 sensor."),
    "w_fan": FieldSpec(
        "%", "Tower fan supply-frequency percentage (50 Hz = 100 %)", "%", "none",
        NOT_REPRESENTED, "none (P0 tower_fan power is a kW/kW auxiliary factor with a wet-bulb throttle)",
        "P0 has no fan speed, airflow or water-to-air ratio, and f_evap does not depend on airflow. "
        "Fan power is not derivable from frequency without a fan curve (not in the dataset)."),
    "q_w_lost": FieldSpec(
        "l h-1", "Water consumed by the tower: demineralised makeup flow (paddle wheel FT-004)", "kg h-1",
        "kg/h = q_w_lost [l/h] * rho [kg/l]; makeup temperature not recorded, rho ~ 0.997-1.000 kg/l",
        INSUFFICIENT, "closest: makeup M (= E + B + D + L); E alone only if B, D, L and basin-level change are zero",
        "FT-004 sits on the demineralised makeup line to the basin (archive layout figure). The archive "
        "does not say whether blowdown was closed, how drift was handled, or whether basin level was "
        "constant over each test, so its split into P0's E, B and D cannot be established from the data."),
}


@dataclass(frozen=True)
class ConceptSpec:
    concept: str
    source: str
    mapping: str
    aquaops: str
    rationale: str


# Quantities the order asks about that are not original fields of the archive.
CONCEPTS: tuple[ConceptSpec, ...] = (
    ConceptSpec("Wet-bulb temperature", "derived from Tamb, HR (Stull 2011)", DERIVABLE, "weather t_wb_c",
                "Not measured. Stull (2011) is the same formula P0 uses as fallback; it assumes near sea-level "
                "pressure and pressure is not in the dataset, so derived values carry about +-0.3 K formula "
                "error plus sensor error (HR +-3 %)."),
    ConceptSpec("Tower range (Tin - Tout)", "derived from Tin, Tout", DERIVABLE, "tower.range_c (fixed 5.5 K)",
                "P0 treats range as a constant parameter; the dataset shows it varying per test."),
    ConceptSpec("Tower approach (Tout - T_wb)", "derived from Tout, Tamb, HR", DERIVABLE,
                "chiller/warm_water tower_approach_c (fixed 4 K)",
                "Depends on the derived wet bulb, so inherits its uncertainty."),
    ConceptSpec("Thermal load rejected by the tower", "derived: rho(Tin) * q * cp * (Tin - Tout)", DERIVABLE,
                "EnergyResult.q_tower_kw",
                "Not stored in the archive. The derived range (see audit) does not reproduce the published "
                "27 kW lower bound; the article's load definition was not available offline."),
    ConceptSpec("Air mass flow", "derived: README correlation m_a = -0.0014 f^2 + 0.1743 f - 0.7251",
                NOT_REPRESENTED, "none",
                "Correlation from Exp1 in the README, units of m_a not stated there. AQUAOPS has no airflow."),
    ConceptSpec("Evaporation / evaporated fraction f_evap", "derived only under an assumption on q_w_lost",
                INSUFFICIENT, "water.evaporation_kg_h, evaporative_fraction",
                "Needs q_w_lost = E, which the archive does not establish (see q_w_lost)."),
    ConceptSpec("Fan electrical power", "not in archive", NOT_IN_DATASET, "EnergyResult.p_tower_fan_kw",
                "The README plant figure shows electrical consumption, but no power field is in the files."),
    ConceptSpec("Blowdown, drift, leaks, cycles of concentration, conductivity", "not in archive",
                NOT_IN_DATASET, "basin_dynamics, ideal_blowdown, conductivity",
                "Makeup is demineralised water, so P0's conductivity/CoC control has no counterpart."),
    ConceptSpec("IT load, chiller COP, compressor work, PUE proxy", "not in archive", NOT_IN_DATASET,
                "energy.chiller_tower / warm_water",
                "The heat source is a steam surface condenser fed by a solar field, not IT equipment."),
    ConceptSpec("Time stamp / sampling interval", "not in archive", NOT_IN_DATASET, "hourly time index",
                "Rows are independent steady-state points (campaigns span 2019-10-15 to 2023-10-18 per README). "
                "They are not a time series and cannot test P1 streaming, detection or forecasting."),
    ConceptSpec("Operating mode (wet-only vs series/parallel with dry cooler)", "not in archive", INSUFFICIENT,
                "warm_water dry_fraction",
                "The plant can split flow to an air-cooled exchanger; the files do not record mode per row."),
)


class SchemaError(ValueError):
    """The archive does not have the variables or units this audit was written for."""


def _read_nc(path: Path) -> tuple[pd.DataFrame, dict[str, dict[str, Any]], dict[str, Any]]:
    from netCDF4 import Dataset

    with Dataset(path, "r") as d:
        d.set_auto_mask(False)
        dims = {k: len(v) for k, v in d.dimensions.items()}
        names = list(d.variables)
        if set(names) != set(FIELDS):
            raise SchemaError(f"{path.name}: variables {names} != expected {list(FIELDS)}")
        attrs = {n: {a: d.variables[n].getncattr(a) for a in d.variables[n].ncattrs()} for n in names}
        for n in FIELDS:
            if d.variables[n].dimensions != ("value",):
                raise SchemaError(f"{path.name}:{n} dimensions {d.variables[n].dimensions}")
            if attrs[n].get("units") != FIELD_SPECS[n].units:
                raise SchemaError(f"{path.name}:{n} units {attrs[n].get('units')!r} != {FIELD_SPECS[n].units!r}")
        df = pd.DataFrame({n: np.asarray(d.variables[n][:]) for n in FIELDS})
        glob = {a: d.getncattr(a) for a in d.ncattrs()}
        glob["_dimensions"] = dims
        glob["_dtypes"] = {n: str(d.variables[n].dtype) for n in FIELDS}
    return df, attrs, glob


@dataclass
class Archive:
    campaigns: dict[str, pd.DataFrame]     # original values, file order
    complete: pd.DataFrame
    attrs: dict[str, dict[str, Any]]       # variable attributes (from Complete.nc)
    globals: dict[str, dict[str, Any]]     # global attributes per file


def load_archive(data_dir: Path) -> Archive:
    data_dir = Path(data_dir)
    campaigns, globs = {}, {}
    attrs: dict[str, dict[str, Any]] = {}
    for name in CAMPAIGN_FILES + (COMPLETE_FILE,):
        df, a, g = _read_nc(data_dir / f"{name}.nc")
        globs[name] = g
        if name == COMPLETE_FILE:
            complete, attrs = df, a
        else:
            campaigns[name] = df
    return Archive(campaigns, complete, attrs, globs)


def observations(arc: Archive) -> pd.DataFrame:
    """Complete.nc rows with campaign and source-row labels, after checking it equals Exp1+Exp2+Exp3.

    Campaign membership is not a field in Complete.nc; it is recovered from the
    per-campaign files, which must concatenate to Complete.nc exactly.
    """
    cat = pd.concat([arc.campaigns[c] for c in CAMPAIGN_FILES], ignore_index=True)
    if cat.shape != arc.complete.shape or not np.array_equal(cat.to_numpy(), arc.complete.to_numpy()):
        raise SchemaError("Complete.nc is not Exp1 + Exp2 + Exp3 concatenated in order")
    obs = arc.complete.copy()
    obs.insert(0, "campaign", np.concatenate([[c] * len(arc.campaigns[c]) for c in CAMPAIGN_FILES]))
    obs.insert(1, "campaign_row", np.concatenate([np.arange(len(arc.campaigns[c])) for c in CAMPAIGN_FILES]))
    obs.insert(0, "complete_row", np.arange(len(obs)))
    return obs


def derived(obs: pd.DataFrame) -> pd.DataFrame:
    """Derived diagnostics in float64. Separate from the measurements; never written back."""
    f = {n: obs[n].astype(float) for n in FIELDS}
    out = pd.DataFrame({"complete_row": obs["complete_row"], "campaign": obs["campaign"]})
    out["derived_t_wb_stull_c"] = stull_wet_bulb_c(f["Tamb"], f["HR"])
    out["derived_range_k"] = f["Tin"] - f["Tout"]
    out["derived_approach_k"] = f["Tout"] - out["derived_t_wb_stull_c"]
    out["derived_mass_flow_kg_h"] = f["q"] * water_density_kg_m3(f["Tin"])
    out["derived_load_kw"] = out["derived_mass_flow_kg_h"] / 3600.0 * CP_WATER_KJ_KGK * out["derived_range_k"]
    h_fg = latent_heat_vaporization_kj_kg((f["Tin"] + f["Tout"]) / 2.0)
    out["derived_heat_equiv_evap_kg_h"] = out["derived_load_kw"] * 3600.0 / h_fg
    # q_w_lost in l/h taken as kg/h (rho ~ 1 kg/l); makeup temperature is not recorded.
    out["derived_consumption_to_heat_equiv_ratio"] = f["q_w_lost"] / out["derived_heat_equiv_evap_kg_h"]
    out["derived_air_mass_flow_readme_corr"] = -0.0014 * f["w_fan"] ** 2 + 0.1743 * f["w_fan"] - 0.7251
    return out


FLAG_DEFINITIONS = {
    "dup_in_other_campaign_file": "all 7 values identical to a row of another campaign file",
    "dup_within_campaign_file": "all 7 values identical to another row of the same campaign file",
    "outside_declared_valid_range": "a value outside the variable's NetCDF valid_range attribute (lists fields)",
    "non_positive_range": "Tout >= Tin (tower would not be cooling)",
    "tout_below_wet_bulb": "Tout below the derived Stull wet bulb (physically impossible for an evaporative tower)",
    "small_approach": f"derived approach below {SMALL_APPROACH_K} K (screening; wet bulb is derived)",
    "tamb_equals_tin": "ambient dry bulb exactly equal to inlet water temperature (possible transcription copy)",
    "consumption_above_heat_equiv": f"q_w_lost above {RATIO_HIGH} x heat-equivalent evaporation "
                                    "(more water than the water-side heat could evaporate)",
    "consumption_below_heat_equiv": f"q_w_lost below {RATIO_LOW} x heat-equivalent evaporation",
}


def flag_records(obs: pd.DataFrame, der: pd.DataFrame, attrs: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """Boolean screening flags per row. Rows are never dropped."""
    key = obs[list(FIELDS)].apply(tuple, axis=1)   # exact float32 equality
    fl = pd.DataFrame({"complete_row": obs["complete_row"], "campaign": obs["campaign"]})
    camps_per_key = obs.groupby(key)["campaign"].agg(lambda s: set(s))
    fl["dup_in_other_campaign_file"] = [len(camps_per_key[k]) > 1 for k in key]
    fl["dup_within_campaign_file"] = pd.Series(list(zip(obs["campaign"], key))).duplicated(keep=False).to_numpy()
    outside = []
    for _, r in obs.iterrows():
        bad = [n for n in FIELDS if "valid_range" in attrs[n]
               and not (attrs[n]["valid_range"][0] <= r[n] <= attrs[n]["valid_range"][1])]
        outside.append(",".join(bad))
    fl["outside_declared_valid_range"] = outside
    fl["non_positive_range"] = der["derived_range_k"] <= 0
    fl["tout_below_wet_bulb"] = der["derived_approach_k"] < 0
    fl["small_approach"] = der["derived_approach_k"] < SMALL_APPROACH_K
    fl["tamb_equals_tin"] = obs["Tamb"].to_numpy() == obs["Tin"].to_numpy()
    ratio = der["derived_consumption_to_heat_equiv_ratio"]
    fl["consumption_above_heat_equiv"] = ratio > RATIO_HIGH
    fl["consumption_below_heat_equiv"] = ratio < RATIO_LOW
    bool_cols = [c for c in FLAG_DEFINITIONS if c != "outside_declared_valid_range"]
    fl["n_flags"] = fl[bool_cols].sum(axis=1) + (fl["outside_declared_valid_range"] != "").astype(int)
    return fl


def reconcile_counts(obs: pd.DataFrame) -> dict[str, Any]:
    vals = obs[list(FIELDS)]
    e23 = obs[obs["campaign"].isin(["Exp2", "Exp3"])]
    return {
        "rows_per_file": {c: int((obs["campaign"] == c).sum()) for c in CAMPAIGN_FILES} | {COMPLETE_FILE: len(obs)},
        "complete_equals_concat": True,
        "distinct_rows_complete": int(len(vals.drop_duplicates())),
        "exact_duplicate_rows_complete": int(vals.duplicated().sum()),
        "rows_exp2_plus_exp3": int(len(e23)),
        "distinct_rows_exp2_plus_exp3": int(len(e23[list(FIELDS)].drop_duplicates())),
        "exp1_rows_also_in_exp3": int(obs[obs.campaign == "Exp1"][list(FIELDS)].apply(tuple, axis=1)
                                     .isin(obs[obs.campaign == "Exp3"][list(FIELDS)].apply(tuple, axis=1)).sum()),
        "exp3_equals_first_rows_of_exp1": bool(
            len(obs[obs.campaign == "Exp1"]) >= len(obs[obs.campaign == "Exp3"]) and np.array_equal(
                obs.loc[obs.campaign == "Exp1", list(FIELDS)].to_numpy()[: int((obs.campaign == "Exp3").sum())],
                obs.loc[obs.campaign == "Exp3", list(FIELDS)].to_numpy())),
        "published_points": PUBLISHED_N_POINTS,
    }


def data_dictionary(obs: pd.DataFrame, attrs: dict[str, dict[str, Any]], dtypes: dict[str, str]) -> pd.DataFrame:
    rows = []
    for n in FIELDS:
        s, a, spec = obs[n], attrs[n], FIELD_SPECS[n]
        vr = a.get("valid_range")
        rows.append({
            "field": n,
            "long_name": a.get("long_name", ""),
            "description": a.get("description", ""),
            "physical_quantity": spec.quantity,
            "original_unit": a.get("units", ""),
            "normalized_unit": spec.normalized_unit,
            "conversion": spec.conversion,
            "dtype": dtypes[n],
            "missing": int(s.isna().sum()),
            "non_finite": int((~np.isfinite(s.to_numpy())).sum()),
            "declared_valid_range": "" if vr is None else f"[{vr[0]:g}, {vr[1]:g}]",
            "n_outside_declared_range": 0 if vr is None else int(((s < vr[0]) | (s > vr[1])).sum()),
            "observed_min": float(s.min()),
            "observed_max": float(s.max()),
            "instrument": a.get("instrument", ""),
            "uncertainty": a.get("uncertainty", ""),
            "mapping_status": spec.mapping,
            "aquaops_counterpart": spec.aquaops,
        })
    return pd.DataFrame(rows)


def compatibility_matrix() -> pd.DataFrame:
    rows = [{"item": n, "kind": "measured field", "source": f"original field `{n}`", "mapping_status": s.mapping,
             "aquaops_counterpart": s.aquaops, "rationale": s.rationale} for n, s in FIELD_SPECS.items()]
    rows += [{"item": c.concept, "kind": "concept", "source": c.source, "mapping_status": c.mapping,
              "aquaops_counterpart": c.aquaops, "rationale": c.rationale} for c in CONCEPTS]
    return pd.DataFrame(rows)
