# Stateful streaming detector

P1 streams the **P0 physics detector** (`detection.detectors.PhysicsResidual`); it does not
replace it with new rules. The two P0 comparison baselines (static threshold, Isolation Forest)
remain batch-only research baselines and are not streamed.

## Model preparation (`python -m aquaops_stream.detection.model prepare`)

For each site and cooling mode:

1. read `clean_<site>_<mode>.csv.gz` and compute P0's pointwise features
   (`detection.features.residual_features`) from the **measured** channels;
2. split by time exactly as P0 does (`evaluation.pipeline.split_indices`, `experiments/p0.yaml`):
   2022 train, 2023 validation, 2024 test;
3. construct `PhysicsResidual` with the P0 configuration, `fit` on 2022 (water-balance
   recalibration `a + b·E_hat`, per-component median and standard deviation);
4. `calibrate` on clean 2023 to at most 1.0 false-alarm episode per 30 days, persistence 3 h;
5. write `models/physics_residual_<site>_<mode>.json`: parameters, threshold, a SHA-256 of the
   parameters (`detector_version = physics_residual-v1+<hash12>`), source commit, P0 config hash,
   training-file hash, train/calibration periods, the untouched test period, the validation
   false-alarm rate achieved and P0's batch threshold for reference.

The 2024 test year is never read during preparation. The consumer loads models once at start;
the model hash is stored in every checkpoint and a checkpoint produced by another model is
refused, so a model cannot change in the middle of a replay (no recalibration on the test stream).

**Difference from P0.** P0 fitted on in-memory full-precision arrays; P1 fits on the processed
CSV files that the stream replays (P0 wrote them with 4 significant digits). Thresholds therefore
differ slightly from `reports/detector_thresholds.csv`:

| site | mode | P1 threshold | P0 threshold |
|---|---|---|---|
| phoenix | chiller_tower | 2.712 | 2.714 |
| phoenix | warm_water | 4.225 | 4.227 |
| dublin | chiller_tower | 2.493 | 2.482 |
| dublin | warm_water | 4.994 | 5.038 |
| chennai | chiller_tower | 2.953 | 2.957 |
| chennai | warm_water | 2.467 | 2.511 |

## Streaming adapter (`detection/streaming.py`)

For contiguous hourly samples, P0 computes at index *t* (all terms use samples ≤ *t*):

* `rw[t] = r_water[t] − (a + b·e_hat[t])`
* `water[t] = mean(rw[t−11..t]) − median(rw[t−lag−W+1 .. t−lag])`, W = 504 h, lag = 96 h,
  the median needs ≥ W/2 defined values
* `valve[t] = mean(v[t−2..t]) − median(v[t−lag−W+1 .. t−lag])`
* `cond[t] = mean(rc[t−2..t])`
* `z = (component − median_train) / std_train`
* `score = fmax(|z_water|, |z_valve|, max(z_cond, 0))`
* `alarm[t]` = score above threshold for 3 consecutive samples

The adapter keeps exactly the history those windows need (600 samples of `rw` and `v`, 3 of `rc`,
the alarm run length, last event time and id) and updates it one event at a time. Because every
window ends at *t*, the online score uses only current and past events. The state is JSON and is
written to `pipeline_checkpoints` in the same transaction as the scores.

Outputs per event: `detector_version`, `anomaly_score`, `calibrated_threshold`,
`anomaly_status` (`warming_up | normal | elevated | alarm`), `alarm`, `warmup_complete`,
contributing residuals (`z_water`, `z_valve`, `z_cond`, water and valve components in kg/h, raw
water balance), dominant residual (P0 attribution), modelled evaporation and drift,
`data_quality_status` (`ok | partial_warmup | gap_before`), score time, `synthetic=true`.

**Warm-up.** Each stream starts cold, as P0's test-year evaluation does. The conductivity
component is defined after 3 h; the water and valve components need the lagged baseline and are
defined after 348 h (`lag + W/2`). Until all three exist the status is `warming_up` and the score
is the partial `fmax` (identical to P0, where `fmax` also ignores undefined parts). 347 of 8,784
test hours per stream are `warming_up`.

