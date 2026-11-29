# AQUAOPS phase acceptance checklist

Checked on 29 November 2026 against `main` at `5103f6d` and the PRs in the
[completion report](PROJECT_COMPLETION_REPORT.md). `[x]` = met with the evidence shown;
`[ ]` = not met, with the reason.

## Final acceptance conditions

- [x] **1. P0 full-run reproducibility verified on merged main.** `experiment` run
  [46292961766](https://github.com/lathika1221/AQUAOPS/actions/runs/46292961766) on `5103f6d`:
  gate PASS, 18/18 tables byte-identical, figures valid (structure-only off-baseline), negative
  controls rejected. Local baseline-environment run: PASS (strict).
- [x] **2. P1 local end-to-end integration verified.** Compose smoke, 15 integration tests, full
  105,408-event replay, batch-vs-stream equality on 12 streams, failure injection 7/7 (local and `p1-ci`).
- [x] **3. P2 local/emulated implementation and infrastructure validation complete.** 38 P2
  tests, Airflow 5, 11-step pipeline, Terraform fmt/validate/18 trust tests/6 offline plans.
  Not deployed (condition does not require deployment).
- [x] **4. P3.1 to P3.3 evidence and limitations accurately verified.** All P3 outputs
  regenerate byte for byte; P3.3 remains `candidate_not_adopted` (guarded by tests).
- [x] **5. P3.4 and P3.5 honestly resolved or documented.** P3.4: blocked, with unblock criteria.
  P3.5: scope undefined; integration and acceptance scope proposed and implemented.
- [x] **6. Complete test suite and CI workflows pass.** `tests`, `p1-ci`, `p2-ci`, `experiment` green on main.
- [x] **7. Documentation reflects the real implementation.** Integration audit in the completion
  report; stale trust-check counts corrected.
- [x] **8. Necessary PRs merged after successful checks.** See the [ledger](PROJECT_LEDGER.md).
- [x] **9. Completion report contains reproducible evidence.** Commands, counts, run links, SHAs, artifact digest.

## Per phase

### P0
- [x] Config sha256 `cc632b3e...` pinned; seed 20261130; time-based splits
- [x] ERA5 cache checksummed; provenance matches the configuration
- [x] 18 CSV tables, 5 PNG figures, `RESULTS.md`, `run_metadata.json`, compressed outputs produced
- [x] Published values in `RESULTS.md` exact (only commit and runtime vary)
- [x] `experiments/p0.yaml`, seed and parameters unchanged

### P1
- [x] Redpanda ingestion, DLQ, alerts topic
- [x] TimescaleDB persistence, idempotent sink, least-privilege roles
- [x] Schema and data-quality handling
- [x] Batch/stream equivalence (max difference 4.24e-12)
- [x] Retry and failure handling (failure injection)
- [x] Docker Compose operation
- [x] Synthetic labelling kept; no control path

### P2
- [x] Terraform modules consistent; validate and offline plan pass
- [x] Kinesis/Lambda/DynamoDB/S3/Glue catalog against Moto; Spark jobs on local PySpark; CDC on PostgreSQL; dbt on PostgreSQL; Airflow local and Compose
- [x] IAM trust semantic check (18 cases)
- [x] Cost estimate and teardown plan documented
- [x] AWS deployment checklist prepared
- [ ] Deployed and tested on AWS: **blocked** (no account, credentials, budget or approval)
- [ ] Iceberg, Glue DQ, DMS, Spectrum, runtime IAM, CloudWatch/SNS/Budget exercised: **blocked** (need AWS)
- [ ] EMR Serverless image built: **blocked** (base image registry unreachable from the build host)

### P3
- [x] P3.1 provenance, licence, checksums, mapping, units, limitations
- [x] P3.2 unchanged-P0 benchmark
- [x] P3.3 candidate fit and hold-out; `candidate_not_adopted`
- [ ] P3.4 second independent source: **blocked** (Vanderbilt permission pending; Mendeley and AquaSPICE rejected)
- [x] P3.5 integration and acceptance scope (scientific scope undefined by the owner)
