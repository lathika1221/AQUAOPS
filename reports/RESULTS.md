# AQUAOPS P0 results (auto-generated)

> All facility data are **synthetic (synthetic=true)**: a simulated 10 MW IT facility driven by **real** Open-Meteo hourly weather. Nothing here is a real-world validation. Every number below is copied from the CSV files in this folder, produced by `python experiments/run_p0.py --config experiments/p0.yaml`.

* Git commit: `963dd7c24f5771aee82e4480a354a9037f381c63`; config sha256 `fb0784cff43b`; seed 20261130; quick mode: False; runtime 382.9 s.
* Splits (time-based): train ['2022-01-01', '2022-12-31 23:00'], validation ['2023-01-01', '2023-12-31 23:00'], test ['2024-01-01', '2024-12-31 23:00'].
* Detector thresholds calibrated on the clean validation year to <= 1.0 false-alarm episodes per 30 days, persistence 3 h.

## Weather provenance

* **phoenix**: Open-Meteo Historical Weather API (reanalysis based, e.g. ERA5) | retrieved 2026-11-28T08:08:29+00:00 | lat 33.427063, lon -112.02719, elev 333.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0
* **dublin**: Open-Meteo Historical Weather API (reanalysis based, e.g. ERA5) | retrieved 2026-11-28T08:08:29+00:00 | lat 53.391914, lon -6.171417, elev 11.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0
* **chennai**: Open-Meteo Historical Weather API (reanalysis based, e.g. ERA5) | retrieved 2026-11-28T08:08:30+00:00 | lat 13.110721, lon 80.2459, elev 12.0 m | tz GMT | {'start': '2022-01-01', 'end': '2024-12-31'} | wet bulb: open-meteo:wet_bulb_temperature_2m | interpolated hours: 0

## Climate comparison (test year 2024)

| site | mode | t_db_mean_c | t_wb_mean_c | t_wb_p99_c | pue_energy_weighted | cop_mean | withdrawal_m3 | discharge_m3 | consumption_m3 | wue_consumption_l_per_kwh_it | dry_only_hours | supply_setpoint_exceeded_hours |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| phoenix | chiller_tower | 24 | 12.9 | 24.2 | 1.16 | 7.75 | 1.18e+05 | 2.88e+04 | 8.89e+04 | 1.39 | 0 | 0 |
| phoenix | warm_water | 24 | 12.9 | 24.2 | 1.03 | n/a | 5.92e+04 | 1.47e+04 | 4.45e+04 | 0.698 | 3585 | 0 |
| dublin | chiller_tower | 11.1 | 8.96 | 16.9 | 1.15 | 8.4 | 1.08e+05 | 2.69e+04 | 8.14e+04 | 1.29 | 0 | 0 |
| dublin | warm_water | 11.1 | 8.96 | 16.9 | 1.04 | n/a | 287 | 70.2 | 217 | 0.00342 | 8683 | 0 |
| chennai | chiller_tower | 28.4 | 24.8 | 28.7 | 1.22 | 5.35 | 1.23e+05 | 3.06e+04 | 9.24e+04 | 1.46 | 0 | 0 |
| chennai | warm_water | 28.4 | 24.8 | 28.7 | 1.03 | n/a | 1.02e+05 | 2.53e+04 | 7.7e+04 | 1.22 | 0 | 214 |

Full per-year table: `climate_comparison.csv`.

## Minimum detectable leak (P_d >= 0.9, 72 h leaks)

`n/a` means the target was not reached within the tested grid (max shown). `pd_at_zero_leak` is the share of no-leak windows that alarmed anyway (the false-detection floor).

