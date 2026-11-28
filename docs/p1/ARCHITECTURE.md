# AQUAOPS P1 architecture

P1 turns the P0 research engine into a locally reproducible, real-time monitoring
platform for data-centre cooling water. It is **monitoring and decision support only**:
no component can send a command to a cooling tower, chiller, valve, pump or fan, and
every recommendation it produces is an investigation step for a person to approve.

All telemetry in this repository is **simulated** (P0 facility simulator on real ERA5
weather). Every event, table row, alert and dashboard view carries that label.

## Data flow

```
 P0 processed datasets                     Redpanda (Kafka API)                         TimescaleDB
 clean_<site>_<mode>.csv.gz   replay   ┌──────────────────────────────┐   consumer   ┌───────────────────────────┐
 eval_<site>_<mode>.csv.gz  ────────▶  │ aquaops.telemetry.raw.v1     │ ───────────▶ │ telemetry_events  (hyper) │
 (measured channels only)   producer   │  6 partitions, key =         │  validate    │ anomaly_scores    (hyper) │
                                       │  facility_id|cooling_mode    │  score       │ anomaly_incidents         │
                                       ├──────────────────────────────┤  persist     │ pipeline_checkpoints      │
                       invalid ◀────── │ aquaops.telemetry.dlq.v1     │ ◀─── DLQ     │ data_quality_events       │
                                       ├──────────────────────────────┤              │ replay_runs, consumer_health
                                       │ aquaops.alerts.v1            │ ◀─── alerts  └─────────────┬─────────────┘
                                       └──────────────────────────────┘                            │ read-only role
 events_<site>_<mode>.csv (labels) ─── offline evaluation only ──────────────────────▶   Streamlit dashboard
```

1. **Replay producer** (`aquaops_stream.replay`) reads the P0 processed datasets, keeps only
   what a facility could meter (sensor-layer `m_*` channels, the blowdown controller output and
   simulated BMS operating values), and publishes one JSON event per hour per stream. Streams
   are interleaved in event-time order; each stream keeps its order inside its partition.
   Event ids are deterministic (`sha256(facility|mode|event_time)`), so a replay of the same
   data is recognised downstream as duplicates.
2. **Consumer** (`aquaops_stream.consumer`) polls batches of up to 500 messages and, per batch:
   validates each message against the v1 contract (invalid -> DLQ), drops redeliveries by
   event id, computes P0's pointwise physics features, advances the per-stream **stateful P0
   detector**, updates incidents, then writes everything plus the new detector/incident state
   in **one database transaction**. Kafka offsets are committed only after that transaction.
3. **Dashboard** (`dashboard/app.py`) reads TimescaleDB with a read-only role (it may only
   record a human acknowledgement on an incident).
4. **Offline evaluation** (`aquaops_stream.evaluation.fault_replay`) reads stored scores and
   incidents back and compares them with the ground-truth fault schedule and with the P0
   batch results. Labels never enter the streaming path.

## Delivery semantics (stated precisely)

* **At-least-once** consumption of `aquaops.telemetry.raw.v1`, with an **idempotent sink**:
  `telemetry_events` is keyed by the deterministic `event_id`, and a redelivered event is
  recognised before it reaches the detector, so detector state is advanced exactly once per
  logical event. This is verified by the crash-before-commit / crash-after-commit tests.
* **Not exactly-once end to end.** DLQ messages and incident alerts can be published more than
  once after a crash (they carry deterministic `dlq_id` / `incident_id` for downstream de-dup).
  The `anomaly_incidents` table, not the alerts topic, is the system of record.
* The producer uses Kafka idempotence (`enable.idempotence=true`, `acks=all`), which removes
  duplicates and reordering caused by its own retries within one producer session. A producer
  restart re-publishes from the start of the requested range; the consumer de-duplicates.

## Ordering and partitioning

