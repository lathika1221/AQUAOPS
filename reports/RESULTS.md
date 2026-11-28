# AQUAOPS P0 results (auto-generated)

> All facility data are **synthetic (synthetic=true)**: a simulated 10 MW IT facility driven by **real** Open-Meteo hourly weather. Nothing here is a real-world validation. Every number below is copied from the CSV files in this folder, produced by `python experiments/run_p0.py --config experiments/p0.yaml`.

> **Test CI is not experiment validation.** The `tests` GitHub workflow runs pytest only; its end-to-end test uses a small analytic fixture, not the cached Open-Meteo data. These results come from a full local run of the experiment command (commit below). The manual `experiment` workflow can reproduce them on GitHub.

* Git commit: `baee63334b8944bc85b364ac9b2dd3b16100a2c1`; config sha256 `cc632b3e2ef0`; seed 20261130; quick mode: False; runtime 412.0 s.
* Splits (time-based): train ['2022-01-01', '2022-12-31 23:00'], validation ['2023-01-01', '2023-12-31 23:00'], test ['2024-01-01', '2024-12-31 23:00'].
* Detector thresholds calibrated on the clean validation year to <= 1.0 false-alarm episodes per 30 days, persistence 3 h.

## Weather provenance

* **phoenix**: Open-Meteo Historical Weather API, model pinned to 'era5' | model `era5` | retrieved 2026-11-28T09:22:29+00:00 | lat 33.5, lon -112.0, elev 333.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0
* **dublin**: Open-Meteo Historical Weather API, model pinned to 'era5' | model `era5` | retrieved 2026-11-28T09:22:30+00:00 | lat 53.25, lon -6.25, elev 11.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0
* **chennai**: Open-Meteo Historical Weather API, model pinned to 'era5' | model `era5` | retrieved 2026-11-28T09:22:31+00:00 | lat 13.0, lon 80.25, elev 12.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0

## Climate comparison (test year 2024)

* `site_wue` = site water usage (makeup / withdrawal, which includes evaporation, blowdown and drift) per kWh of IT energy, following The Green Grid WUE boundary. `consumptive_intensity` = evaporation + drift + leakage per kWh IT (excludes blowdown, which is discharged). They are different metrics.
* `pue_cooling_boundary_proxy` = (IT + modelled cooling power) / IT. It omits UPS, power distribution and other facility overheads, so it is **not** facility PUE.
* `thermally_infeasible_hours`: warm-water hours where T_wb + tower approach exceeds the supply setpoint. The attainable (warmer) supply temperature is used in the simulation, not the setpoint; water and energy figures for such a case describe a plant that is **not meeting its design supply temperature** in those hours.

| site | mode | t_db_mean_c | t_wb_mean_c | t_wb_p99_c | pue_cooling_boundary_proxy | cop_mean | withdrawal_m3 | discharge_m3 | consumption_m3 | site_wue_l_per_kwh_it | consumptive_intensity_l_per_kwh_it | dry_only_hours | thermally_infeasible_hours | supply_shortfall_max_k | supply_shortfall_kelvin_hours |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| phoenix | chiller_tower | 24.5 | 13.4 | 25 | 1.17 | 7.69 | 1.18e+05 | 2.9e+04 | 8.94e+04 | 1.86 | 1.4 | 0 | 0 | 0 | 0 |
| phoenix | warm_water | 24.5 | 13.4 | 25 | 1.03 | n/a | 6.18e+04 | 1.53e+04 | 4.65e+04 | 0.97 | 0.729 | 3415 | 0 | 0 | 0 |
| dublin | chiller_tower | 11.3 | 9.48 | 17.3 | 1.15 | 8.38 | 1.08e+05 | 2.69e+04 | 8.16e+04 | 1.71 | 1.29 | 0 | 0 | 0 | 0 |
| dublin | warm_water | 11.3 | 9.48 | 17.3 | 1.04 | n/a | 241 | 56.7 | 184 | 0.0038 | 0.00291 | 8673 | 0 | 0 | 0 |
| chennai | chiller_tower | 28.8 | 25.6 | 28.8 | 1.23 | 5.2 | 1.24e+05 | 3.08e+04 | 9.32e+04 | 1.96 | 1.47 | 0 | 0 | 0 | 0 |
| chennai | warm_water | 28.8 | 25.6 | 28.8 | 1.03 | n/a | 1.04e+05 | 2.57e+04 | 7.82e+04 | 1.64 | 1.24 | 0 | 364 | 1.9 | 204 |

Full per-year table: `climate_comparison.csv`.

**Thermally infeasible operating hours (all years):**

| site | mode | year | thermally_infeasible_hours | supply_shortfall_max_k | supply_shortfall_mean_k_when_infeasible | supply_shortfall_kelvin_hours |
|---|---|---|---|---|---|---|
| chennai | warm_water | 2022 | 102 | 1.2 | 0.302 | 30.8 |
| chennai | warm_water | 2023 | 271 | 2.3 | 0.516 | 140 |
| chennai | warm_water | 2024 | 364 | 1.9 | 0.561 | 204 |

## False alarms on the clean test year

Thresholds target 1.0 false-alarm episode per 30 days on 2023; below is what was observed on clean 2024 data over all facility realisations (sites x modes x replicates).

