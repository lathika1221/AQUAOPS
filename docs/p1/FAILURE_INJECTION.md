# Failure injection results

Two layers were executed in this sandbox on 2026-11-28. Both use simulated telemetry only.

## 1. Docker-level run against the full compose stack

`make failure-injection` (`scripts/failure_injection.py`) resets the volumes, starts Redpanda,
TimescaleDB and the containerised consumer, replays all 12 simulated streams (2024, clean and
fault-injected, 105,408 events) and injects failures while the consumer is working.
Raw output: `reports/p1/failure_injection.json`. Run time 303 s.

| step | what was done | observed |
|---|---|---|
| 1 | consumer killed with SIGKILL at ~10,080 processed events | restarted by compose, resumed from committed offsets after the group session timeout |
| 2 | consumer recreated with `AQUAOPS_FAULT_INJECT=crash_after_db_commit:3` (exits after the DB commit and before the offset commit, every 3rd batch) | 3 automatic restarts; the redelivered batches were recognised as duplicates |
| 3 | producer stopped with SIGTERM after 54,049 delivered events, then restarted from the beginning | the second run re-published all 105,408 events; the already stored ones counted as duplicates |
| 4 | `docker compose restart redpanda` | producer and consumer reconnected without manual action |
| 5 | TimescaleDB stopped for 40 s | consumer retried with backoff for ~33 s (3 bounded rounds), then exited with status 75 **without committing offsets**; compose restarted it and it resumed when the database was back |
| 6 | everything replayed again with 218 malformed JSON, 208 missing-measurement, 196 invalid-timestamp messages and 1,105 duplicates (seeded) | all 622 bad messages in the DLQ with their reason; duplicates ignored |

Checks at the end (all passed):

| check | result |
|---|---|
| one telemetry row per event | 105,408 rows, 105,408 distinct ids |
| one score per event | 105,408 |
| each event applied to detector state exactly once (sum of `events_applied` in the checkpoints) | 105,408 |
| stored scores equal to the P0 batch detector | 12 of 12 streams, max abs difference 4.2 × 10⁻¹² |
| no late/gap artefacts created by the restarts | 0 |
| every injected bad message reached the DLQ | 622 of 622 (by reason: 218 / 208 / 196) |
| no duplicate incidents | 0 |

The fault-replay evaluation computed from the database after this run
(`reports/p1/fi/`) is byte-identical to the one from an undisturbed replay (`reports/p1/`):
same detections, delays, incidents and classifications.

What this run did not show: the `db_write_failures` counter on the dashboard reads 0 for this
run, because the consumer records it in the database that was down and the process exited
before it could write it; the outage is visible in the consumer log and in the restart count
(8 consumer starts). Late events were not injected here (they are covered by integration tests).

## 2. Integration tests against real Redpanda and TimescaleDB

`make test-integration` (15 tests, passing locally and in the CI integration job) uses a hook
in the consumer to fail at exact points, so each case is deterministic:

| case | test |
|---|---|
| crash after DB commit, before offset commit: redelivery is a no-op, state applied once | `test_crash_and_restart_keeps_logical_result[after_db_commit]` |
| crash before DB commit: nothing stored, the batch is reprocessed in full | `test_crash_and_restart_keeps_logical_result[before_db_commit]` |
| DB connection terminated mid-run (`pg_terminate_backend`) | `test_temporary_db_failure_is_retried` |
| DB unavailable: consumer stops, no offsets committed | `test_database_unavailable_commits_no_offsets` |
| out-of-order and late events stored as `late`, not scored | `test_out_of_order_and_late_events` |
| graceful restart equals one pass | `test_graceful_consumer_restart_mid_stream` |
| DLQ and duplicate replay end to end | `test_end_to_end_dlq_and_duplicate_replay` |
| replay CLI with real P0 data equals the batch detector | `test_replay_cli_end_to_end_matches_batch` |

Not tested: disk loss, network partitions between containers, simultaneous broker and database
failure, several consumers in one group under load. See [LIMITATIONS.md](LIMITATIONS.md).