| site | mode | scenario | detector | mdl_lph | mdl_pct_of_mean_makeup | pd_at_zero_leak | fa_achieved_clean_test_per_30d | max_leak_tested_lph |
|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | degraded | isolation_forest | n/a | n/a | 0.13 | 1.62 | 3.2e+03 |
| chennai | chiller_tower | degraded | physics_residual | 2.2e+03 | 15.7 | 0.095 | 1.64 | 3.2e+03 |
| chennai | chiller_tower | degraded | static_threshold | n/a | n/a | 0.06 | 0.639 | 3.2e+03 |
| chennai | chiller_tower | spec_best | isolation_forest | n/a | n/a | 0.065 | 1.52 | 3.2e+03 |
| chennai | chiller_tower | spec_best | physics_residual | 366 | 2.61 | 0.04 | 0.787 | 3.2e+03 |
| chennai | chiller_tower | spec_best | static_threshold | 2.09e+03 | 14.9 | 0.18 | 1.51 | 3.2e+03 |
| chennai | chiller_tower | typical | isolation_forest | n/a | n/a | 0.1 | 0.918 | 3.2e+03 |
| chennai | chiller_tower | typical | physics_residual | 759 | 5.42 | 0.07 | 0.951 | 3.2e+03 |
| chennai | chiller_tower | typical | static_threshold | 2.13e+03 | 15.2 | 0.215 | 1.31 | 3.2e+03 |
| chennai | warm_water | degraded | isolation_forest | n/a | n/a | 0.005 | 0.295 | 3.2e+03 |
| chennai | warm_water | degraded | physics_residual | 2.01e+03 | 17.3 | 0.085 | 2.18 | 3.2e+03 |
| chennai | warm_water | degraded | static_threshold | 2.18e+03 | 18.7 | 0.31 | 3.8 | 3.2e+03 |
| chennai | warm_water | spec_best | isolation_forest | n/a | n/a | 0.005 | 0.23 | 3.2e+03 |
| chennai | warm_water | spec_best | physics_residual | 361 | 3.1 | 0.105 | 1.26 | 3.2e+03 |
| chennai | warm_water | spec_best | static_threshold | 1.52e+03 | 13 | 0.1 | 1.33 | 3.2e+03 |
| chennai | warm_water | typical | isolation_forest | n/a | n/a | 0.005 | 0.295 | 3.2e+03 |
| chennai | warm_water | typical | physics_residual | 597 | 5.12 | 0.14 | 2.21 | 3.2e+03 |
| chennai | warm_water | typical | static_threshold | 1.51e+03 | 13 | 0.22 | 1.41 | 3.2e+03 |
| dublin | chiller_tower | degraded | isolation_forest | n/a | n/a | 0.04 | 1.2 | 3.2e+03 |
| dublin | chiller_tower | degraded | physics_residual | 1.43e+03 | 11.6 | 0.11 | 1.67 | 3.2e+03 |
| dublin | chiller_tower | degraded | static_threshold | 2.27e+03 | 18.4 | 0.215 | 2.84 | 3.2e+03 |
| dublin | chiller_tower | spec_best | isolation_forest | n/a | n/a | 0.1 | 1.31 | 3.2e+03 |
| dublin | chiller_tower | spec_best | physics_residual | 292 | 2.37 | 0.15 | 1.03 | 3.2e+03 |
| dublin | chiller_tower | spec_best | static_threshold | 1.67e+03 | 13.6 | 0.1 | 0.787 | 3.2e+03 |
| dublin | chiller_tower | typical | isolation_forest | n/a | n/a | 0.075 | 0.705 | 3.2e+03 |
| dublin | chiller_tower | typical | physics_residual | 581 | 4.71 | 0.15 | 1.03 | 3.2e+03 |
| dublin | chiller_tower | typical | static_threshold | 2.15e+03 | 17.4 | 0.085 | 0.705 | 3.2e+03 |
| dublin | warm_water | degraded | isolation_forest | n/a | n/a | 0.055 | 0.656 | 3.2e+03 |
| dublin | warm_water | degraded | physics_residual | 564 | 1.73e+03 | 0.045 | 0.607 | 3.2e+03 |
| dublin | warm_water | degraded | static_threshold | 3.04e+03 | 9.32e+03 | 0.06 | 0.525 | 3.2e+03 |
| dublin | warm_water | spec_best | isolation_forest | 2.08e+03 | 6.37e+03 | 0.085 | 0.607 | 3.2e+03 |
| dublin | warm_water | spec_best | physics_residual | 246 | 753 | 0.07 | 0.59 | 3.2e+03 |
| dublin | warm_water | spec_best | static_threshold | 2.31e+03 | 7.07e+03 | 0.09 | 0.541 | 3.2e+03 |
| dublin | warm_water | typical | isolation_forest | n/a | n/a | 0.105 | 0.656 | 3.2e+03 |
| dublin | warm_water | typical | physics_residual | 350 | 1.07e+03 | 0.07 | 0.443 | 3.2e+03 |
| dublin | warm_water | typical | static_threshold | 2.73e+03 | 8.36e+03 | 0.105 | 0.574 | 3.2e+03 |
| phoenix | chiller_tower | degraded | isolation_forest | n/a | n/a | 0.07 | 1.92 | 3.2e+03 |
| phoenix | chiller_tower | degraded | physics_residual | 1.88e+03 | 14 | 0.06 | 0.836 | 3.2e+03 |
| phoenix | chiller_tower | degraded | static_threshold | 2.95e+03 | 22 | 0.325 | 1.02 | 3.2e+03 |
| phoenix | chiller_tower | spec_best | isolation_forest | 2.6e+03 | 19.4 | 0.13 | 2.64 | 3.2e+03 |
| phoenix | chiller_tower | spec_best | physics_residual | 360 | 2.69 | 0.135 | 1.26 | 3.2e+03 |
| phoenix | chiller_tower | spec_best | static_threshold | 3.07e+03 | 22.9 | 0.115 | 1.26 | 3.2e+03 |
| phoenix | chiller_tower | typical | isolation_forest | 2.72e+03 | 20.3 | 0.13 | 1.44 | 3.2e+03 |
| phoenix | chiller_tower | typical | physics_residual | 723 | 5.4 | 0.16 | 1.34 | 3.2e+03 |
| phoenix | chiller_tower | typical | static_threshold | 2.96e+03 | 22.1 | 0.18 | 1.08 | 3.2e+03 |
| phoenix | warm_water | degraded | isolation_forest | n/a | n/a | 0.115 | 3.51 | 3.2e+03 |
| phoenix | warm_water | degraded | physics_residual | 1.55e+03 | 23 | 0.11 | 2.54 | 3.2e+03 |
| phoenix | warm_water | degraded | static_threshold | n/a | n/a | 0.185 | 5.21 | 3.2e+03 |
| phoenix | warm_water | spec_best | isolation_forest | 2.3e+03 | 34.1 | 0.05 | 1.84 | 3.2e+03 |
| phoenix | warm_water | spec_best | physics_residual | 340 | 5.05 | 0.07 | 1.7 | 3.2e+03 |
| phoenix | warm_water | spec_best | static_threshold | n/a | n/a | 0.135 | 1.36 | 3.2e+03 |
| phoenix | warm_water | typical | isolation_forest | 2.67e+03 | 39.6 | 0.155 | 1.61 | 3.2e+03 |
| phoenix | warm_water | typical | physics_residual | 723 | 10.7 | 0.095 | 1.74 | 3.2e+03 |
| phoenix | warm_water | typical | static_threshold | n/a | n/a | 0.115 | 1.56 | 3.2e+03 |

