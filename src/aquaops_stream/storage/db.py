"""Database connections with bounded retry and backoff."""
from __future__ import annotations

import logging
import random
import time
from typing import Callable, TypeVar

import psycopg

from aquaops_stream.settings import DbSettings

log = logging.getLogger(__name__)
T = TypeVar("T")

TRANSIENT = (psycopg.OperationalError, psycopg.errors.AdminShutdown, psycopg.errors.CannotConnectNow,
             psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected)


def connect(settings: DbSettings, autocommit: bool = False) -> psycopg.Connection:
    conn = psycopg.connect(**settings.connect_kwargs(), autocommit=autocommit)  # type: ignore[arg-type]
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
    if not autocommit:
        conn.commit()
    return conn


def backoff_delays(attempts: int, base_s: float = 0.5, cap_s: float = 15.0, rng: random.Random | None = None) -> list[float]:
    """Exponential backoff with full jitter; deterministic when ``rng`` is seeded."""
    r = rng or random.Random()
    return [r.uniform(0, min(cap_s, base_s * 2 ** i)) for i in range(attempts)]


def with_retry(fn: Callable[[], T], attempts: int = 6, base_s: float = 0.5, cap_s: float = 15.0,
               on_failure: Callable[[int, BaseException], None] | None = None) -> T:
    """Run ``fn``; on a transient database error wait and retry, at most ``attempts`` times in total."""
    delays = backoff_delays(attempts - 1, base_s, cap_s)
    for i in range(attempts):
        try:
            return fn()
        except TRANSIENT as e:  # noqa: PERF203
            if on_failure:
                on_failure(i + 1, e)
            if i == attempts - 1:
                raise
            log.warning("database operation failed (attempt %d/%d): %s; retrying in %.1fs",
                        i + 1, attempts, type(e).__name__, delays[i])
            time.sleep(delays[i])
    raise AssertionError("unreachable")
