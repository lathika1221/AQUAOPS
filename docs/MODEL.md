# AQUAOPS P0 technical model

All quantities are hourly averages. Power in kW, energy in kWh or kJ, mass flow in kg/h,
volume in L or m3, latent heat in kJ/kg. Conversions are in `src/physics/units.py`
(1 kWh = 3600 kJ; kg to L through the temperature-dependent density of water).

## 1. Energy balance (`src/physics/energy.py`)

| Quantity | Definition |
|---|---|
| IT electrical power `P_IT` | synthetic load: mean utilisation + diurnal + weekday pattern + AR(1) noise, clipped to 30-100 % of 10 MW |
| IT heat `Q_IT` | `= P_IT` (all electrical power ends up as heat) |
| Cooling-loop load `Q_cool` | `capture*Q_IT + P_chw_pump`, with `P_chw_pump = k*Q_cool`, so `Q_cool = capture*Q_IT/(1-k)` |
| Chiller COP | fraction (`carnot_efficiency`) of Carnot COP between evaporating and condensing refrigerant temperatures; condensing temperature follows condenser water, which leaves the tower at `T_wb + approach` (floored); clipped to `[cop_min, cop_max]` |
| Compressor work | `W = Q_cool / COP` |
| Condenser heat | `Q_cond = Q_cool + W = Q_cool*(1 + 1/COP)` |
| Heat to tower water | `Q_rej = Q_cond + P_cw_pump` |
| Warm-water direct-to-chip (no chiller) | `W = 0`; `Q_rej = Q_cool + P_cw_pump`; a hybrid dry cooler takes the share `f_dry(T_db)` (1 below `supply - approach - band`, 0 above `supply - approach`) |
| Thermal feasibility | when the evaporative path is used, attainable supply = `T_wb + tower approach`. Below the setpoint the controls hold the setpoint; above it the supply runs warm. The attainable temperature is used (also for `h_fg`) and never clamped; `supply_shortfall_c` and `thermally_infeasible_hours` are reported. The consequence for chip temperatures is not modelled, and a trim chiller is not modelled. |
| Auxiliary loads | chilled/facility-water pumps, condenser pumps, tower fans and dry-cooler fans are separate columns. Pump work enters the water; fan work leaves with exhaust air. |
| Cooling-boundary PUE proxy | reported only: `(P_IT + W + pumps + fans) / P_IT`. Excludes UPS, power-distribution and other facility overheads, so it is not facility PUE. Never used as a heat multiplier. |

Tests (`tests/test_energy_balance.py`) check `Q_cond = Q_cool + W = Q_cool(1+1/COP)`,
first-law closure of the water side, that fan power never changes water-side heat,
and no negative flows.

## 2. Evaporation and latent heat (`src/physics/water.py`, `src/physics/properties.py`)

* `E [kg/h] = f_evap * Q_tower [kW] * 3600 [s/h] / h_fg(T) [kJ/kg]`.
* `h_fg(T)` from Henderson-Sellers (1984); about 2430 kJ/kg at 30 C and 2406 kJ/kg at 40 C, using the mean tower water temperature (`T_leave + range/2`). It is clipped to a configurable band (`latent_heat_clip_kj_kg`).
* `f_evap(T_db)`: latent share of tower heat rejection, linear in dry bulb and clipped (more sensible transfer in cold air). This is an empirical **assumption**, not fitted to a real tower.
* Drift `D = drift_fraction * circulating flow`, circulating flow `= Q_tower/(cp*range)`.

## 3. Water and dissolved-solids balance

Basin and loop water mass are constant (level control), so every hour
`M = E + B + D + L`. Dissolved solids (tracked as conductivity, which is
proportional to concentration for a fixed water chemistry):

```
m_basin * dC/dt = M*C_m - (B + D + L)*C          (E carries no solids)
```

This is integrated exactly over each hour for constant flows. At steady state
`CoC = C/C_m = M/(B+D+L)`, so the **total** non-evaporative loss is `E/(CoC-1)`.
The textbook `B = E/(CoC-1)` holds only when drift and leaks are zero; with them,
`B = E/(CoC-1) - D - L` (`ideal_blowdown`), clipped at zero. Drift and leaks are
never added on top of an idealised blowdown.

Blowdown is set by a PI conductivity controller (valve capacity capped). A leak
removes concentrated water, conductivity dips, the controller closes the bleed,
and at steady state **makeup is almost unchanged while metered blowdown falls by
about the leak flow**. A stuck valve overrides the controller output.

Ledgers per hour: withdrawal = `M`; discharge = `B` (metered, to sewer);
consumption = `E + D + L` = withdrawal - discharge.

Water intensity metrics (per kWh of IT energy):
* **site WUE** = withdrawal (site water usage: evaporation + blowdown + drift + leaks, i.e. makeup), following the boundary of The Green Grid WUE metric;
* **consumptive intensity** = evaporation + drift + leakage (excludes discharged blowdown).

Tests (`tests/test_water_balance.py`) check hourly mass closure, solids closure,
CoC from flows equals CoC from conductivity, the steady-state blowdown relation,
leak masking, stuck-closed behaviour, ledger identity and no negative flows.