## Detection by fault type (fault-labelled test year)

| site | mode | detector | fault_type | n_events | detected | mean_delay_h | detection_rate |
|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | isolation_forest | leak | 10 | 2 | 21.5 | 0.2 |
| chennai | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 0 | n/a | 0 |
| chennai | chiller_tower | isolation_forest | stuck_blowdown | 4 | 3 | 15.7 | 0.75 |
| chennai | chiller_tower | physics_residual | leak | 10 | 9 | 13.6 | 0.9 |
| chennai | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 59 | 1 |
| chennai | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 2 | 1 |
| chennai | chiller_tower | static_threshold | leak | 10 | 7 | 7 | 0.7 |
| chennai | chiller_tower | static_threshold | makeup_meter_drift | 3 | 0 | n/a | 0 |
| chennai | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| chennai | warm_water | isolation_forest | leak | 10 | 4 | 62.2 | 0.4 |
| chennai | warm_water | isolation_forest | makeup_meter_drift | 3 | 1 | 7 | 0.333 |
| chennai | warm_water | isolation_forest | stuck_blowdown | 4 | 2 | 31.5 | 0.5 |
| chennai | warm_water | physics_residual | leak | 10 | 10 | 16.5 | 1 |
| chennai | warm_water | physics_residual | makeup_meter_drift | 3 | 3 | 19.3 | 1 |
| chennai | warm_water | physics_residual | stuck_blowdown | 4 | 2 | 2 | 0.5 |
| chennai | warm_water | static_threshold | leak | 10 | 8 | 11.6 | 0.8 |
| chennai | warm_water | static_threshold | makeup_meter_drift | 3 | 2 | 48 | 0.667 |
| chennai | warm_water | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| dublin | chiller_tower | isolation_forest | leak | 10 | 3 | 34.3 | 0.3 |
| dublin | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 1 | 50 | 0.333 |
| dublin | chiller_tower | isolation_forest | stuck_blowdown | 4 | 4 | 13 | 1 |
| dublin | chiller_tower | physics_residual | leak | 10 | 10 | 4.4 | 1 |
| dublin | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 61.7 | 1 |
| dublin | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 15.2 | 1 |
| dublin | chiller_tower | static_threshold | leak | 10 | 5 | 6.4 | 0.5 |
| dublin | chiller_tower | static_threshold | makeup_meter_drift | 3 | 1 | 46 | 0.333 |
| dublin | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| dublin | warm_water | isolation_forest | leak | 10 | 10 | 11.3 | 1 |
| dublin | warm_water | isolation_forest | makeup_meter_drift | 3 | 1 | 21 | 0.333 |
| dublin | warm_water | isolation_forest | stuck_blowdown | 4 | 2 | 8 | 0.5 |
| dublin | warm_water | physics_residual | leak | 10 | 10 | 15.9 | 1 |
| dublin | warm_water | physics_residual | makeup_meter_drift | 3 | 1 | 48 | 0.333 |
| dublin | warm_water | physics_residual | stuck_blowdown | 4 | 1 | 2 | 0.25 |
| dublin | warm_water | static_threshold | leak | 10 | 4 | 2 | 0.4 |
| dublin | warm_water | static_threshold | makeup_meter_drift | 3 | 0 | n/a | 0 |
| dublin | warm_water | static_threshold | stuck_blowdown | 4 | 1 | 13 | 0.25 |
| phoenix | chiller_tower | isolation_forest | leak | 10 | 5 | 28.8 | 0.5 |
| phoenix | chiller_tower | isolation_forest | makeup_meter_drift | 3 | 0 | n/a | 0 |
| phoenix | chiller_tower | isolation_forest | stuck_blowdown | 4 | 4 | 25.5 | 1 |
| phoenix | chiller_tower | physics_residual | leak | 10 | 9 | 8.56 | 0.9 |
| phoenix | chiller_tower | physics_residual | makeup_meter_drift | 3 | 3 | 46 | 1 |
| phoenix | chiller_tower | physics_residual | stuck_blowdown | 4 | 4 | 2 | 1 |
| phoenix | chiller_tower | static_threshold | leak | 10 | 4 | 36.8 | 0.4 |
| phoenix | chiller_tower | static_threshold | makeup_meter_drift | 3 | 1 | 75 | 0.333 |
| phoenix | chiller_tower | static_threshold | stuck_blowdown | 4 | 0 | n/a | 0 |
| phoenix | warm_water | isolation_forest | leak | 10 | 6 | 29.8 | 0.6 |
| phoenix | warm_water | isolation_forest | makeup_meter_drift | 3 | 2 | 79.5 | 0.667 |
| phoenix | warm_water | isolation_forest | stuck_blowdown | 4 | 3 | 9.67 | 0.75 |
| phoenix | warm_water | physics_residual | leak | 10 | 9 | 11.1 | 0.9 |
| phoenix | warm_water | physics_residual | makeup_meter_drift | 3 | 3 | 96.3 | 1 |
| phoenix | warm_water | physics_residual | stuck_blowdown | 4 | 4 | 5.75 | 1 |
| phoenix | warm_water | static_threshold | leak | 10 | 6 | 16.7 | 0.6 |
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