| scenario | detector | mean | median | min | max | count |
|---|---|---|---|---|---|---|
| degraded | isolation_forest | 1.4 | 0.861 | 0.082 | 11.6 | 30 |
| degraded | physics_residual | 1.55 | 0.902 | 0 | 6.48 | 30 |
| degraded | static_threshold | 2.22 | 0.451 | 0 | 12.4 | 30 |
| spec_best | isolation_forest | 1.29 | 1.11 | 0.082 | 4.1 | 30 |
| spec_best | physics_residual | 1.03 | 1.15 | 0 | 3.52 | 30 |
| spec_best | static_threshold | 0.97 | 0.902 | 0.082 | 3.03 | 30 |
| typical | isolation_forest | 0.811 | 0.656 | 0 | 2.46 | 30 |
| typical | physics_residual | 1.25 | 0.779 | 0 | 5.16 | 30 |
| typical | static_threshold | 0.967 | 0.861 | 0.082 | 3.61 | 30 |

Observed range over every realisation: 0.00 to 12.38 per 30 days. Per site/mode detail: `false_alarms_summary.csv`.

## Minimum detectable leak (P_d >= 0.9, 72 h leaks)

* `mdl_point_lph`: first crossing of a monotone (isotonic) fit of the detection curve, interpolated.
* `mdl_optimistic_lph` / `mdl_conservative_lph`: smallest tested leak from which the 95 % Wilson upper / lower bound stays at or above the target for every larger tested leak.
* `mdl_status`: `established` (conservative bound reached), `unstable` (only the point or optimistic bound reached: do not quote as a threshold), `not_reached`.
* `pd_at_zero_leak` is the share of no-leak windows that alarmed anyway (false-detection floor).
* **Interval qualification:** the Wilson intervals treat the 200 windows per leak size (40 windows x 5 facility realisations) as independent Bernoulli trials. Windows within one realisation share its sampled plant parameters, sensor biases and the site's 2024 weather, so they are correlated. These are **episode-level binomial intervals conditional on this Monte Carlo design**, not cluster-adjusted uncertainty across a population of facilities, and are likely too narrow for that purpose. More independent realisations and a cluster-aware (by realisation) bootstrap are future work.

### Scenario `spec_best`

| site | mode | detector | mdl_status | mdl_point_lph | mdl_optimistic_lph | mdl_conservative_lph | mdl_point_pct_of_mean_makeup | n_monotonicity_violations | pd_at_zero_leak | fa_clean_test_mean_per_30d | fa_clean_test_max_per_30d |
|---|---|---|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.055 | 1.3 | 1.8 |
| chennai | chiller_tower | physics_residual | established | 366 | 400 | 400 | 2.59 | 1 | 0.045 | 0.803 | 1.39 |
| chennai | chiller_tower | static_threshold | established | 2.02e+03 | 2.4e+03 | 2.4e+03 | 14.3 | 0 | 0.16 | 1.48 | 3.03 |
| chennai | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.01 | 0.361 | 0.738 |
| chennai | warm_water | physics_residual | established | 372 | 400 | 400 | 3.14 | 0 | 0.105 | 0.967 | 1.97 |
| chennai | warm_water | static_threshold | established | 1.54e+03 | 1.6e+03 | 2.4e+03 | 13 | 0 | 0.11 | 1.18 | 1.64 |
| dublin | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.08 | 1.11 | 1.48 |
| dublin | chiller_tower | physics_residual | established | 294 | 300 | 400 | 2.38 | 1 | 0.145 | 1.03 | 1.64 |
| dublin | chiller_tower | static_threshold | established | 1.78e+03 | 1.6e+03 | 2.4e+03 | 14.4 | 0 | 0.1 | 0.738 | 0.902 |
| dublin | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.05 | 0.393 | 0.984 |
| dublin | warm_water | physics_residual | established | 246 | 300 | 300 | 898 | 0 | 0.05 | 0.246 | 0.41 |
| dublin | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.025 | 0.148 | 0.164 |
| phoenix | chiller_tower | isolation_forest | unstable | n/a | 3.2e+03 | n/a | n/a | 1 | 0.14 | 2.64 | 4.1 |
| phoenix | chiller_tower | physics_residual | established | 362 | 400 | 400 | 2.69 | 1 | 0.135 | 1.28 | 1.89 |
| phoenix | chiller_tower | static_threshold | unstable | 3.15e+03 | 3.2e+03 | n/a | 23.4 | 0 | 0.1 | 0.984 | 1.23 |
| phoenix | warm_water | isolation_forest | established | 2.19e+03 | 2.4e+03 | 3.2e+03 | 31.1 | 1 | 0.075 | 1.93 | 2.95 |
| phoenix | warm_water | physics_residual | established | 338 | 400 | 400 | 4.8 | 0 | 0.075 | 1.87 | 3.52 |
| phoenix | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.125 | 1.3 | 2.3 |

### Scenario `typical`

