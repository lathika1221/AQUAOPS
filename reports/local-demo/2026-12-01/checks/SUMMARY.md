# AQUAOPS local demo evidence

**LOCAL VALIDATION / SYNTHETIC DATA. Local Docker on one machine; not a cloud deployment.**

- generated: 2026-12-01T11:11:24Z
- commit: f560745c13125bb544bf752fe1a11ac7f965105a
- compose project: aquaops-local-demo; expected events: 105408
- host: Linux 6.18.44-fc-v1045, 4 CPUs, 15.7 GiB RAM; Docker 29.9.3

| Check | Result | Detail |
|---|---|---|
| 01 services | PASS | 4/4 long-running services healthy; only loopback preview published (127.0.0.1:8502->8501/tcp) |
| 02 dataset | PASS | 105408 telemetry events and 105408 scores (expected 105408); 0 non-synthetic rows |
| 03 permissions | PASS | public reader: no write privilege anywhere; SELECT only on aquaops_public views |
| 04 read-only | PASS | 9/9 write or base-table attempts refused by the database; public views readable |
| 05 replay idempotency | PASS | second full replay (105408 events re-published): row counts and content fingerprints unchanged |
| 06 restart recovery | PASS | consumer SIGKILL, TimescaleDB restart and full stop/start: services healthy again, data unchanged, no replay started |
| 07 backup and restore | PASS | pg_dump backup with checksum; restore into a recreated database; counts and fingerprints identical |
