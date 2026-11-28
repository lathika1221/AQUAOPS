"""Repeatable local benchmark of the P1 pipeline (docker compose, single host).

    python benchmarks/run_benchmark.py            # writes benchmarks/results/p1_benchmark.json

Fixed conditions: empty volumes; all 12 simulated streams of the 2024 test year
(105,408 events); 6 raw-topic partitions; one containerised consumer, batch size 500;
images and Python packages pinned in compose.yaml / requirements-p1.txt.

Two phases:
A. throughput   unpaced replay (--speed 0) of all 105,408 events; measures producer and
                consumer throughput, consumer lag, DB batch latency and resource use.
B. latency      run first: paced replay at ~300 events/s (below consumer capacity) of June 2023,
                so end-to-end latency reflects processing rather than queueing.

These numbers describe this machine and this Docker setup only. They are not a
production capacity estimate.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import psycopg  # noqa: E402

from aquaops_stream.settings import DbSettings  # noqa: E402

TOTAL = 105_408


def sh(*a: str, env: dict | None = None) -> str:
    r = subprocess.run(list(a), cwd=ROOT, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if r.returncode:
        raise RuntimeError(f"{' '.join(a)}: {r.stderr[-600:]}")
    return r.stdout.strip()


def q(sql: str, *a):
    with psycopg.connect(**DbSettings.from_env("owner").connect_kwargs()) as c:  # type: ignore[arg-type]
        return c.execute(sql, a).fetchall()


def replay(*extra: str) -> dict:
    out = sh(sys.executable, "-m", "aquaops_stream.replay", *extra, env={"PYTHONPATH": str(ROOT / "src")})
    return json.loads(out[out.index("{"):])


class StatsSampler(threading.Thread):
    """docker stats every few seconds for the stack containers (CPU %, memory MiB)."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.samples: list[dict] = []
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                out = sh("docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}")
                t = time.time()
                for line in out.splitlines():
                    name, cpu, mem = line.split("|")
                    used = mem.split("/")[0].strip()
                    mib = float(used[:-3]) * (1024 if used.endswith("GiB") else 1) if used.endswith(("MiB", "GiB")) else None
                    self.samples.append({"t": t, "name": name, "cpu_pct": float(cpu.rstrip("%")), "mem_mib": mib})
            except Exception:  # noqa: BLE001
                pass
            self.stop.wait(3)

    def summary(self) -> dict:
        out: dict = {}
        for s in self.samples:
            d = out.setdefault(s["name"], {"cpu": [], "mem": []})
            d["cpu"].append(s["cpu_pct"])
            if s["mem_mib"] is not None:
                d["mem"].append(s["mem_mib"])
        return {k: {"cpu_pct_mean": round(sum(v["cpu"]) / len(v["cpu"]), 1), "cpu_pct_max": max(v["cpu"]),
                    "mem_mib_max": max(v["mem"]) if v["mem"] else None, "samples": len(v["cpu"])} for k, v in out.items()}


def wait_count(n: int, timeout: float = 1800) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if q("SELECT count(*) FROM telemetry_events")[0][0] >= n:
            return
        time.sleep(0.5)
    raise TimeoutError(n)


def pct(sql: str, *a) -> dict:
    r = q(f"SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY x), percentile_cont(0.95) WITHIN GROUP (ORDER BY x), "
          f"percentile_cont(0.99) WITHIN GROUP (ORDER BY x), max(x), count(*) FROM ({sql}) s", *a)[0]
    return {"p50": r[0], "p95": r[1], "p99": r[2], "max": r[3], "n": r[4]}


def main() -> None:
    sh("docker", "compose", "down", "-v", "--remove-orphans")
    sh("docker", "compose", "up", "-d", "redpanda", "timescaledb")
    sh("docker", "compose", "run", "--rm", "migrate")
    sh("docker", "compose", "up", "-d", "consumer")
    time.sleep(8)
    stats = StatsSampler()
    stats.start()

    # ---------------------------------------------------------------- B. paced latency (June 2023, before the 2024 streams)
    tb = time.time()
    prod_b = replay("--site", "all", "--mode", "all", "--dataset", "both", "--speed", "90000", "--start", "2023-06-01",
                    "--end", "2023-06-30", "--replay-id", "bench-latency")
    n_b = 12 * 30 * 24
    wait_count(n_b)
    lat_b = pct("SELECT extract(epoch FROM processed_time - ingestion_time)::float8 * 1000 AS x FROM telemetry_events")
    phase_b = {"events": n_b, "target_rate_eps": 300, "producer": prod_b, "end_to_end_latency_ms": lat_b,
               "duration_s": round(time.time() - tb, 1)}
    # ---------------------------------------------------------------- A. throughput (all of 2024; streams restart cold after the 6-month gap)
    t0 = time.time()
    prod = replay("--site", "all", "--mode", "all", "--dataset", "both", "--speed", "0", "--replay-id", "bench-throughput")
    wait_count(TOTAL + n_b)
    t1 = time.time()
    first, last = q("SELECT min(processed_time), max(processed_time) FROM telemetry_events WHERE event_time >= '2024-01-01'")[0]
    consumer_s = (last - first).total_seconds()
    health = q("SELECT max(consumer_lag), max(throughput_eps), max(db_ms_p50), max(db_ms_p95), max(db_ms_max) FROM consumer_health "
               "WHERE reported_at BETWEEN %s AND %s", datetime.fromtimestamp(t0, timezone.utc), datetime.fromtimestamp(t1 + 10, timezone.utc))[0]
    lat_a = pct("SELECT extract(epoch FROM processed_time - ingestion_time)::float8 * 1000 AS x FROM telemetry_events "
                "WHERE event_time >= '2024-01-01'")
    phase_a = {
        "events": TOTAL, "producer": prod, "producer_throughput_eps": prod["producer_throughput_eps"],
        "consumer_wall_s": round(consumer_s, 2), "consumer_throughput_eps": round(TOTAL / consumer_s, 1),
        "replay_to_fully_persisted_s": round(t1 - t0, 1), "max_consumer_lag_reported": health[0],
        "max_rolling_throughput_eps_reported": health[1],
        "db_batch_ms": {"p50_max_over_reports": health[2], "p95_max_over_reports": health[3], "max": health[4]},
        "end_to_end_latency_ms_unpaced": lat_a,
        "note": "unpaced: the producer outruns the consumer, so latency here is mostly time spent queued in Redpanda",
    }
    stats.stop.set()
    stats.join(5)
    res = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(), "synthetic_data": True,
        "conditions": {"host": platform.node(), "cpus": os.cpu_count(), "python": platform.python_version(),
                       "platform": platform.platform(), "docker": sh("docker", "version", "--format", "{{.Server.Version}}"),
                       "redpanda_image": "redpandadata/redpanda:v25.3.18 (dev-container, --smp=1, --memory=1G)",
                       "timescaledb_image": "timescale/timescaledb:2.30.2-pg17 (default settings)",
                       "consumer": "1 container, batch 500, 6 partitions", "dataset": "12 streams x 8,784 h (2024)",
                       "mem_total_gib": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)},
        "throughput": phase_a, "paced_latency": phase_b, "resources": stats.summary(),
        "caveat": "Single-host docker compose benchmark in a shared cloud sandbox. It is not a production capacity estimate.",
    }
    out = ROOT / "benchmarks" / "results" / "p1_benchmark.json"
    out.write_text(json.dumps(res, indent=2, default=str))
    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
