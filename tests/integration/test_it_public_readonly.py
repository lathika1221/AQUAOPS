"""Public read-only demo role (migration V005) against a real TimescaleDB.

1. Public dashboard queries succeed through the aquaops_public views.
2. INSERT / UPDATE / DELETE / TRUNCATE / DDL / role management fail in the database, also when the
   session explicitly turns off the read-only transaction default (so privileges, not the
   read-only default, are what refuse the write).
3. Base tables, schema_migrations, operator names and notes, and internal state are not readable.
4. Local development keeps human incident acknowledgement (aquaops_dashboard role).
5. V005 applies on top of an existing V001-V004 database with data and leaves the existing roles working.
"""
from __future__ import annotations

import shutil
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from aquaops_stream.app import queries as Q
from aquaops_stream.detection.model import load_model
from aquaops_stream.processing.processor import Message, Processor
from aquaops_stream.settings import DbSettings
from aquaops_stream.storage.db import connect
from aquaops_stream.storage.migrate import MIGRATIONS, bootstrap_public_user, migrate
from aquaops_stream.storage.repository import Repository
from p1_helpers import key_of, make_event, payload

T0 = datetime(2019, 1, 1, tzinfo=timezone.utc)
FAC = "sim-chennai-clean"
BASE_TABLES = ["telemetry_events", "anomaly_scores", "anomaly_incidents", "pipeline_checkpoints", "replay_runs",
               "data_quality_events", "consumer_health"]


def _load(app: DbSettings, n: int = 400, start: int = 0) -> None:
    repo = Repository(connect(app))
    p = Processor({("chennai", "warm_water"): load_model("chennai", "warm_water")}, repo, f"it-public-{uuid.uuid4().hex[:6]}", "it")
    evs = []
    for i in range(start, start + n):
        over = {"supply_setpoint_c": 32.0, "t_supply_c": 32.0}
        if 300 <= i < 306:
            over.update(thermal_feasible=False, supply_shortfall_c=1.2, t_supply_c=33.2)
        if 340 <= i < 380:
            over.update(makeup_kg_h=30000.0)
        evs.append(make_event(i, site="chennai", mode="warm_water", variant="clean", t0=T0, **over))
    for k in range(0, n, 100):
        res = p.process([Message("raw", 0, i, key_of(e), payload(e)) for i, e in enumerate(evs[k:k + 100], start=start + k)])
        repo.write_batch(res.telemetry, res.scores, res.incidents.values(), res.dq, res.checkpoints)
        p.commit_state(res)
    repo.conn.close()


