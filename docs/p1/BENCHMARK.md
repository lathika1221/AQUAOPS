# Benchmark (local, single host)

`make benchmark` (`benchmarks/run_benchmark.py`) resets the compose volumes, starts the stack and
runs two phases. Raw output: `benchmarks/results/p1_benchmark.json` (run 2026-11-28 12:03 UTC).

**These numbers describe one shared cloud sandbox (4 vCPU, 15.7 GiB, Docker 29.9) running all
services on one host, with simulated telemetry. They are not production capacity figures.**

Setup: Redpanda v25.3.18 dev-container (`--smp=1 --memory=1G`), TimescaleDB 2.30.2-pg17 with
default settings, one consumer container (batch 500, 6 partitions), Python 3.12 in the image.

## Phase 1: paced end-to-end latency

8,640 events (June 2023, all 12 streams) published at a target of 300 events/s.
Latency = producer publish time to database commit of the event.

| metric | value |
|---|---|
| producer rate achieved | 300 events/s |
| end-to-end latency p50 / p95 / p99 / max | 627 / 1,147 / 1,235 / 1,309 ms |

Most of this is the consumer's batching (up to 500 events or the poll timeout) plus the batch
transaction.

## Phase 2: unpaced throughput

All 105,408 events of 2024 published as fast as possible.

| metric | value |
|---|---|
| producer throughput | 25,797 events/s (4.1 s, 0 delivery failures) |
| consumer throughput (validate, score, incidents, one DB transaction per batch) | 1,791 events/s mean over 58.9 s; highest reported rolling rate 2,119 events/s |
| replay start to all events persisted | 60.8 s |
| max consumer lag reported | 91,408 messages (the producer finished in 4 s) |
| DB batch transaction (500 events): highest p50 / p95 over reports, max | 112 / 159 / 191 ms |
| end-to-end latency p50 / p95 / max | 23.8 / 52.4 / 54.9 s (queueing in Redpanda, not processing time) |
| DLQ rate | 0 (no bad messages injected in this run) |

DLQ rate with injected bad traffic comes from the failure-injection run: 622 rejected of
107,135 messages (0.58 %), equal to the injected count. See [FAILURE_INJECTION.md](FAILURE_INJECTION.md).

The consumer is the bottleneck. In-process (no Kafka or DB) the processor scores about 5,400
events/s on the same host, so roughly two thirds of the consumer's time goes to the database
transaction and Kafka I/O.

## Resources during phase 2 (docker stats, 19 samples)

| container | CPU mean / max | memory max |
|---|---|---|
| consumer | 25 % / 60 % | 213 MiB |
| TimescaleDB | 31 % / 74 % | 336 MiB |
| Redpanda | 4 % / 11 % | 221 MiB |

(CPU percentages are of one core, as reported by `docker stats`.)

## Replay duration at the default demo speed

The demo replays at 3,600 simulated seconds per second: one simulated hour per second per stream,
so a year of 2024 data takes about 2.4 hours of wall time (12 streams, ~12 events/s total), far
below the measured consumer throughput.