Hour-level recall is low by construction for slow faults (alarms need time to accumulate evidence); event-level rates above are the primary measure.

| site | mode | detector | precision | recall | fpr | precision_excl_recovery | fpr_excl_recovery | false_alarms_per_30d |
|---|---|---|---|---|---|---|---|---|
| phoenix | chiller_tower | static_threshold | 0.714 | 0.0301 | 0.00247 | 0.789 | 0.00251 | 0.628 |
| phoenix | chiller_tower | physics_residual | 0.666 | 0.697 | 0.0718 | 0.967 | 0.00754 | 3.77 |
| phoenix | chiller_tower | isolation_forest | 0.464 | 0.102 | 0.0243 | 0.864 | 0.00503 | 1.05 |
| phoenix | warm_water | static_threshold | 0.847 | 0.138 | 0.00507 | 0.915 | 0.00387 | 1.36 |
| phoenix | warm_water | physics_residual | 0.892 | 0.583 | 0.0144 | 0.993 | 0.00122 | 0.627 |
| phoenix | warm_water | isolation_forest | 0.71 | 0.212 | 0.0175 | 0.963 | 0.00244 | 1.46 |
| dublin | chiller_tower | static_threshold | 0.774 | 0.0315 | 0.0016 | 0.774 | 0.00247 | 0.509 |
| dublin | chiller_tower | physics_residual | 0.62 | 0.731 | 0.0778 | 0.888 | 0.0247 | 4.48 |
| dublin | chiller_tower | isolation_forest | 0.557 | 0.12 | 0.0166 | 0.945 | 0.00185 | 0.814 |
| dublin | warm_water | static_threshold | 0.921 | 0.198 | 0.00294 | 0.935 | 0.00384 | 0.611 |
| dublin | warm_water | physics_residual | 0.817 | 0.444 | 0.0172 | 0.941 | 0.00767 | 0.407 |
| dublin | warm_water | isolation_forest | 0.763 | 0.432 | 0.0234 | 0.884 | 0.0158 | 1.22 |
| chennai | chiller_tower | static_threshold | 0.684 | 0.0985 | 0.01 | 0.739 | 0.0117 | 2.23 |
| chennai | chiller_tower | physics_residual | 0.743 | 0.787 | 0.0599 | 0.975 | 0.00682 | 3.07 |
| chennai | chiller_tower | isolation_forest | 0.81 | 0.0297 | 0.00153 | 0.825 | 0.00213 | 0.212 |
| chennai | warm_water | static_threshold | 0.902 | 0.157 | 0.00427 | 0.939 | 0.00388 | 0.979 |
| chennai | warm_water | physics_residual | 0.497 | 0.835 | 0.211 | 0.69 | 0.143 | 13.3 |
| chennai | warm_water | isolation_forest | 0.458 | 0.0153 | 0.00456 | 0.818 | 0.00129 | 0.544 |

