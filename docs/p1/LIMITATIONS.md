# P1 known limitations

**Data**

* Every facility measurement is simulated by the P0 model (on real ERA5 weather). No result here
  is evidence of performance on a real data centre.
* Operating values (supply temperature, shortfall, power) are noise-free simulator outputs, not
  sensor readings; the metered water and weather channels carry P0's sensor-noise model.
* The stream replays P0's processed CSV files, which P0 rounded to 4 significant digits, so P1
  thresholds differ slightly from P0's batch thresholds and one Dublin leak detected by P0 is not
  detected by P1 (91 of 102 faults versus 92).

**Detector and incidents**

* Only the P0 physics-residual detector is streamed. The static-threshold and Isolation Forest
  baselines stay batch-only.
* Each replay starts every stream cold, as P0's test-year evaluation does: the water and valve
  residuals need 348 hours of history; until then only the conductivity component can alarm and
  the status is `warming_up`.
* Late events (for an hour the detector has passed) are stored but never scored. Missing hours
  make affected windows undefined. Batch equivalence is claimed only for gap-free, in-order input.
* The incident classifier is rule-based. It distinguishes leaks and valve faults reasonably on the
  simulated faults but separates makeup-meter drift poorly (3 of 18), labels some fan-staging
  periods as water-balance anomalies (8 of 24), and raises many conductivity/valve incidents during
  post-fault recovery (157 incidents outside injected windows over 6 fault-injected streams). Rules
  were not tuned on the test year.
* An incident is evidence of an abnormal residual, not a confirmed physical fault.
* The thermal incident uses the reported supply temperature; it does not forecast violations.

**Streaming and storage**

* Delivery is at-least-once with an idempotent sink. DLQ and alert messages can be duplicated
  after a crash. Exactly-once end-to-end is not claimed.
* A single consumer process scores all partitions in the measured setup. Several consumers in one
  group are supported by partition assignment and an optimistic checkpoint check, but multi-consumer
  operation was not load-tested.
* After a hard consumer crash, the group waits for the 30 s session timeout before partitions are
  reassigned, so recovery takes roughly half a minute.
* The producer's idempotence covers retries within one producer session; a producer restart
  re-publishes from the start of its range and relies on consumer de-duplication.
* Retention and compression policies are documented but not enabled (the replayed event times are
  in 2022-2024).
* Redpanda runs in single-node dev-container mode, TimescaleDB with default settings, one host,
  no replication, no TLS or SASL between containers (ports bound to 127.0.0.1 only).

**Measurement**

* Benchmarks come from one shared cloud sandbox with Docker; they are not production capacity
  figures. Unpaced end-to-end latency mostly measures queueing.
* Failure injection covers the scenarios in `scripts/failure_injection.py` and the integration
  tests; it is not a proof of zero data loss under every failure (e.g. disk loss, network
  partitions between containers, simultaneous broker and database failure were not tested).

**Dashboard**

* Streamlit renders server-side and re-queries on interaction; auto-refresh is limited to the
  overview and pipeline views. There is no authentication: it is meant for local use.