Partition key = `facility_id|cooling_mode` (one simulated facility variant x cooling system).
The detector's rolling windows are per stream, so per-key order is the order that matters;
Kafka preserves it within a partition. Events that arrive for an hour the detector has already
passed are stored with `arrival_status='late'` and recorded as data-quality events, but are not
scored (scoring them would require rewriting the past). Missing hours are entered as undefined
samples (`arrival_status='gap'`), which makes the affected windows undefined until the gap
leaves them; gaps longer than 60 days reset the stream to a cold start.

## Restart and failure behaviour

| situation | what happens |
|---|---|
| consumer crash before DB commit | transaction never committed; offsets not committed; restart reloads detector state from `pipeline_checkpoints` and Kafka redelivers the batch |
| crash after DB commit, before offset commit | batch redelivered; events found by id and skipped; state already includes them |
| DB connection lost / DB down | bounded retries with exponential backoff and jitter (6 attempts, cap 10 s); after 3 failed rounds the process exits with status 75 and the container restart policy restarts it; nothing is acknowledged meanwhile |
| malformed / invalid event | published to the DLQ with a reason, recorded in `data_quality_events`, offset advances (a poison message never blocks a partition) |
| partition reassignment | cached state is dropped on revoke and reloaded from the checkpoint; an optimistic check on the checkpoint `revision` (incremented on every checkpoint write, including late-only batches) refuses to overwrite a checkpoint another consumer wrote |
| Redpanda restart | clients reconnect; uncommitted batches are redelivered |

## Modules

| path | responsibility |
|---|---|
| `src/aquaops_stream/p0.py` | the single import surface to P0 (physics, simulation, weather, detection, metrics); nothing is re-implemented |
| `contracts/telemetry.py` | event schema v1, validation, deterministic ids, JSON Schema export |
| `replay/datasets.py`, `replay/cli.py` | dataset mapping, dataset regeneration with P0 code, replay CLI and seeded test-traffic injection |
| `producer/kafka.py` | topic administration, delivery-checked idempotent producer |
| `detection/model.py` | model preparation (fit 2022, calibrate 2023), immutable serialised parameters with provenance |
| `detection/streaming.py` | stateful causal adapter of P0 `PhysicsResidual` |
| `detection/equivalence.py` | batch-vs-stream comparison on identical ordered inputs |
| `processing/features.py`, `processing/processor.py` | P0 pointwise features; Kafka- and DB-independent batch processor |
| `incidents/rules.py`, `incidents/manager.py` | explainable classification, lifecycle, advisory recommendations |
| `storage/` | connections with retry, migrations runner, repository (transaction boundary) |
| `consumer/runner.py` | Kafka loop, DLQ, offsets, health reporting, rebalance handling |
| `monitoring/metrics.py` | counters and rolling throughput for `consumer_health` |
| `app/queries.py`, `dashboard/app.py` | dashboard data access and Streamlit views |
| `evaluation/fault_replay.py` | offline evaluation against labels and P0 results |
| `db/migrations/` | append-only SQL migrations |
| `compose.yaml`, `docker/` | local stack with pinned images and health checks |

## Technology choices

| component | version | why |
|---|---|---|
| Redpanda | `redpandadata/redpanda:v25.3.18` | Kafka API without ZooKeeper/KRaft setup; single binary suits a local stack. Pinned to a release older than two weeks at build time. |
| TimescaleDB | `timescale/timescaledb:2.30.2-pg17` | PostgreSQL 17 with hypertables and continuous aggregates. |
| Kafka client | `confluent-kafka==2.16.1` | librdkafka: idempotent producer, manual offset commits, cooperative group protocol support. |
| PostgreSQL driver | `psycopg[binary]==3.3.8` | psycopg 3 transactions, pipelined `executemany`, JSONB adaptation. |
| Dashboard | `streamlit==1.67.0`, `plotly==7.1.0` | Python-native operations UI over SQL. |

No AWS, Spark, Airflow, dbt, Terraform or Kubernetes component is used (out of scope for P1).