`*_excl_recovery` drops the 168 h after each fault ends (basin chemistry is still returning to setpoint, so alarms there are physically explainable but labelled normal).

### Where false-positive hours fall (fault-labelled test year)

| site | mode | detector | fp_hours | fp_in_normal_event | fp_in_post_fault_recovery | fp_elsewhere |
|---|---|---|---|---|---|---|
| phoenix | chiller_tower | static_threshold | 18 | 0 | 6 | 12 |
| phoenix | chiller_tower | physics_residual | 523 | 60 | 435 | 28 |
| phoenix | chiller_tower | isolation_forest | 177 | 0 | 153 | 24 |
| phoenix | warm_water | static_threshold | 37 | 3 | 18 | 16 |
| phoenix | warm_water | physics_residual | 105 | 0 | 99 | 6 |
| phoenix | warm_water | isolation_forest | 128 | 0 | 116 | 12 |
| dublin | chiller_tower | static_threshold | 12 | 0 | 0 | 12 |
| dublin | chiller_tower | physics_residual | 582 | 51 | 462 | 69 |
| dublin | chiller_tower | isolation_forest | 124 | 0 | 115 | 9 |
| dublin | warm_water | static_threshold | 22 | 0 | 4 | 18 |
| dublin | warm_water | physics_residual | 129 | 0 | 93 | 36 |
| dublin | warm_water | isolation_forest | 175 | 0 | 101 | 74 |
| chennai | chiller_tower | static_threshold | 72 | 0 | 17 | 55 |
| chennai | chiller_tower | physics_residual | 431 | 20 | 399 | 12 |
| chennai | chiller_tower | isolation_forest | 11 | 0 | 1 | 10 |
| chennai | warm_water | static_threshold | 30 | 0 | 12 | 18 |
| chennai | warm_water | physics_residual | 1484 | 60 | 823 | 601 |
| chennai | warm_water | isolation_forest | 32 | 0 | 26 | 6 |

