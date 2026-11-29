"""Apply DMS full-load + CDC records to a current-state snapshot (reference implementation).

Rules (the Spark job ``glue_cdc_apply`` implements the same ones; a test checks they agree):

* order by ``dms_change_seq`` (full-load rows = ``FULL_LOAD_SEQ``, i.e. before every change),
  never by file arrival, so a late file cannot overwrite newer state;
* exact duplicate records (same key, sequence and operation, e.g. a re-delivered file) are dropped;
* a change older than the snapshot's sequence for that key is ``late_superseded`` and ignored;
* ``D`` keeps a tombstone (``_deleted = true``) with its sequence, so an older insert that
  arrives later cannot resurrect a deleted row.
"""
from __future__ import annotations

from typing import Any, Iterable

from aquaops_aws.cdc.tables import CHANGE_SEQ, COMMIT_TS, FULL_LOAD_SEQ, OP, STREAM_POS


def seq_of(r: dict[str, Any]) -> str:
    return r.get(CHANGE_SEQ) or FULL_LOAD_SEQ


def apply_changes(snapshot: dict[tuple, dict[str, Any]], changes: Iterable[dict[str, Any]], pk: list[str]
                  ) -> dict[str, int]:
    stats = {"inserts": 0, "updates": 0, "deletes": 0, "duplicates": 0, "late_superseded": 0}
    seen: set[tuple] = set()
    for c in sorted(changes, key=seq_of):
        key = tuple(c[k] for k in pk)
        ident = (key, seq_of(c), c[OP])
        if ident in seen:
            stats["duplicates"] += 1
            continue
        seen.add(ident)
        cur = snapshot.get(key)
        if cur is not None:
            if cur["_seq"] == seq_of(c) and cur["_op"] == c[OP]:
                stats["duplicates"] += 1                  # same change already in the snapshot (re-run)
                continue
            if cur["_seq"] >= seq_of(c):
                stats["late_superseded"] += 1
                continue
        body = {k: v for k, v in c.items() if k not in (OP, CHANGE_SEQ, STREAM_POS, COMMIT_TS)}
        if c[OP] == "D":
            snapshot[key] = {**(cur or body), **{k: c[k] for k in pk}, "_deleted": True, "_seq": seq_of(c), "_op": "D",
                             "_commit_ts": c.get(COMMIT_TS)}
            stats["deletes"] += 1
        else:
            stats["updates" if cur is not None and not cur["_deleted"] else "inserts"] += 1
            snapshot[key] = {**body, "_deleted": False, "_seq": seq_of(c), "_op": c[OP], "_commit_ts": c.get(COMMIT_TS)}
    return stats


def live_rows(snapshot: dict[tuple, dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in snapshot.values() if not r["_deleted"]]