| site | mode | detector | mdl_status | mdl_point_lph | mdl_optimistic_lph | mdl_conservative_lph | mdl_point_pct_of_mean_makeup | n_monotonicity_violations | pd_at_zero_leak | fa_clean_test_mean_per_30d | fa_clean_test_max_per_30d |
|---|---|---|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.09 | 0.787 | 1.48 |
| chennai | chiller_tower | physics_residual | established | 758 | 800 | 1.2e+03 | 5.37 | 0 | 0.075 | 0.984 | 2.46 |
| chennai | chiller_tower | static_threshold | established | 2.13e+03 | 2.4e+03 | 2.4e+03 | 15.1 | 0 | 0.24 | 1.13 | 2.3 |
| chennai | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.005 | 0.393 | 0.738 |
| chennai | warm_water | physics_residual | established | 588 | 600 | 800 | 4.96 | 1 | 0.145 | 2.02 | 4.75 |
| chennai | warm_water | static_threshold | established | 1.52e+03 | 1.6e+03 | 2.4e+03 | 12.8 | 1 | 0.245 | 1.38 | 3.61 |
| dublin | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.055 | 0.541 | 0.738 |
| dublin | chiller_tower | physics_residual | established | 584 | 600 | 800 | 4.73 | 0 | 0.145 | 0.984 | 1.89 |
| dublin | chiller_tower | static_threshold | established | 2.2e+03 | 2.4e+03 | 2.4e+03 | 17.8 | 0 | 0.075 | 0.623 | 0.902 |
| dublin | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.025 | 0.213 | 0.656 |
| dublin | warm_water | physics_residual | established | 374 | 400 | 400 | 1.36e+03 | 1 | 0.05 | 0.311 | 0.574 |
| dublin | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.045 | 0.148 | 0.246 |
| phoenix | chiller_tower | isolation_forest | unstable | n/a | 3.2e+03 | n/a | n/a | 1 | 0.145 | 1.59 | 2.21 |
| phoenix | chiller_tower | physics_residual | established | 728 | 800 | 800 | 5.4 | 1 | 0.15 | 1.31 | 1.72 |
| phoenix | chiller_tower | static_threshold | unstable | 3.02e+03 | 3.2e+03 | n/a | 22.4 | 0 | 0.175 | 1.1 | 2.13 |
| phoenix | warm_water | isolation_forest | unstable | 2.5e+03 | 2.4e+03 | n/a | 35.5 | 1 | 0.13 | 1.34 | 2.46 |
| phoenix | warm_water | physics_residual | established | 736 | 800 | 800 | 10.5 | 0 | 0.1 | 1.9 | 5.16 |
| phoenix | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.09 | 1.43 | 2.05 |

### Scenario `degraded`

| site | mode | detector | mdl_status | mdl_point_lph | mdl_optimistic_lph | mdl_conservative_lph | mdl_point_pct_of_mean_makeup | n_monotonicity_violations | pd_at_zero_leak | fa_clean_test_mean_per_30d | fa_clean_test_max_per_30d |
|---|---|---|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 2 | 0.13 | 1.49 | 3.61 |
| chennai | chiller_tower | physics_residual | established | 2.2e+03 | 2.4e+03 | 2.4e+03 | 15.6 | 1 | 0.1 | 1.66 | 3.69 |
| chennai | chiller_tower | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.055 | 0.689 | 2.54 |
| chennai | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 1 | 0.025 | 0.525 | 1.15 |
| chennai | warm_water | physics_residual | established | 1.94e+03 | 2.4e+03 | 2.4e+03 | 16.4 | 1 | 0.07 | 2.26 | 5.66 |
| chennai | warm_water | static_threshold | established | 2.16e+03 | 2.4e+03 | 2.4e+03 | 18.2 | 0 | 0.31 | 3.98 | 10.7 |
| dublin | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.035 | 0.951 | 2.3 |
| dublin | chiller_tower | physics_residual | established | 1.43e+03 | 1.6e+03 | 1.6e+03 | 11.6 | 0 | 0.1 | 1.75 | 3.69 |
| dublin | chiller_tower | static_threshold | established | 2.31e+03 | 2.4e+03 | 3.2e+03 | 18.7 | 0 | 0.185 | 2.51 | 11.5 |
| dublin | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.035 | 0.426 | 1.07 |
| dublin | warm_water | physics_residual | established | 692 | 800 | 800 | 2.53e+03 | 0 | 0.035 | 0.361 | 0.656 |
| dublin | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.02 | 0.115 | 0.164 |
| phoenix | chiller_tower | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 0 | 0.08 | 1.66 | 2.21 |
| phoenix | chiller_tower | physics_residual | established | 1.9e+03 | 2.4e+03 | 2.4e+03 | 14.1 | 0 | 0.065 | 0.803 | 1.48 |
| phoenix | chiller_tower | static_threshold | unstable | 2.93e+03 | 2.4e+03 | n/a | 21.8 | 0 | 0.32 | 0.984 | 2.54 |
| phoenix | warm_water | isolation_forest | not_reached | n/a | n/a | n/a | n/a | 1 | 0.095 | 3.38 | 11.6 |
| phoenix | warm_water | physics_residual | established | 1.64e+03 | 1.6e+03 | 2.4e+03 | 23.3 | 0 | 0.085 | 2.44 | 6.48 |
| phoenix | warm_water | static_threshold | not_reached | n/a | n/a | n/a | n/a | 0 | 0.2 | 5.03 | 12.4 |

### Raw detection-probability curves (`typical` scenario, n = 200 windows per point)