## 4. Weather (`src/weather/`)

Real hourly Open-Meteo Historical Weather API data (2m dry bulb, RH, wet bulb,
dew point, surface pressure) for Phoenix, Dublin and Chennai, 2022-2024, in UTC.
The model is pinned with `models=era5` (never the default "best_match", which can
combine IFS HRES, ERA5 and ERA5-Land). Rationale (also stored in the metadata):
ERA5 is one consistent reanalysis for every site and year with every requested
variable; ERA5-Land is finer but land-only, and Dublin and Chennai are coastal.
Each cache file has a `.meta.json` with API URL, request parameters, retrieval
time, returned coordinates/elevation, timezone, period, units, wet-bulb source
and missing-value counts. Gaps up to 6 h are interpolated and counted. If the
API does not return wet bulb, Stull (2011) is used and flagged. In the fetched
data the API's wet bulb agrees with Stull (2011) computed from the same dry bulb
and RH to within 0.04-0.07 C mean absolute difference, so it is most likely
derived the same way rather than independently observed. No synthetic
weather is ever generated; the loader raises if the cache is missing.

## 5. Sensors (`src/simulation/sensors.py`)

Measured channels: makeup flow, blowdown flow, basin conductivity, IT power, site
dry/wet bulb and RH. Each has a static calibration bias (one draw per facility
realisation), white noise, and flow meters additionally have a random-walk drift
and random step changes. Values come from named uncertainty scenarios in
`experiments/p0.yaml`, each tagged `instrument_spec_class` or `research_assumption`.

Model uncertainty: the *true* plant uses `f_evap * bias * (1 + AR(1))` and a
lognormal drift multiplier; detectors and forecasters only know the nominal model.

## 6. Faults (`src/faults/events.py`)

| Type | Effect | Severity unit |
|---|---|---|
| `leak` | extra outflow at basin concentration | L/h |
| `stuck_blowdown` | valve flow fixed at fraction of capacity (0 = closed) | open fraction |
| `makeup_meter_drift` | makeup reading multiplied by `1 + rate*t` | % per day |
| `fan_staging` (normal event, `is_fault=False`) | f_evap and fan power multipliers | f_evap multiplier |

Events are seeded, non-overlapping, and only injected into the test year. Each
has id, type, start, end, severity, units and fault flag. The clean dataset and
the fault-labelled dataset share all random draws except the faults.

## 7. Detection (`src/detection/`)

* **Static threshold**: high limit on metered makeup minus blowdown.
* **Physics residual**: three residuals, each smoothed and z-scored on the clean
  training year: water balance `M - B - E_hat - D_hat` (with a linear
  recalibration on `E_hat` learned on training data), valve consistency
  (measured blowdown minus controller command) and conductivity deviation from
  setpoint. The water and valve residuals subtract a lagged rolling-median
  baseline (504 h window ending 96 h earlier) so that slow meter drift and
  seasonal model bias do not accumulate into false alarms; the median keeps
  faults shorter than half the window out of the baseline. Conductivity alarms on
  the high side only (over-concentration). Score = max component z-score.
* **Isolation Forest** (comparison) on smoothed measured and residual features.

Time-based splits: train 2022, validation 2023 (threshold calibration to the
false-alarm budget), test 2024. Alarms need 3 consecutive hours above threshold.

A fault counts as detected only when an alarm episode **starts** between the
fault start and 24 h after its end; an alarm already running does not count.
Hour-level metrics are reported twice: with strict labels, and excluding the
168 h after each fault (basin chemistry is still returning to setpoint, so
alarms there are physically explainable). False-positive hours are broken down
into normal events, post-fault recovery and elsewhere.

Metrics: hour-level precision, recall, FPR; event-level detection and delay;
false alarms per 30 days on the clean test year; detection probability by leak
size via Monte Carlo, with 95 % Wilson intervals; minimum detectable leak (MDL):
a point estimate from the first crossing of a monotone (isotonic, sample-weighted)
fit of the detection curve, plus an optimistic and a conservative bound (smallest
tested leak from which the Wilson upper / lower bound stays above the target at
every larger tested leak). MDL status is `established` only if the conservative
bound is reached; otherwise `unstable` or `not_reached`. The Wilson intervals
assume independent windows; windows from the same facility realisation are
correlated, so they are conditional episode-level intervals (see LIMITATIONS).

## 8. Monte Carlo

For each site, cooling mode, uncertainty scenario and facility realisation:
simulate three clean years, fit and calibrate the detectors, then inject 72 h
leaks of each size at random test-year start times (common random numbers across
sizes), simulate the basin from the clean state at the window start with two
weeks of context, re-measure, and score. A zero-size leak gives the
false-detection floor.

## 9. Forecasting (`src/forecasting/`)

Target: measured makeup (withdrawal) 1, 3 and 6 h ahead. Persistence baseline;
physics forecast (nominal model at `t+h` with persistence IT load and observed
weather plus Gaussian forecast error, linearly calibrated on the training year);
physics plus persistence of the current physics residual. MAE, MAPE (only for
hours with actual above a floor, coverage reported) and WAPE by site, mode and horizon.