## Forecast performance (clean test year, makeup water)

MAPE is computed only over hours with actual makeup >= 0.5 m3/h (`mape_hour_coverage` = share of hours included).

| site | mode | horizon_h | model | mae_m3h | mape_pct | mape_hour_coverage | wape_pct | mean_actual_m3h |
|---|---|---|---|---|---|---|---|---|
| chennai | chiller_tower | 1 | persistence | 0.328 | 2.35 | 1 | 2.34 | 14 |
| chennai | chiller_tower | 1 | physics | 0.367 | 2.62 | 1 | 2.62 | 14 |
| chennai | chiller_tower | 1 | physics_residual | 0.303 | 2.17 | 1 | 2.16 | 14 |
| chennai | chiller_tower | 3 | persistence | 0.751 | 5.38 | 1 | 5.36 | 14 |
| chennai | chiller_tower | 3 | physics | 0.638 | 4.58 | 1 | 4.56 | 14 |
| chennai | chiller_tower | 3 | physics_residual | 0.641 | 4.6 | 1 | 4.58 | 14 |
| chennai | chiller_tower | 6 | persistence | 1.33 | 9.51 | 1 | 9.47 | 14 |
| chennai | chiller_tower | 6 | physics | 1.11 | 7.94 | 1 | 7.9 | 14 |
| chennai | chiller_tower | 6 | physics_residual | 1.11 | 7.95 | 1 | 7.9 | 14 |
| chennai | warm_water | 1 | persistence | 0.304 | 2.83 | 1 | 2.65 | 11.5 |
| chennai | warm_water | 1 | physics | 0.346 | 3.17 | 1 | 3.02 | 11.5 |
| chennai | warm_water | 1 | physics_residual | 0.285 | 2.65 | 1 | 2.49 | 11.5 |
| chennai | warm_water | 3 | persistence | 0.693 | 6.36 | 1 | 6.04 | 11.5 |
| chennai | warm_water | 3 | physics | 0.592 | 5.44 | 1 | 5.16 | 11.5 |
| chennai | warm_water | 3 | physics_residual | 0.595 | 5.47 | 1 | 5.2 | 11.5 |
| chennai | warm_water | 6 | persistence | 1.2 | 11 | 1 | 10.5 | 11.5 |
| chennai | warm_water | 6 | physics | 1 | 9.09 | 1 | 8.73 | 11.5 |
| chennai | warm_water | 6 | physics_residual | 1.01 | 9.16 | 1 | 8.83 | 11.5 |
| dublin | chiller_tower | 1 | persistence | 0.279 | 2.27 | 1 | 2.26 | 12.3 |
| dublin | chiller_tower | 1 | physics | 0.362 | 2.96 | 1 | 2.93 | 12.3 |
| dublin | chiller_tower | 1 | physics_residual | 0.265 | 2.16 | 1 | 2.14 | 12.3 |
| dublin | chiller_tower | 3 | persistence | 0.634 | 5.16 | 1 | 5.14 | 12.3 |
| dublin | chiller_tower | 3 | physics | 0.596 | 4.89 | 1 | 4.82 | 12.3 |
| dublin | chiller_tower | 3 | physics_residual | 0.566 | 4.62 | 1 | 4.58 | 12.3 |
| dublin | chiller_tower | 6 | persistence | 1.12 | 9.1 | 1 | 9.05 | 12.4 |
| dublin | chiller_tower | 6 | physics | 1.01 | 8.3 | 1 | 8.18 | 12.4 |
| dublin | chiller_tower | 6 | physics_residual | 0.979 | 8 | 1 | 7.92 | 12.4 |
| dublin | warm_water | 1 | persistence | 0.0136 | 60.9 | 0.0105 | 42.8 | 0.0318 |
| dublin | warm_water | 1 | physics | 0.0464 | 51.6 | 0.0105 | 146 | 0.0318 |
| dublin | warm_water | 1 | physics_residual | 0.0164 | 60.7 | 0.0105 | 51.7 | 0.0318 |
| dublin | warm_water | 3 | persistence | 0.0305 | 97.7 | 0.0105 | 95.9 | 0.0318 |
| dublin | warm_water | 3 | physics | 0.0554 | 75.6 | 0.0105 | 174 | 0.0318 |
| dublin | warm_water | 3 | physics_residual | 0.0262 | 77.3 | 0.0105 | 82.4 | 0.0318 |
| dublin | warm_water | 6 | persistence | 0.0452 | 91.9 | 0.0105 | 142 | 0.0318 |
| dublin | warm_water | 6 | physics | 0.0648 | 105 | 0.0105 | 204 | 0.0318 |
| dublin | warm_water | 6 | physics_residual | 0.037 | 104 | 0.0105 | 116 | 0.0318 |
| phoenix | chiller_tower | 1 | persistence | 0.337 | 2.59 | 1 | 2.57 | 13.1 |
| phoenix | chiller_tower | 1 | physics | 0.496 | 3.87 | 1 | 3.78 | 13.1 |
| phoenix | chiller_tower | 1 | physics_residual | 0.278 | 2.14 | 1 | 2.13 | 13.1 |
| phoenix | chiller_tower | 3 | persistence | 0.806 | 6.18 | 1 | 6.16 | 13.1 |
| phoenix | chiller_tower | 3 | physics | 0.697 | 5.45 | 1 | 5.32 | 13.1 |
| phoenix | chiller_tower | 3 | physics_residual | 0.561 | 4.32 | 1 | 4.28 | 13.1 |
| phoenix | chiller_tower | 6 | persistence | 1.44 | 11 | 1 | 11 | 13.1 |
| phoenix | chiller_tower | 6 | physics | 1.09 | 8.56 | 1 | 8.35 | 13.1 |
| phoenix | chiller_tower | 6 | physics_residual | 0.953 | 7.34 | 1 | 7.28 | 13.1 |
| phoenix | warm_water | 1 | persistence | 0.465 | 14.1 | 0.71 | 6.78 | 6.86 |
| phoenix | warm_water | 1 | physics | 0.665 | 16 | 0.71 | 9.69 | 6.86 |
| phoenix | warm_water | 1 | physics_residual | 0.296 | 7.83 | 0.71 | 4.31 | 6.86 |
| phoenix | warm_water | 3 | persistence | 1.22 | 43.6 | 0.711 | 17.8 | 6.86 |
| phoenix | warm_water | 3 | physics | 0.792 | 18.7 | 0.711 | 11.6 | 6.86 |
| phoenix | warm_water | 3 | physics_residual | 0.543 | 15.1 | 0.711 | 7.91 | 6.86 |
| phoenix | warm_water | 6 | persistence | 2.08 | 81.4 | 0.711 | 30.3 | 6.86 |
| phoenix | warm_water | 6 | physics | 1.03 | 23.6 | 0.711 | 15 | 6.86 |
| phoenix | warm_water | 6 | physics_residual | 0.83 | 24.7 | 0.711 | 12.1 | 6.86 |

## Figures

* `figures/water_balance_residual_<site>.png`
* `figures/detection_probability_vs_leak.png`
* `figures/sensitivity_mdl_by_scenario.png`

## Limitations

See `docs/LIMITATIONS.md`.