| site | mode | detector | 0 L/h | 50 L/h | 100 L/h | 200 L/h | 300 L/h | 400 L/h | 600 L/h | 800 L/h | 1200 L/h | 1600 L/h | 2400 L/h | 3200 L/h |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | 0.09 [0.06, 0.14] | 0.09 [0.05, 0.13] | 0.09 [0.06, 0.14] | 0.10 [0.07, 0.15] | 0.12 [0.08, 0.17] | 0.14 [0.10, 0.19] | 0.29 [0.23, 0.36] | 0.42 [0.36, 0.49] | 0.62 [0.56, 0.69] | 0.68 [0.61, 0.74] | 0.72 [0.66, 0.78] | 0.77 [0.70, 0.82] |
| chennai | chiller_tower | physics_residual | 0.07 [0.05, 0.12] | 0.09 [0.05, 0.13] | 0.09 [0.06, 0.14] | 0.12 [0.08, 0.17] | 0.21 [0.16, 0.28] | 0.41 [0.34, 0.47] | 0.75 [0.69, 0.80] | 0.94 [0.90, 0.97] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] |
| chennai | chiller_tower | static_threshold | 0.24 [0.19, 0.30] | 0.24 [0.19, 0.31] | 0.25 [0.20, 0.31] | 0.27 [0.21, 0.34] | 0.30 [0.24, 0.37] | 0.32 [0.26, 0.39] | 0.39 [0.32, 0.45] | 0.47 [0.41, 0.54] | 0.64 [0.57, 0.70] | 0.80 [0.74, 0.85] | 0.95 [0.91, 0.97] | 1.00 [0.98, 1.00] |
| chennai | warm_water | isolation_forest | 0.01 [0.00, 0.03] | 0.00 [0.00, 0.02] | 0.00 [0.00, 0.02] | 0.00 [0.00, 0.02] | 0.04 [0.02, 0.07] | 0.04 [0.02, 0.07] | 0.07 [0.05, 0.12] | 0.14 [0.10, 0.19] | 0.21 [0.16, 0.27] | 0.28 [0.22, 0.34] | 0.36 [0.30, 0.43] | 0.44 [0.37, 0.51] |
| chennai | warm_water | physics_residual | 0.14 [0.10, 0.20] | 0.14 [0.10, 0.19] | 0.13 [0.09, 0.18] | 0.19 [0.14, 0.25] | 0.35 [0.29, 0.42] | 0.60 [0.53, 0.67] | 0.92 [0.87, 0.95] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] |
| chennai | warm_water | static_threshold | 0.24 [0.19, 0.31] | 0.24 [0.19, 0.31] | 0.24 [0.19, 0.31] | 0.27 [0.21, 0.34] | 0.32 [0.25, 0.38] | 0.38 [0.31, 0.44] | 0.47 [0.40, 0.54] | 0.62 [0.56, 0.69] | 0.81 [0.74, 0.85] | 0.93 [0.88, 0.95] | 1.00 [0.98, 1.00] | 0.99 [0.97, 1.00] |
| dublin | chiller_tower | isolation_forest | 0.06 [0.03, 0.10] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.06 [0.03, 0.10] | 0.06 [0.03, 0.10] | 0.07 [0.05, 0.12] | 0.14 [0.09, 0.19] | 0.28 [0.22, 0.34] | 0.36 [0.30, 0.43] | 0.41 [0.34, 0.48] | 0.52 [0.45, 0.58] | 0.55 [0.48, 0.61] |
| dublin | chiller_tower | physics_residual | 0.14 [0.10, 0.20] | 0.13 [0.09, 0.18] | 0.14 [0.10, 0.19] | 0.23 [0.17, 0.29] | 0.38 [0.31, 0.44] | 0.56 [0.49, 0.63] | 0.93 [0.89, 0.96] | 0.99 [0.96, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] |
| dublin | chiller_tower | static_threshold | 0.07 [0.05, 0.12] | 0.07 [0.05, 0.12] | 0.08 [0.05, 0.13] | 0.09 [0.05, 0.13] | 0.10 [0.07, 0.16] | 0.12 [0.09, 0.18] | 0.20 [0.15, 0.26] | 0.26 [0.20, 0.32] | 0.45 [0.38, 0.52] | 0.70 [0.63, 0.76] | 0.96 [0.93, 0.98] | 0.99 [0.97, 1.00] |
| dublin | warm_water | isolation_forest | 0.03 [0.01, 0.06] | 0.01 [0.01, 0.04] | 0.01 [0.01, 0.04] | 0.02 [0.01, 0.05] | 0.05 [0.03, 0.09] | 0.10 [0.07, 0.16] | 0.14 [0.10, 0.19] | 0.20 [0.15, 0.27] | 0.30 [0.25, 0.37] | 0.38 [0.31, 0.44] | 0.47 [0.40, 0.54] | 0.60 [0.53, 0.67] |
| dublin | warm_water | physics_residual | 0.05 [0.03, 0.09] | 0.04 [0.02, 0.07] | 0.03 [0.01, 0.06] | 0.24 [0.19, 0.30] | 0.64 [0.57, 0.70] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] | 0.99 [0.97, 1.00] |
| dublin | warm_water | static_threshold | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.04 [0.02, 0.08] | 0.06 [0.03, 0.10] | 0.08 [0.05, 0.13] | 0.12 [0.09, 0.18] | 0.17 [0.12, 0.23] |
| phoenix | chiller_tower | isolation_forest | 0.14 [0.10, 0.20] | 0.13 [0.09, 0.18] | 0.14 [0.10, 0.19] | 0.12 [0.09, 0.18] | 0.13 [0.09, 0.18] | 0.15 [0.11, 0.21] | 0.26 [0.20, 0.32] | 0.42 [0.35, 0.49] | 0.65 [0.58, 0.71] | 0.75 [0.69, 0.80] | 0.80 [0.74, 0.85] | 0.87 [0.82, 0.91] |
| phoenix | chiller_tower | physics_residual | 0.15 [0.11, 0.21] | 0.15 [0.11, 0.21] | 0.14 [0.09, 0.19] | 0.23 [0.17, 0.29] | 0.35 [0.29, 0.42] | 0.48 [0.42, 0.55] | 0.82 [0.76, 0.87] | 0.94 [0.90, 0.97] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] |
| phoenix | chiller_tower | static_threshold | 0.17 [0.13, 0.23] | 0.17 [0.13, 0.23] | 0.17 [0.13, 0.23] | 0.20 [0.15, 0.27] | 0.21 [0.16, 0.27] | 0.24 [0.19, 0.30] | 0.29 [0.24, 0.36] | 0.34 [0.27, 0.40] | 0.44 [0.37, 0.51] | 0.53 [0.46, 0.60] | 0.76 [0.70, 0.81] | 0.94 [0.90, 0.97] |
| phoenix | warm_water | isolation_forest | 0.13 [0.09, 0.18] | 0.14 [0.09, 0.19] | 0.12 [0.08, 0.17] | 0.14 [0.10, 0.19] | 0.18 [0.13, 0.24] | 0.24 [0.19, 0.30] | 0.34 [0.28, 0.41] | 0.51 [0.44, 0.58] | 0.69 [0.62, 0.75] | 0.81 [0.75, 0.86] | 0.90 [0.84, 0.93] | 0.94 [0.89, 0.96] |
| phoenix | warm_water | physics_residual | 0.10 [0.07, 0.15] | 0.08 [0.05, 0.13] | 0.08 [0.05, 0.13] | 0.14 [0.10, 0.19] | 0.18 [0.14, 0.24] | 0.33 [0.27, 0.40] | 0.74 [0.68, 0.80] | 0.97 [0.94, 0.99] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] | 1.00 [0.98, 1.00] |
| phoenix | warm_water | static_threshold | 0.09 [0.06, 0.14] | 0.10 [0.06, 0.14] | 0.11 [0.07, 0.16] | 0.12 [0.09, 0.18] | 0.16 [0.12, 0.22] | 0.18 [0.14, 0.24] | 0.27 [0.21, 0.33] | 0.34 [0.27, 0.40] | 0.45 [0.38, 0.52] | 0.60 [0.54, 0.67] | 0.76 [0.69, 0.81] | 0.81 [0.76, 0.86] |

