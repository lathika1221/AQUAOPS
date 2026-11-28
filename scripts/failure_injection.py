"""Docker-level failure injection against the full local stack, with a consistency check at the end.

    python scripts/failure_injection.py            # needs: docker compose stack images built, .env, datasets, models

Starts from EMPTY volumes (docker compose down -v), replays all 12 simulated streams
(105,408 events) and, while the containerised consumer processes them, injects:

1. hard consumer crash (SIGKILL at an arbitrary point) and restart
2. repeated crash after the database commit but before the Kafka offset commit
3. producer interruption and restart from the beginning (re-publishes everything)
4. Redpanda restart
5. database outage (TimescaleDB stopped for 40 s)
6. malformed, missing-measurement and invalid-timestamp messages plus duplicates

Then it checks that the logical database result equals a clean single pass: one row
per event, every stored score equal to the P0 batch detector, each event applied to
detector state exactly once, and every injected bad message in the DLQ. Results are
written to reports/p1/failure_injection.json. Exit status 1 if any check fails.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import psycopg  # noqa: E402

from aquaops_stream.settings import DbSettings  # noqa: E402

TOTAL = 105_408
LOG: list[dict] = []


def now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def note(step: str, **kw) -> None:
    LOG.append({"t": now(), "step": step, **kw})
    print(f"[{now()}] {step} {kw if kw else ''}", flush=True)


def sh(*args: str, env: dict | None = None, check: bool = True) -> str:
    r = subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(args)} failed: {r.stderr[-800:]}")
    return r.stdout.strip()


def dc(*args: str, env: dict | None = None, check: bool = True) -> str:
    return sh("docker", "compose", *args, env=env, check=check)


def q(sql: str, *a):
    try:
        with psycopg.connect(**DbSettings.from_env("owner").connect_kwargs()) as c:  # type: ignore[arg-type]
            return c.execute(sql, a).fetchall()
    except psycopg.OperationalError:
        return None


def processed() -> int | None:
    r = q("SELECT count(*) FROM telemetry_events")
    return None if r is None else int(r[0][0])


def wait_processed(n: int, timeout: float = 900) -> int:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = processed()
        if p is not None and p >= n:
            return p
        time.sleep(1)
    raise TimeoutError(f"processed count did not reach {n}")


def restart_count(service: str) -> int:
    cid = dc("ps", "-a", "-q", service)
    return int(sh("docker", "inspect", "-f", "{{.RestartCount}}", cid)) if cid else 0


def replay(extra: list[str]) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "aquaops_stream.replay", "--site", "all", "--mode", "all", "--dataset", "both",
                             "--replay-id", "failure-injection", *extra], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def main() -> None:
    t_start = time.monotonic()
    note("reset stack (docker compose down -v) and start services")
    dc("down", "-v", "--remove-orphans")
    dc("up", "-d", "redpanda", "timescaledb")
    dc("run", "--rm", "migrate")
    dc("up", "-d", "consumer")
    time.sleep(5)

    note("start paced replay of all 12 streams", speed=100000)
    prod = replay(["--speed", "100000"])

    p = wait_processed(10_000)
    note("1. hard consumer crash (SIGKILL)", processed=p)
    dc("kill", "-s", "SIGKILL", "consumer")
    time.sleep(3)
    dc("start", "consumer")

    p = wait_processed(20_000)
    rc0 = restart_count("consumer")
    note("2. crash after DB commit before offset commit (repeating every 3rd batch)", processed=p)
    dc("up", "-d", "--force-recreate", "consumer", env={"AQUAOPS_FAULT_INJECT": "crash_after_db_commit:3"})
    end = time.monotonic() + 90
    while restart_count("consumer") < 3 and time.monotonic() < end:
        time.sleep(1)
    crashes = restart_count("consumer")
    dc("up", "-d", "--force-recreate", "consumer", env={"AQUAOPS_FAULT_INJECT": ""})
    note("   automatic restarts after injected crashes", restarts=crashes, before=rc0, processed=processed())

    p = wait_processed(processed() + 4_000)
    note("3. producer interrupted (SIGTERM) and restarted from the beginning", processed=p)
    prod.send_signal(signal.SIGTERM)
    out1 = prod.communicate(timeout=60)[0]
    first = json.loads(out1[out1.index("{"):])
    note("   first producer run", status=first["status"], delivered=first["delivered"])
    prod = replay(["--speed", "0"])

    p = wait_processed(processed() + 12_000)
    note("4. Redpanda restart", processed=p)
    dc("restart", "redpanda")

    p = wait_processed(processed() + 12_000)
    note("5. database outage: TimescaleDB stopped for 40 s", processed=p)
    dc("stop", "timescaledb")
    time.sleep(40)
    states = dc("ps", "-a", "--format", "{{.Service}}={{.State}}", check=False)
    dc("start", "timescaledb")
    note("   consumer state during outage", ps=states.replace("\n", " "))

    out2 = prod.communicate(timeout=900)[0]
    second = json.loads(out2[out2.index("{"):])
    note("   second producer run", status=second["status"], delivered=second["delivered"])
    p = wait_processed(TOTAL, timeout=1200)
    note("all events processed", processed=p)

    note("6. re-replay everything with injected bad messages and duplicates")
    inj = replay(["--speed", "0", "--malformed-rate", "0.002", "--missing-rate", "0.002", "--bad-time-rate", "0.002",
                  "--duplicate-rate", "0.01", "--seed", "7", "--replay-id", "failure-injection-bad-traffic"])
    out3 = inj.communicate(timeout=600)[0]
    third = json.loads(out3[out3.index("{"):])
    injected = third["injected"]
    note("   injected", **injected)
    expected_dlq = injected["malformed"] + injected["missing"] + injected["bad_time"]
    end = time.monotonic() + 600
    while time.monotonic() < end:
        r = q("SELECT coalesce(sum(events_consumed), 0) FROM (SELECT DISTINCT ON (consumer_id) events_consumed FROM consumer_health "
              "ORDER BY consumer_id, reported_at DESC) x")
        dlq = q("SELECT count(*) FROM data_quality_events WHERE sent_to_dlq")
        lag = q("SELECT consumer_lag FROM consumer_health ORDER BY reported_at DESC LIMIT 1")
        if dlq and dlq[0][0] >= expected_dlq and lag and lag[0][0] == 0:
            break
        time.sleep(2)
    time.sleep(8)

    # ------------------------------------------------------------------ consistency checks
    note("checks")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    ev = subprocess.run([sys.executable, "-m", "aquaops_stream.evaluation.fault_replay", "--out", str(ROOT / "reports" / "p1" / "fi")],
                        cwd=ROOT, env=env, capture_output=True, text=True)
    import pandas as pd
    eq = pd.read_csv(ROOT / "reports" / "p1" / "fi" / "stream_db_vs_batch.csv")
    checks = {
        "telemetry_rows": q("SELECT count(*) FROM telemetry_events")[0][0],
        "distinct_event_ids": q("SELECT count(DISTINCT event_id) FROM telemetry_events")[0][0],
        "score_rows": q("SELECT count(*) FROM anomaly_scores")[0][0],
        "events_applied_total": int(q("SELECT sum(events_applied) FROM pipeline_checkpoints")[0][0]),
        "streams_checkpointed": q("SELECT count(*) FROM pipeline_checkpoints")[0][0],
        "late_or_gap_rows": q("SELECT count(*) FROM telemetry_events WHERE arrival_status <> 'next'")[0][0],
        "dlq_rows": q("SELECT count(*) FROM data_quality_events WHERE sent_to_dlq")[0][0],
        "dlq_by_reason": dict(q("SELECT reason, count(*) FROM data_quality_events WHERE sent_to_dlq GROUP BY 1")),
        "duplicate_redeliveries_recorded": q("SELECT count(*) FROM data_quality_events WHERE category='duplicate'")[0][0],
        "duplicate_incident_ids": q("SELECT count(*) - count(DISTINCT incident_id) FROM anomaly_incidents")[0][0],
        "consumer_starts": q("SELECT count(DISTINCT (consumer_id, started_at)) FROM consumer_health")[0][0],
        "db_write_failures_reported": q("SELECT coalesce(sum(m), 0) FROM (SELECT max(db_write_failures) m FROM consumer_health "
                                        "GROUP BY consumer_id, started_at) x")[0][0],
        "streams_equal_to_batch": int(eq.equals_batch.sum()) if "equals_batch" in eq else int(
            ((eq.n_outside_tolerance == 0) & (eq.alarm_mismatches == 0) & eq.undefined_positions_identical & eq.complete_stream).sum()),
        "streams_compared": len(eq),
        "max_abs_score_diff": float(eq.max_abs_score_diff.max()),
        "expected_dlq_from_injection": expected_dlq,
        "evaluation_exit_code": ev.returncode,
    }
    passed = {
        "one row per event": checks["telemetry_rows"] == TOTAL == checks["distinct_event_ids"],
        "one score per event": checks["score_rows"] == TOTAL,
        "each event applied to detector state exactly once": checks["events_applied_total"] == TOTAL,
        "stored scores equal P0 batch on all 12 streams": checks["streams_equal_to_batch"] == 12,
        "no late/gap artefacts from restarts": checks["late_or_gap_rows"] == 0,
        "every injected bad message reached the DLQ": checks["dlq_rows"] == expected_dlq,
        "no duplicate incidents": checks["duplicate_incident_ids"] == 0,
    }
    result = {"run_at_utc": datetime.now(timezone.utc).isoformat(), "duration_s": round(time.monotonic() - t_start, 1),
              "total_events": TOTAL, "timeline": LOG, "producer_runs": [first, second, third], "checks": checks, "passed": passed,
              "all_passed": all(passed.values()), "synthetic_data": True,
              "environment": "single-host docker compose in a cloud sandbox; see docs/p1/FAILURE_INJECTION.md"}
    out = ROOT / "reports" / "p1" / "failure_injection.json"
    out.write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps({"checks": checks, "passed": passed}, indent=2, default=str))
    sys.exit(0 if result["all_passed"] else 1)


if __name__ == "__main__":
    main()