**Duplicates, late and missing events.** A redelivered event (same deterministic id, already in
the database or earlier in the batch) is never applied to the state. An event for an hour at or
before the last applied hour is stored as `late` and not scored. Missing hours are entered as
undefined samples (`gap`). A gap longer than 60 days resets the stream.

## Batch versus stream equivalence

Two independent comparisons, both on the 2024 test year of all 12 streams
(3 sites × 2 modes × clean / fault-injected, 8,784 events each):

1. **In-process** (`python -m aquaops_stream.detection.equivalence --restart-every 1000`;
   `tests/unit/test_p1_equivalence_real_data.py`): P0 `PhysicsResidual.score/alarms` on the whole
   slice versus the adapter fed one event at a time, with the state serialised to JSON and restored
   every 1,000 events. Result: `reports/p1/batch_stream_equivalence.csv`.
2. **End to end through Kafka and TimescaleDB** (`python -m aquaops_stream.evaluation.fault_replay`):
   scores stored by the containerised consumer versus the batch detector on the same dataset rows.
   Result: `reports/p1/stream_db_vs_batch.csv`.

| check | result (all 12 streams) |
|---|---|
| undefined-score positions identical | yes |
| max absolute score difference (z units) | 4.2 × 10⁻¹² |
| scores outside tolerance (1e-9 abs + 1e-9 rel) | 0 |
| alarm-hour mismatches | 0 |

The remaining difference is floating-point rounding: P0 computes rolling means from
cumulative-sum differences, the adapter averages the window directly. Equivalence holds for
gap-free, in-order input. It does **not** hold, by design, when hours are missing or arrive late:
P0 has no notion of either (a NaN in P0's cumulative sum would make every later mean undefined),
and the adapter instead marks only the affected windows undefined. Those cases are covered by
separate tests rather than claimed as equivalent.

## Fault replay through the streaming pipeline (2024, fault-injected datasets)

`reports/p1/fault_replay_summary.csv`, `fault_replay_by_event.csv` (P0 metric functions,
grace 24 h, an alarm must start inside the event window):

| site | mode | faults | detected P1 | detected P0 | mean delay P1 (h) | false alarms /30 d, clean stream P1 (P0) |
|---|---|---|---|---|---|---|
| phoenix | chiller_tower | 17 | 16 | 16 | 13.8 | 0.90 (0.90) |
| phoenix | warm_water | 17 | 16 | 16 | 25.3 | 0.25 (0.25) |
| dublin | chiller_tower | 17 | 16 | 17 | 17.9 | 1.39 (1.48) |
| dublin | warm_water | 17 | 12 | 12 | 19.6 | 0.57 (0.57) |
| chennai | chiller_tower | 17 | 16 | 16 | 19.2 | 0.33 (0.33) |
| chennai | warm_water | 17 | 15 | 15 | 14.9 | 5.16 (4.75) |
| **total** | | **102** | **91** | **92** | | |

By type: leaks 56/60 (P0 57/60), stuck blowdown 20/24 (20/24), makeup-meter drift 15/18 (15/18).
The single difference is one Dublin chiller-tower leak that P0 detected 3 h after onset with its
slightly lower threshold. These are simulated facilities; they are not real-world detection rates.

## Incident classification versus injected fault type

`reports/p1/incident_classification.csv` (first detector incident starting inside each event window):

| injected | potential leak | meter drift | water-balance anomaly | valve | conductivity | none |
|---|---|---|---|---|---|---|
| leak (60) | **50** | 3 | 0 | 1 | 2 | 4 |
| stuck blowdown (24) | 1 | 0 | 0 | **19** | 0 | 4 |
| makeup-meter drift (18) | 4 | **3** | 5 | 3 | 0 | 3 |
| fan staging, normal (24) | 1 | 0 | 8 | 0 | 0 | 15* |

\* fan staging is a normal operating event; "none" is the correct outcome.

Leak and valve categories are mostly right. The trend-versus-step rule does **not** separate
meter drift from leaks well (3 of 18), and negative drifts surface as water-balance anomalies.
Fan staging produces water-balance anomalies in 8 of 24 events (the nominal evaporation model does
not know the fan state). A further 157 detector incidents started outside any injected event
window, most of them conductivity and valve incidents during post-fault recovery, which P0 also
counts as false alarms. The classification rules were fixed before this evaluation and were not
tuned on the 2024 data.