@pytest.fixture(scope="module")
def public(dbs):
    user = f"aquaops_public_it_{uuid.uuid4().hex[:6]}"
    pw = uuid.uuid4().hex
    bootstrap_public_user(dbs["owner"], user, pw)
    _load(dbs["app"])
    s = replace(dbs["reader"], user=user, password=pw)
    yield s
    with psycopg.connect(**dbs["owner"].connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
        c.execute(f'DROP OWNED BY "{user}"')
        c.execute(f'DROP ROLE IF EXISTS "{user}"')


def _rw(s: DbSettings) -> psycopg.Connection:
    """Public connection with the read-only transaction default explicitly switched off."""
    c = psycopg.connect(**s.connect_kwargs(), autocommit=True)  # type: ignore[arg-type]
    c.execute("SET default_transaction_read_only = off")
    return c


def test_public_dashboard_queries_succeed(public):
    c = connect(public)
    ov = Q.overview(c, 30)
    assert FAC in set(ov.facility_id)
    ts = Q.site_timeseries(c, FAC, "warm_water", T0, T0 + timedelta(hours=399))
    assert len(ts) == 400 and ts.anomaly_score.notna().any()
    assert len(Q.streams(c)) >= 1
    inc = Q.incidents(c, facility_id=FAC)
    assert len(inc) and inc.synthetic.all()
    d = Q.incident(c, inc.incident_id.iloc[0])
    assert d["recommendations"]["approval_required"] is True and d["automated_action_taken"] is False
    assert len(Q.scores(c, FAC, "warm_water", T0, T0 + timedelta(days=30))) == 400
    ps = Q.pipeline_summary(c)
    assert ps["telemetry_rows"] >= 400 and ps["scores"] >= 400
    for fn in (Q.incident_counts, Q.dq_breakdown, Q.replay_runs, Q.consumer_starts, Q.latency, Q.latest_health):
        fn(c)
    Q.health_history(c, datetime.now(timezone.utc) - timedelta(hours=1))
    assert c.execute("SELECT count(*) FROM telemetry_daily").fetchone()[0] >= 1
    c.close()


def test_session_is_read_only_by_default(public):
    with connect(public) as c:
        assert c.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
        assert c.execute("SHOW search_path").fetchone()[0].startswith("aquaops_public")
        with pytest.raises((psycopg.errors.ReadOnlySqlTransaction, psycopg.errors.InsufficientPrivilege)):
            c.execute("DELETE FROM anomaly_incidents")


@pytest.mark.parametrize("stmt", [
    "INSERT INTO telemetry_events (event_id) VALUES ('x')",
    "INSERT INTO public.replay_runs (replay_id, started_at, status, parameters, streams) VALUES ('x', now(), 'r', '{}', '[]')",
    "INSERT INTO aquaops_public.replay_runs (replay_id, started_at, status, parameters) VALUES ('x', now(), 'r', '{}')",
    "UPDATE anomaly_incidents SET status = 'closed'",
    "UPDATE public.anomaly_incidents SET status = 'closed'",
    "UPDATE aquaops_public.anomaly_incidents SET acknowledged_at = now()",
    "DELETE FROM telemetry_events",
    "DELETE FROM public.anomaly_scores",
    "DELETE FROM aquaops_public.pipeline_checkpoints",
    "TRUNCATE public.telemetry_events",
    "TRUNCATE aquaops_public.telemetry_events",
    "CREATE TABLE public.x_public (a int)",
    "CREATE TABLE aquaops_public.x_public (a int)",
    "CREATE VIEW aquaops_public.x_view AS SELECT 1",
    "DROP VIEW aquaops_public.telemetry_events",
    "DROP TABLE public.anomaly_scores",
    "ALTER TABLE public.anomaly_incidents ADD COLUMN x int",
    "CREATE ROLE x_public_escalation LOGIN",
    "GRANT aquaops_writer TO CURRENT_USER",
    "CREATE SCHEMA x_public_schema",
    "REFRESH MATERIALIZED VIEW public.telemetry_daily",
])
def test_writes_and_ddl_fail_in_the_database(public, stmt):
    with _rw(public) as c:
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.ObjectNotInPrerequisiteState,
                            psycopg.errors.FeatureNotSupported, psycopg.errors.WrongObjectType)) as e:
            c.execute(stmt)
        # every refusal is a privilege / ownership refusal, never a missing-object accident
        assert not isinstance(e.value, psycopg.errors.UndefinedTable)


def test_acknowledge_query_is_refused_for_public(public):
    with _rw(public) as c:
        iid = c.execute("SELECT incident_id FROM anomaly_incidents LIMIT 1").fetchone()[0]
        c.autocommit = False
        # the view's operator columns are not updatable and the role has no UPDATE privilege
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.FeatureNotSupported)):
            Q.acknowledge_incident(c, iid, "intruder", "should fail")
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE anomaly_incidents SET status = 'acknowledged', acknowledged_at = now() WHERE incident_id = %s",
                      (iid,))
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE public.anomaly_incidents SET status = 'acknowledged', acknowledged_by = 'x' WHERE incident_id = %s",
                      (iid,))


@pytest.mark.parametrize("table", [*BASE_TABLES, "schema_migrations", "telemetry_daily"])
def test_base_tables_are_not_readable(public, table):
    with _rw(public) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(f"SELECT 1 FROM public.{table} LIMIT 1")


def test_sensitive_columns_are_not_exposed(public, dbs):
    with psycopg.connect(**dbs["owner"].connect_kwargs(), autocommit=True) as o:  # type: ignore[arg-type]
        o.execute("UPDATE anomaly_incidents SET acknowledged_by = 'secret-operator', operator_note = 'private note', "
                  "status = 'acknowledged', acknowledged_at = now() WHERE facility_id = %s", (FAC,))
    with connect(public) as c:
        row = c.execute("SELECT acknowledged_by, operator_note, acknowledged_at FROM anomaly_incidents "
                        "WHERE facility_id = %s LIMIT 1", (FAC,)).fetchone()
        assert row[0] is None and row[1] is None and row[2] is not None
        cols = {r[0]: {x for x in r[1]} for r in c.execute(
            "SELECT table_name, array_agg(column_name::text) FROM information_schema.columns "
            "WHERE table_schema = 'aquaops_public' GROUP BY 1").fetchall()}
    assert "detector_state" not in cols["pipeline_checkpoints"] and "incident_state" not in cols["pipeline_checkpoints"]
    assert "kafka_offset" not in cols["pipeline_checkpoints"]
    assert "detail" not in cols["data_quality_events"] and "kafka_offset" not in cols["data_quality_events"]
    assert "streams" not in cols["replay_runs"]
    assert "kafka_offset" not in cols["telemetry_events"]