All scenarios: `detection_probability_by_leak.csv`.

## Detection by fault type (fault-labelled test year)

A fault counts as detected only if an alarm episode starts between fault start and 24 h after its end.

| site | mode | detector | fault_type | n_events | detected | mean_delay_h | detection_rate |
|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | leak | 10 | 1 | 31 | 0.1 |
| chennai | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 0 | n/a | 0 |
| chennai | chiller_tower | isolation_forest | stuck_blowdown | 4 | 4 | 11.5 | 1 |
| chennai | chiller_tower | physics_residual | leak | 10 | 9 | 13.6 | 0.9 |
| chennai | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 59 | 1 |
| chennai | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 2 | 1 |
| chennai | chiller_tower | static_threshold | leak | 10 | 7 | 7 | 0.7 |
| chennai | chiller_tower | static_threshold | makeup_meter_drift | 3 | 0 | n/a | 0 |
| chennai | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| chennai | warm_water | isolation_forest | leak | 10 | 5 | 49.2 | 0.5 |
| chennai | warm_water | isolation_forest | makeup_meter_drift | 3 | 1 | 124 | 0.333 |
| chennai | warm_water | isolation_forest | stuck_blowdown | 4 | 4 | 56.8 | 1 |
| chennai | warm_water | physics_residual | leak | 10 | 10 | 16.6 | 1 |
| chennai | warm_water | physics_residual | makeup_meter_drift | 3 | 3 | 19.3 | 1 |
| chennai | warm_water | physics_residual | stuck_blowdown | 4 | 2 | 2 | 0.5 |
| chennai | warm_water | static_threshold | leak | 10 | 9 | 19.1 | 0.9 |
| chennai | warm_water | static_threshold | makeup_meter_drift | 3 | 2 | 36 | 0.667 |
| chennai | warm_water | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| dublin | chiller_tower | isolation_forest | leak | 10 | 3 | 34.3 | 0.3 |
| dublin | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 1 | 49 | 0.333 |
| dublin | chiller_tower | isolation_forest | stuck_blowdown | 4 | 4 | 13.8 | 1 |
| dublin | chiller_tower | physics_residual | leak | 10 | 10 | 4.4 | 1 |
| dublin | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 61.7 | 1 |
| dublin | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 15.2 | 1 |
| dublin | chiller_tower | static_threshold | leak | 10 | 3 | 9 | 0.3 |
| dublin | chiller_tower | static_threshold | makeup_meter_drift | 3 | 1 | 46 | 0.333 |
| dublin | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| dublin | warm_water | isolation_forest | leak | 10 | 8 | 18 | 0.8 |
| dublin | warm_water | isolation_forest | makeup_meter_drift | 3 | 0 | n/a | 0 |
| dublin | warm_water | isolation_forest | stuck_blowdown | 4 | 2 | 8 | 0.5 |
| dublin | warm_water | physics_residual | leak | 10 | 10 | 17 | 1 |
| dublin | warm_water | physics_residual | makeup_meter_drift | 3 | 0 | n/a | 0 |
| dublin | warm_water | physics_residual | stuck_blowdown | 4 | 2 | 32.5 | 0.5 |
| dublin | warm_water | static_threshold | leak | 10 | 0 | n/a | 0 |
| dublin | warm_water | static_threshold | makeup_meter_drift | 3 | 0 | n/a | 0 |
| dublin | warm_water | static_threshold | stuck_blowdown | 4 | 1 | 11 | 0.25 |
| phoenix | chiller_tower | isolation_forest | leak | 10 | 3 | 27.3 | 0.3 |
| phoenix | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 1 | 129 | 0.333 |
| phoenix | chiller_tower | isolation_forest | stuck_blowdown | 4 | 4 | 23.5 | 1 |
| phoenix | chiller_tower | physics_residual | leak | 10 | 9 | 8.44 | 0.9 |
| phoenix | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 45.7 | 1 |
| phoenix | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 2 | 1 |
| phoenix | chiller_tower | static_threshold | leak | 10 | 4 | 37 | 0.4 |
| phoenix | chiller_tower | static_threshold | makeup_meter_drift | 3 | 1 | 75 | 0.333 |
| phoenix | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| phoenix | warm_water | isolation_forest | leak | 10 | 7 | 27.6 | 0.7 |
| phoenix | warm_water | isolation_forest | makeup_meter_drift | 3 | 2 | 59.5 | 0.667 |
| phoenix | warm_water | isolation_forest | stuck_blowdown | 4 | 3 | 11 | 0.75 |
| phoenix | warm_water | physics_residual | leak | 10 | 9 | 10.8 | 0.9 |
| phoenix | warm_water | physics_residual | makeup_meter_drift | 3 | 3 | 96 | 1 |
| phoenix | warm_water | physics_residual | stuck_blowdown | 4 | 4 | 4.75 | 1 |
| phoenix | warm_water | static_threshold | leak | 10 | 7 | 15.7 | 0.7 |
| phoenix | warm_water | static_threshold | makeup_meter_drift | 3 | 2 | 80 | 0.667 |
| phoenix | warm_water | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |

### Alarms during normal fan-staging events

| site | mode | detector | n_normal_events | alarmed_during |
|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | 4 | 0 |
| chennai | chiller_tower | physics_residual | 4 | 2 |
| chennai | chiller_tower | static_threshold | 4 | 1 |
| chennai | warm_water | isolation_forest | 4 | 0 |
| chennai | warm_water | physics_residual | 4 | 2 |
| chennai | warm_water | static_threshold | 4 | 0 |
| dublin | chiller_tower | isolation_forest | 4 | 0 |
| dublin | chiller_tower | physics_residual | 4 | 2 |
| dublin | chiller_tower | static_threshold | 4 | 0 |
| dublin | warm_water | isolation_forest | 4 | 0 |
| dublin | warm_water | physics_residual | 4 | 0 |
| dublin | warm_water | static_threshold | 4 | 0 |
| phoenix | chiller_tower | isolation_forest | 4 | 0 |
| phoenix | chiller_tower | physics_residual | 4 | 3 |
| phoenix | chiller_tower | static_threshold | 4 | 0 |
| phoenix | warm_water | isolation_forest | 4 | 0 |
| phoenix | warm_water | physics_residual | 4 | 0 |
| phoenix | warm_water | static_threshold | 4 | 1 |

### Hour-level metrics on the fault-labelled test year

Hour-level recall is low by construction for slow faults; event-level rates above are the primary measure.

