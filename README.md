# AQUAOPS

Weather-aware, physics-constrained cooling-water monitoring for AI data centres.
P0 is a research simulator and evaluation: anomaly detection, minimum detectable
leak size and water-consumption forecasting across three climates (Phoenix, Dublin,
Chennai) and two cooling modes (water-cooled chiller with tower; warm-water
direct-to-chip without chiller).

**Facility data are synthetic (`synthetic=true`). Weather is real hourly Open-Meteo
reanalysis.** Nothing here is a real-world validation.

P1 adds a real-time operations platform on top of P0: a deterministic replay producer,
Redpanda (Kafka API), a stateful streaming version of the P0 physics detector, TimescaleDB,
incident management and a Streamlit dashboard. It monitors and advises only; it never
controls cooling equipment. See [P1: real-time operations platform](#p1-real-time-operations-platform).

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                                         # automated tests
PYTHONPATH=src python -m weather.openmeteo --config experiments/p0.yaml   # fetch real weather (needs network)
python experiments/run_p0.py --config experiments/p0.yaml   # full reproducible experiment
python experiments/run_p0.py --config experiments/p0.yaml --quick         # smaller Monte Carlo
```

The weather cache (model pinned to ERA5) is produced by the `fetch-weather` GitHub
Actions workflow, which commits it to `data/raw/weather/` with provenance metadata.

**CI scope:** the `tests` workflow runs pytest only; its end-to-end test uses a small
analytic fixture, not the real weather. The full experiment is run with the command
above, or on GitHub with the manual `experiment` workflow, which uploads `reports/`
and `data/processed/` as an artifact.

## Layout

| Path | Contents |
|---|---|
| `src/physics/` | units, water properties, energy balance (IT, chiller, warm water, auxiliaries), tower water and solids balance, ledgers |
| `src/weather/` | Open-Meteo fetcher and cache loader, Stull wet-bulb check |
| `src/simulation/` | IT load, ground-truth plant, sensor layer, seeded RNG streams |
| `src/faults/` | labelled fault and normal-event injection |
| `src/detection/` | static threshold, physics residual z-score, Isolation Forest |
| `src/forecasting/` | persistence, physics, physics + residual forecasts |
| `src/evaluation/` | metrics, experiment pipeline, plots, report |
| `experiments/` | `p0.yaml` configuration and `run_p0.py` |
| `data/raw/weather/` | cached Open-Meteo CSV + `.meta.json` provenance |
| `data/processed/` | clean and fault-labelled datasets, event labels, climate comparison |
| `reports/` | `RESULTS.md`, CSV tables, figures |
| `docs/` | `MODEL.md`, `ASSUMPTIONS.md`, `LIMITATIONS.md` |

## Outputs of `run_p0.py`

* `data/processed/clean_<site>_<mode>.csv.gz`, `eval_<site>_<mode>.csv.gz`, `events_<site>_<mode>.csv`
* `reports/climate_comparison.csv`, `detection_by_fault.csv`, `detection_point_metrics.csv`,
  `minimum_detectable_leak.csv`, `detection_probability_by_leak.csv`, `forecast_performance.csv`
* `reports/figures/water_balance_residual_<site>.png`, `detection_probability_vs_leak.png`, `sensitivity_mdl_by_scenario.png`
* `reports/RESULTS.md` (generated from the CSVs) and `reports/run_metadata.json`

## P1: real-time operations platform

```bash
scripts/demo.sh        # one command: Redpanda + TimescaleDB + consumer + dashboard + replay -> http://localhost:8501
```

| | |
|---|---|
| Architecture and delivery semantics | [docs/p1/ARCHITECTURE.md](docs/p1/ARCHITECTURE.md) |
| Event schema v1 | [docs/p1/EVENT_SCHEMA.md](docs/p1/EVENT_SCHEMA.md), [JSON Schema](docs/p1/telemetry_v1.schema.json) |
| Streaming detector, batch-vs-stream equivalence, fault replay | [docs/p1/STREAMING_DETECTOR.md](docs/p1/STREAMING_DETECTOR.md) |
| Database schema, migrations, retention | [docs/p1/DATABASE.md](docs/p1/DATABASE.md) |
| Running, ports, runbook, security | [docs/p1/OPERATIONS.md](docs/p1/OPERATIONS.md) |
| Tests | [docs/p1/TESTING.md](docs/p1/TESTING.md) |
| Failure injection results | [docs/p1/FAILURE_INJECTION.md](docs/p1/FAILURE_INJECTION.md) |
| Benchmark | [docs/p1/BENCHMARK.md](docs/p1/BENCHMARK.md) |
| Known limitations | [docs/p1/LIMITATIONS.md](docs/p1/LIMITATIONS.md) |
| Dashboard screenshots | [docs/p1/screenshots/](docs/p1/screenshots/) |

```bash
python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 60   # replay one stream
python -m pytest -q                                                              # P0 + P1 unit tests
make test-integration                                                            # real Redpanda + TimescaleDB
```

P1 code lives in `src/aquaops_stream/` and reuses the P0 packages through `src/aquaops_stream/p0.py`;
nothing from P0 is duplicated or modified.