def test_public_role_grants_are_select_only(dbs):
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
        rows = c.execute("""SELECT table_schema, table_name, privilege_type FROM information_schema.role_table_grants
                            WHERE grantee = 'aquaops_public_reader'""").fetchall()
        assert rows and {r[2] for r in rows} == {"SELECT"} and {r[0] for r in rows} == {"aquaops_public"}
        col = c.execute("SELECT count(*) FROM information_schema.column_privileges WHERE grantee = 'aquaops_public_reader' "
                        "AND privilege_type <> 'SELECT'").fetchone()[0]
        assert col == 0
        flags = c.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolbypassrls FROM pg_roles "
                          "WHERE rolname = 'aquaops_public_reader'").fetchone()
        assert flags == (False, False, False, False, False)


def test_new_views_in_public_schema_get_select_only(dbs, public):
    with psycopg.connect(**dbs["owner"].connect_kwargs(), autocommit=True) as o:  # type: ignore[arg-type]
        o.execute("CREATE VIEW aquaops_public.it_new_view AS SELECT facility_id FROM public.telemetry_events")
        o.execute("CREATE TABLE public.it_new_internal (a int)")
    try:
        with _rw(public) as c:
            c.execute("SELECT * FROM aquaops_public.it_new_view").fetchall()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT * FROM public.it_new_internal")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("INSERT INTO aquaops_public.it_new_view VALUES ('x')")
    finally:
        with psycopg.connect(**dbs["owner"].connect_kwargs(), autocommit=True) as o:  # type: ignore[arg-type]
            o.execute("DROP VIEW aquaops_public.it_new_view")
            o.execute("DROP TABLE public.it_new_internal")


def test_local_dashboard_role_keeps_acknowledgement(dbs, public):
    c = connect(dbs["reader"])
    inc = Q.incidents(c, facility_id=FAC)
    assert Q.acknowledge_incident(c, inc.incident_id.iloc[0], "local-operator", "reviewed locally")
    d = Q.incident(c, inc.incident_id.iloc[0])
    assert d["status"] == "acknowledged" and d["acknowledged_by"] == "local-operator"
    c.close()


def test_public_user_cannot_reuse_other_login_names(dbs):
    with pytest.raises(RuntimeError):
        bootstrap_public_user(dbs["owner"], dbs["reader"].user, "x")
    with pytest.raises(RuntimeError):
        bootstrap_public_user(dbs["owner"], dbs["owner"].user, "x")


def test_v005_upgrades_an_existing_v004_database(dbs, tmp_path):
    """Existing local database (V001-V004 with data and an acknowledged incident) -> apply V005 -> all roles work."""
    owner = DbSettings.from_env("owner")
    name = f"aquaops_it_up_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(**owner.connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        o = replace(owner, dbname=name)
        old = tmp_path / "migrations"
        old.mkdir()
        for f in sorted(MIGRATIONS.glob("V00[1-4]__*.sql")):
            shutil.copy(f, old / f.name)
        assert len(migrate(o, old)) == 4
        app, reader = replace(dbs["app"], dbname=name), replace(dbs["reader"], dbname=name)
        _load(app, n=350)
        with connect(reader) as c:
            iid = Q.incidents(c, facility_id=FAC).incident_id.iloc[0]
            assert Q.acknowledge_incident(c, iid, "before-upgrade", "")
        assert migrate(o) == ["V005__public_readonly_demo_role.sql"]
        assert migrate(o) == []                                       # idempotent
        user, pw = f"aquaops_public_up_{uuid.uuid4().hex[:6]}", uuid.uuid4().hex
        bootstrap_public_user(o, user, pw)
        pub = replace(reader, user=user, password=pw)
        with connect(pub) as c:
            assert Q.site_timeseries(c, FAC, "warm_water", T0, T0 + timedelta(days=30)).n.sum() == 350
            assert Q.incident(c, iid)["status"] == "acknowledged"
            assert Q.incident(c, iid)["acknowledged_by"] is None
        _load(app, n=50, start=350)                                   # pipeline keeps writing after the upgrade
        with connect(reader) as c:
            assert Q.site_timeseries(c, FAC, "warm_water", T0, T0 + timedelta(days=30)).n.sum() == 400
            assert Q.acknowledge_incident(c, iid, "after-upgrade", "", close=True)
            assert Q.incident(c, iid)["status"] == "closed"
        with psycopg.connect(**owner.connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            c.execute(f'DROP ROLE IF EXISTS "{user}"')
    finally:
        with psycopg.connect(**owner.connect_kwargs(), autocommit=True) as c:  # type: ignore[arg-type]
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