| site | mode | detector | precision | recall | fpr | precision_excl_recovery | fpr_excl_recovery | false_alarms_per_30d |
|---|---|---|---|---|---|---|---|---|
| phoenix | chiller_tower | static_threshold | 0.644 | 0.0314 | 0.00357 | 0.758 | 0.00314 | 0.733 |
| phoenix | chiller_tower | physics_residual | 0.667 | 0.7 | 0.0716 | 0.964 | 0.00817 | 3.98 |
| phoenix | chiller_tower | isolation_forest | 0.462 | 0.112 | 0.0269 | 0.884 | 0.00461 | 1.36 |
| phoenix | warm_water | static_threshold | 0.84 | 0.142 | 0.00548 | 0.917 | 0.00387 | 1.36 |
| phoenix | warm_water | physics_residual | 0.884 | 0.587 | 0.0156 | 0.988 | 0.00224 | 0.731 |
| phoenix | warm_water | isolation_forest | 0.766 | 0.148 | 0.00918 | 0.973 | 0.00122 | 1.04 |
| dublin | chiller_tower | static_threshold | 0.963 | 0.02 | 0.000134 | 0.963 | 0.000206 | 0.102 |
| dublin | chiller_tower | physics_residual | 0.619 | 0.731 | 0.0783 | 0.889 | 0.0245 | 4.48 |
| dublin | chiller_tower | isolation_forest | 0.678 | 0.0953 | 0.00788 | 0.976 | 0.000617 | 0.611 |
| dublin | warm_water | static_threshold | 1 | 0.00307 | 0 | 1 | 0 | 0 |
| dublin | warm_water | physics_residual | 0.822 | 0.432 | 0.0163 | 0.935 | 0.00831 | 0.509 |
| dublin | warm_water | isolation_forest | 0.833 | 0.271 | 0.00949 | 0.924 | 0.00618 | 0.611 |
| chennai | chiller_tower | static_threshold | 0.68 | 0.109 | 0.0112 | 0.726 | 0.0139 | 2.44 |
| chennai | chiller_tower | physics_residual | 0.745 | 0.787 | 0.0593 | 0.977 | 0.00639 | 2.97 |
| chennai | chiller_tower | isolation_forest | 0.759 | 0.0259 | 0.00181 | 0.82 | 0.00192 | 0.212 |
| chennai | warm_water | static_threshold | 0.887 | 0.174 | 0.00555 | 0.933 | 0.00475 | 1.31 |
| chennai | warm_water | physics_residual | 0.516 | 0.836 | 0.196 | 0.72 | 0.123 | 10 |
| chennai | warm_water | isolation_forest | 0.384 | 0.0301 | 0.0121 | 0.815 | 0.00259 | 1.31 |

`*_excl_recovery` drops the 168 h after each fault ends (basin chemistry is still returning to setpoint, so alarms there are physically explainable but labelled normal).

### Where false-positive hours fall (fault-labelled test year)

| site | mode | detector | fp_hours | fp_in_normal_event | fp_in_post_fault_recovery | fp_elsewhere |
|---|---|---|---|---|---|---|
| phoenix | chiller_tower | static_threshold | 26 | 0 | 11 | 15 |
| phoenix | chiller_tower | physics_residual | 522 | 58 | 434 | 30 |
| phoenix | chiller_tower | isolation_forest | 196 | 0 | 174 | 22 |
| phoenix | warm_water | static_threshold | 40 | 3 | 21 | 16 |
| phoenix | warm_water | physics_residual | 114 | 0 | 103 | 11 |
| phoenix | warm_water | isolation_forest | 67 | 0 | 61 | 6 |
| dublin | chiller_tower | static_threshold | 1 | 0 | 0 | 1 |
| dublin | chiller_tower | physics_residual | 586 | 51 | 467 | 68 |
| dublin | chiller_tower | isolation_forest | 59 | 0 | 56 | 3 |
| dublin | warm_water | static_threshold | 0 | 0 | 0 | 0 |
| dublin | warm_water | physics_residual | 122 | 0 | 83 | 39 |
| dublin | warm_water | isolation_forest | 71 | 0 | 42 | 29 |
| chennai | chiller_tower | static_threshold | 81 | 0 | 16 | 65 |
| chennai | chiller_tower | physics_residual | 427 | 18 | 397 | 12 |
| chennai | chiller_tower | isolation_forest | 13 | 0 | 4 | 9 |
| chennai | warm_water | static_threshold | 39 | 0 | 17 | 22 |
| chennai | warm_water | physics_residual | 1380 | 52 | 808 | 520 |
| chennai | warm_water | isolation_forest | 85 | 0 | 73 | 12 |

## Forecast performance (clean test year, makeup water)

MAPE is computed only over hours with actual makeup >= 0.5 m3/h (`mape_hour_coverage` = share of hours included).

| site | mode | horizon_h | model | mae_m3h | mape_pct | mape_hour_coverage | wape_pct | mean_actual_m3h |
|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | 1 | persistence | 0.321 | 2.28 | 1 | 2.27 | 14.1 |
| chennai | chiller_tower | 1 | physics | 0.372 | 2.64 | 1 | 2.63 | 14.1 |
| chennai | chiller_tower | 1 | physics_residual | 0.305 | 2.17 | 1 | 2.16 | 14.1 |
| chennai | chiller_tower | 3 | persistence | 0.72 | 5.12 | 1 | 5.1 | 14.1 |
| chennai | chiller_tower | 3 | physics | 0.648 | 4.61 | 1 | 4.59 | 14.1 |
| chennai | chiller_tower | 3 | physics_residual | 0.646 | 4.6 | 1 | 4.57 | 14.1 |
| chennai | chiller_tower | 6 | persistence | 1.27 | 9.04 | 1 | 8.98 | 14.1 |
| chennai | chiller_tower | 6 | physics | 1.12 | 7.99 | 1 | 7.94 | 14.1 |
| chennai | chiller_tower | 6 | physics_residual | 1.12 | 7.96 | 1 | 7.9 | 14.1 |
| chennai | warm_water | 1 | persistence | 0.262 | 2.27 | 1 | 2.25 | 11.6 |
| chennai | warm_water | 1 | physics | 0.33 | 2.89 | 1 | 2.83 | 11.6 |
| chennai | warm_water | 1 | physics_residual | 0.254 | 2.2 | 1 | 2.18 | 11.6 |
| chennai | warm_water | 3 | persistence | 0.588 | 5.09 | 1 | 5.06 | 11.6 |
| chennai | warm_water | 3 | physics | 0.558 | 4.87 | 1 | 4.79 | 11.6 |
| chennai | warm_water | 3 | physics_residual | 0.547 | 4.75 | 1 | 4.7 | 11.6 |
| chennai | warm_water | 6 | persistence | 1.03 | 8.93 | 1 | 8.87 | 11.6 |
| chennai | warm_water | 6 | physics | 0.955 | 8.34 | 1 | 8.21 | 11.6 |
| chennai | warm_water | 6 | physics_residual | 0.951 | 8.26 | 1 | 8.18 | 11.6 |
| dublin | chiller_tower | 1 | persistence | 0.279 | 2.27 | 1 | 2.26 | 12.4 |
| dublin | chiller_tower | 1 | physics | 0.363 | 2.97 | 1 | 2.94 | 12.4 |
| dublin | chiller_tower | 1 | physics_residual | 0.265 | 2.16 | 1 | 2.14 | 12.4 |
| dublin | chiller_tower | 3 | persistence | 0.635 | 5.16 | 1 | 5.13 | 12.4 |
| dublin | chiller_tower | 3 | physics | 0.598 | 4.9 | 1 | 4.83 | 12.4 |
| dublin | chiller_tower | 3 | physics_residual | 0.567 | 4.62 | 1 | 4.58 | 12.4 |
| dublin | chiller_tower | 6 | persistence | 1.12 | 9.1 | 1 | 9.04 | 12.4 |
| dublin | chiller_tower | 6 | physics | 1.01 | 8.31 | 1 | 8.19 | 12.4 |
| dublin | chiller_tower | 6 | physics_residual | 0.98 | 7.99 | 1 | 7.92 | 12.4 |
| dublin | warm_water | 1 | persistence | 0.0101 | 42.9 | 0.011 | 37.9 | 0.0266 |
| dublin | warm_water | 1 | physics | 0.047 | 66.2 | 0.011 | 177 | 0.0266 |
| dublin | warm_water | 1 | physics_residual | 0.017 | 67.7 | 0.011 | 64 | 0.0266 |
| dublin | warm_water | 3 | persistence | 0.0259 | 87.6 | 0.011 | 97.6 | 0.0266 |
| dublin | warm_water | 3 | physics | 0.0565 | 81 | 0.011 | 213 | 0.0266 |
| dublin | warm_water | 3 | physics_residual | 0.0281 | 79.8 | 0.011 | 106 | 0.0266 |
| dublin | warm_water | 6 | persistence | 0.0387 | 128 | 0.0111 | 146 | 0.0266 |
| dublin | warm_water | 6 | physics | 0.0687 | 104 | 0.0111 | 259 | 0.0266 |
| dublin | warm_water | 6 | physics_residual | 0.0419 | 100 | 0.0111 | 158 | 0.0266 |
| phoenix | chiller_tower | 1 | persistence | 0.339 | 2.59 | 1 | 2.58 | 13.2 |
| phoenix | chiller_tower | 1 | physics | 0.499 | 3.87 | 1 | 3.79 | 13.2 |
| phoenix | chiller_tower | 1 | physics_residual | 0.28 | 2.14 | 1 | 2.13 | 13.2 |
| phoenix | chiller_tower | 3 | persistence | 0.815 | 6.22 | 1 | 6.19 | 13.2 |
| phoenix | chiller_tower | 3 | physics | 0.701 | 5.45 | 1 | 5.32 | 13.2 |
| phoenix | chiller_tower | 3 | physics_residual | 0.562 | 4.3 | 1 | 4.27 | 13.2 |
| phoenix | chiller_tower | 6 | persistence | 1.46 | 11.1 | 1 | 11.1 | 13.2 |
| phoenix | chiller_tower | 6 | physics | 1.1 | 8.55 | 1 | 8.34 | 13.2 |
| phoenix | chiller_tower | 6 | physics_residual | 0.953 | 7.3 | 1 | 7.24 | 13.2 |
| phoenix | warm_water | 1 | persistence | 0.48 | 13.9 | 0.748 | 6.73 | 7.14 |
| phoenix | warm_water | 1 | physics | 0.697 | 16.7 | 0.748 | 9.76 | 7.14 |
| phoenix | warm_water | 1 | physics_residual | 0.315 | 8.02 | 0.748 | 4.41 | 7.14 |
| phoenix | warm_water | 3 | persistence | 1.29 | 44.5 | 0.748 | 18.1 | 7.14 |
| phoenix | warm_water | 3 | physics | 0.833 | 19.6 | 0.748 | 11.7 | 7.14 |
| phoenix | warm_water | 3 | physics_residual | 0.576 | 15.6 | 0.748 | 8.06 | 7.14 |
| phoenix | warm_water | 6 | persistence | 2.26 | 86.8 | 0.749 | 31.7 | 7.14 |
| phoenix | warm_water | 6 | physics | 1.07 | 24.1 | 0.749 | 15 | 7.14 |
| phoenix | warm_water | 6 | physics_residual | 0.892 | 25.6 | 0.749 | 12.5 | 7.14 |

## Figures

* `figures/water_balance_residual_<site>.png`
* `figures/detection_probability_vs_leak.png` (shaded = 95 % Wilson interval)
* `figures/sensitivity_mdl_by_scenario.png` (bar = optimistic to conservative MDL bracket)

## Limitations

See `docs/LIMITATIONS.md`.
