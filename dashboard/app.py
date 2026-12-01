"""AQUAOPS operations dashboard (Streamlit). Reads TimescaleDB with the read-only dashboard role.

    streamlit run dashboard/app.py

Every view shows that the facility data are SIMULATED. The dashboard can record a
human acknowledgement on an incident; it has no way to control equipment.

Public demonstration mode (AQUAOPS_PUBLIC_READONLY=1, deploy/p1): the dashboard connects as
the public read-only database user (SELECT on aquaops_public views only), shows a read-only
indicator and renders no write controls. The database refuses writes regardless of the UI.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import psycopg
import streamlit as st
from plotly.subplots import make_subplots

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aquaops_stream.app import queries as Q  # noqa: E402
from aquaops_stream.settings import DbSettings, MODES, SITES, public_readonly  # noqa: E402
from aquaops_stream.storage.db import connect  # noqa: E402

st.set_page_config(page_title="AQUAOPS operations (simulated)", page_icon="💧", layout="wide")

INK = "#1f2937"
SERIES = {"a": "#2563eb", "b": "#0d9488", "c": "#d97706", "d": "#7c3aed", "alarm": "#dc2626", "muted": "#9ca3af"}
SEV_COLOUR = {"high": "#dc2626", "medium": "#d97706", "low": "#2563eb"}
PUBLIC = public_readonly()
READONLY_LABEL = ("READ-ONLY PUBLIC DEMONSTRATION: this dashboard cannot change any data. Incident review and every other "
                  "write action are disabled, and the database account behind it has read-only access.")
VIEWS = ["Global overview", "Site monitoring", "Cooling intelligence", "Incident centre", "Research and evaluation",
         "Pipeline monitoring"]


@st.cache_resource(show_spinner=False)
def _conn():
    return connect(DbSettings.from_env("public" if PUBLIC else "reader"))


def conn():
    c = _conn()
    if c.closed or c.broken:
        _conn.clear()
        c = _conn()
    return c


def banner() -> None:
    if PUBLIC:
        st.markdown(
            f"<div data-testid='aquaops-readonly' style='background:#e0f2fe;border:1px solid #0284c7;border-radius:6px;"
            f"padding:8px 12px;margin-bottom:8px;color:#0c4a6e;font-size:0.9rem'>🔒 {READONLY_LABEL}</div>",
            unsafe_allow_html=True)
    st.markdown(
        f"<div style='background:#fef3c7;border:1px solid #f59e0b;border-radius:6px;padding:8px 12px;margin-bottom:8px;"
        f"color:#78350f;font-size:0.9rem'>{Q.SIM_LABEL}</div>", unsafe_allow_html=True)


def fig_layout(fig: go.Figure, height: int = 320, title: str | None = None) -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40 if title else 10, b=10), title=title,
                      legend=dict(orientation="h", y=-0.18, yanchor="top", x=0.0, xanchor="left"), hovermode="x unified",
                      font=dict(color=INK), plot_bgcolor="white")
    fig.update_xaxes(showgrid=True, gridcolor="#f3f4f6")
    fig.update_yaxes(showgrid=True, gridcolor="#f3f4f6")
    return fig


def fmt(v, digits: int = 1, unit: str = "") -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "-"
    return f"{v:,.{digits}f}{unit}"


def stream_picker(key: str) -> tuple[str, str, str, datetime, datetime] | None:
    s = Q.streams(conn())
    if s.empty:
        st.info("No telemetry loaded yet." if PUBLIC else
                "No telemetry yet. Start a replay: `python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 3600`")
        return None
    sites = [x for x in SITES if s.facility_id.str.contains(f"-{x}-").any()]
    c1, c2, c3, c4 = st.columns([1, 1, 1, 2])
    site = c1.selectbox("Site", sites, key=f"{key}-site", format_func=str.title)
    modes = [m for m in MODES if ((s.cooling_mode == m) & s.facility_id.str.contains(f"-{site}-")).any()]
    mode = c2.selectbox("Cooling mode", modes, key=f"{key}-mode")
    facs = sorted(s[(s.cooling_mode == mode) & s.facility_id.str.contains(f"-{site}-")].facility_id)
    fac = c3.selectbox("Simulated facility", facs, key=f"{key}-fac", index=len(facs) - 1,
                       help="sim-<site>-clean replays the clean dataset; sim-<site>-fault_injected replays P0's fault-injected dataset")
    latest = pd.Timestamp(s[(s.facility_id == fac) & (s.cooling_mode == mode)].last_event_time.iloc[0]).to_pydatetime()
    lo = datetime(latest.year, 1, 1, tzinfo=timezone.utc)
    rng = c4.slider("Time range (simulated UTC)", min_value=lo, max_value=latest, value=(max(lo, latest - timedelta(days=14)), latest),
                    step=timedelta(hours=6), format="YYYY-MM-DD HH:mm", key=f"{key}-range")
    return site, mode, fac, rng[0], rng[1]


# ----------------------------------------------------------------------------- views
def view_overview() -> None:
    st.subheader("Global overview")
    ov = Q.overview(conn(), 30)
    if ov.empty:
        st.info("No telemetry stored yet.")
        return
    inc = Q.incidents(conn(), ["open"])
    ps = Q.pipeline_summary(conn())
    h = ps["health"]
    lag = int(h.consumer_lag.fillna(0).sum()) if len(h) else None
    # two rows of three: six columns cut the date and counts off at laptop widths ("2024-12...")
    c = st.columns(3) + st.columns(3)
    c[0].metric("Sites monitored", ov.site.nunique(), help=f"{len(ov)} simulated streams")
    c[1].metric("Latest telemetry", pd.Timestamp(ov.latest_event_time.max()).strftime("%Y-%m-%d"),
                help=f"simulated event time (UTC): {pd.Timestamp(ov.latest_event_time.max()):%Y-%m-%d %H:%M}")
    c[2].metric("Active incidents", len(inc))
    c[3].metric("Thermal violation h (30 d)", int(ov.thermal_violation_hours.sum()))
    c[4].metric("Consumer lag", "-" if lag is None else f"{lag:,}")
    c[5].metric("Events processed", f"{ps['telemetry_rows']:,}")
    st.caption("KPIs cover the last 30 simulated days of each stream. Water volumes assume 1 kg = 1 L. Net consumption is "
               "metered makeup minus blowdown (evaporation + drift + any unaccounted loss).")
    show = ov.assign(
        latest_event_time=pd.to_datetime(ov.latest_event_time).dt.strftime("%Y-%m-%d %H:%M"),
        withdrawal_m3=ov.withdrawal_m3.round(0), net_consumption_m3=ov.net_consumption_m3.round(0),
        consumptive_l_per_kwh_it=ov.consumptive_l_per_kwh_it.round(3), withdrawal_l_per_kwh_it=ov.withdrawal_l_per_kwh_it.round(3),
        cooling_energy_mwh=ov.cooling_energy_mwh.round(1), cooling_pue_proxy=ov.cooling_pue_proxy.round(3),
    )[["facility_id", "site", "cooling_mode", "latest_event_time", "withdrawal_m3", "net_consumption_m3",
       "withdrawal_l_per_kwh_it", "consumptive_l_per_kwh_it", "cooling_energy_mwh", "cooling_pue_proxy", "thermal_violation_hours"]]
    st.dataframe(show, hide_index=True, use_container_width=True)
    cc = st.columns(2)
    fig = go.Figure()
    for i, (fid, g) in enumerate(ov.groupby("facility_id")):
        fig.add_bar(x=g.site.str.title() + " / " + g.cooling_mode, y=g.consumptive_l_per_kwh_it, name=fid,
                    marker_color=list(SERIES.values())[i % 4])
    cc[0].plotly_chart(fig_layout(fig, 300, "Net consumptive intensity (L per kWh IT, 30 d)"), use_container_width=True)
    fig = go.Figure()
    for i, (fid, g) in enumerate(ov.groupby("facility_id")):
        fig.add_bar(x=g.site.str.title() + " / " + g.cooling_mode, y=g.cooling_pue_proxy, name=fid,
                    marker_color=list(SERIES.values())[i % 4])
    fig.update_yaxes(range=[1.0, max(1.3, float(ov.cooling_pue_proxy.max()) + 0.02)])
    cc[1].plotly_chart(fig_layout(fig, 300, "Cooling energy proxy: (IT + cooling power) / IT"), use_container_width=True)
    st.caption("The cooling energy proxy excludes UPS, power distribution and other overheads, so it is not a facility PUE.")
    if len(inc):
        st.markdown("**Active incidents**")
        st.dataframe(inc[["severity", "title", "facility_id", "cooling_mode", "first_observed", "last_observed", "hours_active"]],
                     hide_index=True, use_container_width=True)


def view_site() -> None:
    st.subheader("Site monitoring")
    sel = stream_picker("site")
    if not sel:
        return
    site, mode, fac, a, b = sel
    ts = Q.site_timeseries(conn(), fac, mode, a, b)
    if ts.empty:
        st.info("No data in this range.")
        return
    last = ts.iloc[-1]
    c = st.columns(5)
    c[0].metric("Makeup (withdrawal)", fmt(last.makeup_kg_h / 1000, 2, " m³/h"))
    c[1].metric("Blowdown", fmt(last.blowdown_kg_h / 1000, 2, " m³/h"))
    c[2].metric("Conductivity", fmt(last.conductivity_us_cm, 0, " µS/cm"))
    c[3].metric("Anomaly score", fmt(last.anomaly_score, 2), help=f"calibrated threshold {fmt(last.threshold, 2)}")
    c[4].metric("Supply temperature", fmt(last.t_supply_c, 1, " °C"), delta=None if pd.isna(last.supply_shortfall_c) or
                not last.supply_shortfall_c else f"+{last.supply_shortfall_c:.1f} K over setpoint", delta_color="inverse")
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.06,
                        subplot_titles=("Water flows (kg/h)", "Basin conductivity (µS/cm)", "Physics anomaly score"))
    fig.add_scatter(x=ts.time, y=ts.makeup_kg_h, name="makeup (metered)", line_color=SERIES["a"], row=1, col=1)
    fig.add_scatter(x=ts.time, y=ts.blowdown_kg_h, name="blowdown (metered)", line_color=SERIES["b"], row=1, col=1)
    fig.add_scatter(x=ts.time, y=ts.evaporation_model_kg_h, name="evaporation (model estimate)", line=dict(color=SERIES["c"], dash="dot"),
                    row=1, col=1)
    fig.add_scatter(x=ts.time, y=ts.conductivity_us_cm, name="conductivity", line_color=SERIES["d"], row=2, col=1, showlegend=False)
    fig.add_scatter(x=ts.time, y=ts.anomaly_score, name="anomaly score", line_color=INK, row=3, col=1)
    fig.add_scatter(x=ts.time, y=ts.threshold, name="threshold", line=dict(color=SERIES["alarm"], dash="dash"), row=3, col=1)
    al = ts[ts.alarm.fillna(False).astype(bool)]
    fig.add_scatter(x=al.time, y=al.anomaly_score, mode="markers", name="alarm", marker=dict(color=SERIES["alarm"], size=6), row=3, col=1)
    st.plotly_chart(fig_layout(fig, 640), use_container_width=True)
    st.caption(f"{fac} / {mode}; bucket {Q.bucket_for(a, b)}. Evaporation is the nominal P0 model on measured inputs, not a measurement.")
    inc = Q.incidents(conn(), facility_id=fac, mode=mode, limit=50)
    if len(inc):
        st.markdown("**Incidents for this stream**")
        st.dataframe(inc[["severity", "status", "title", "first_observed", "last_observed", "hours_active", "peak_score"]],
                     hide_index=True, use_container_width=True)


def view_cooling() -> None:
    st.subheader("Cooling intelligence")
    sel = stream_picker("cool")
    if not sel:
        return
    site, mode, fac, a, b = sel
    ts = Q.site_timeseries(conn(), fac, mode, a, b)
    if ts.empty:
        st.info("No data in this range.")
        return
    c = st.columns(2)
    fig = go.Figure()
    fig.add_scatter(x=ts.time, y=ts.t_db_c, name="dry bulb", line_color=SERIES["c"])
    fig.add_scatter(x=ts.time, y=ts.t_wb_c, name="wet bulb", line_color=SERIES["a"])
    fig.add_scatter(x=ts.time, y=ts.t_supply_c, name="facility supply", line_color=INK)
    fig.add_scatter(x=ts.time, y=ts.supply_setpoint_c, name="supply setpoint", line=dict(color=SERIES["alarm"], dash="dash"))
    c[0].plotly_chart(fig_layout(fig, 320, "Weather and supply temperature (°C)"), use_container_width=True)
    fig = go.Figure()
    fig.add_bar(x=ts.time, y=ts.supply_shortfall_c, name="thermal shortfall (K)", marker_color=SERIES["alarm"])
    c[1].plotly_chart(fig_layout(fig, 320, "Thermal shortfall: supply above setpoint (K)"), use_container_width=True)
    fig = go.Figure()
    fig.add_scatter(x=ts.time, y=ts.makeup_kg_h, name="makeup = withdrawal", line_color=SERIES["a"])
    fig.add_scatter(x=ts.time, y=ts.evaporation_model_kg_h, name="evaporation (model)", line_color=SERIES["c"])
    fig.add_scatter(x=ts.time, y=ts.blowdown_kg_h, name="blowdown = discharge", line_color=SERIES["b"])
    fig.add_scatter(x=ts.time, y=ts.drift_model_kg_h, name="drift (model)", line_color=SERIES["d"])
    fig.add_scatter(x=ts.time, y=ts.net_consumption_kg_h, name="net consumption (makeup - blowdown)", line=dict(color=INK, dash="dot"))
    c[0].plotly_chart(fig_layout(fig, 320, "Water balance (kg/h)"), use_container_width=True)
    fig = go.Figure()
    fig.add_scatter(x=ts.time, y=ts.w_compressor_kw, name="compressor", stackgroup="p", line_color=SERIES["a"])
    fig.add_scatter(x=ts.time, y=ts.pump_kw, name="pumps", stackgroup="p", line_color=SERIES["b"])
    fig.add_scatter(x=ts.time, y=ts.fan_kw, name="fans", stackgroup="p", line_color=SERIES["c"])
    c[1].plotly_chart(fig_layout(fig, 320, "Cooling energy (kW)"), use_container_width=True)
    hrs = int((ts.n).sum())
    st.caption(f"{hrs:,} hours in range. Evaporation and drift are estimates from the P0 nominal model on measured IT load and "
               "weather; makeup, blowdown and conductivity are simulated meter readings; supply temperature and power are simulated "
               "plant values.")


def view_incidents() -> None:
    st.subheader("Incident centre")
    st.caption("Incidents describe abnormal physics residuals on simulated telemetry. They are not confirmed physical faults. "
               "Every recommendation is advisory and requires human approval; AQUAOPS takes no automated action.")
    c = st.columns(4)
    statuses = c[0].multiselect("Status", ["open", "cleared_pending_review", "acknowledged", "closed"],
                                default=["open", "cleared_pending_review"])
    site = c[1].selectbox("Site", ["all", *SITES], format_func=str.title)
    mode = c[2].selectbox("Cooling mode", ["all", *MODES])
    df = Q.incidents(conn(), statuses or None, None if site == "all" else site, None if mode == "all" else mode)
    c[3].metric("Incidents shown", len(df))
    if df.empty:
        st.info("No incidents match the filter.")
        return
    counts = df.groupby(["category", "severity"]).size().reset_index(name="n")
    fig = go.Figure()
    for sev in ("high", "medium", "low"):
        g = counts[counts.severity == sev]
        fig.add_bar(y=g.category, x=g.n, name=sev, orientation="h", marker_color=SEV_COLOUR[sev])
    fig.update_layout(barmode="stack")
    st.plotly_chart(fig_layout(fig, 260, "Incidents by category and severity"), use_container_width=True)
    st.dataframe(df[["incident_id", "severity", "status", "title", "facility_id", "cooling_mode", "first_observed", "last_observed",
                     "hours_active", "peak_score"]], hide_index=True, use_container_width=True)
    pick = st.selectbox("Incident detail", df.incident_id, format_func=lambda i: f"{i}  {df.set_index('incident_id').title[i]}")
    d = Q.incident(conn(), pick)
    if not d:
        return
    l, r = st.columns([3, 2])
    with l:
        st.markdown(f"#### {d['title']}  ·  :{('red' if d['severity'] == 'high' else 'orange' if d['severity'] == 'medium' else 'blue')}"
                    f"[{d['severity']}]  ·  {d['status']}")
        st.write(f"{d['facility_id']} / {d['cooling_mode']}  ·  first observed {d['first_observed']}  ·  last observed "
                 f"{d['last_observed']}  ·  {d['hours_active']} h active  ·  synthetic data: {d['synthetic']}")
        rec = d["recommendations"]
        st.markdown(f"**Interpretation.** {rec.get('interpretation', '')}")
        st.markdown("**Recommended investigation steps (require human approval)**")
        for s in rec.get("steps", []):
            st.markdown(f"{s['order']}. {s['action']}")
        st.caption(f"Approval status: {rec.get('approval_status')} · automated action: {rec.get('automated_action')}")
        t0 = pd.Timestamp(d["first_observed"]).to_pydatetime() - timedelta(days=3)
        t1 = pd.Timestamp(d["last_observed"]).to_pydatetime() + timedelta(days=2)
        sc = Q.scores(conn(), d["facility_id"], d["cooling_mode"], t0, t1)
        if len(sc):
            fig = go.Figure()
            for k, col in (("z_water", SERIES["a"]), ("z_valve", SERIES["b"]), ("z_cond", SERIES["d"])):
                fig.add_scatter(x=sc.event_time, y=sc[k], name=k, line_color=col)
            fig.add_scatter(x=sc.event_time, y=sc.anomaly_score, name="score", line=dict(color=INK, width=2))
            fig.add_hline(y=float(sc.calibrated_threshold.iloc[0]), line_dash="dash", line_color=SERIES["alarm"])
            fig.add_vrect(x0=d["first_observed"], x1=d["last_observed"], fillcolor="#fee2e2", opacity=0.5, line_width=0)
            st.plotly_chart(fig_layout(fig, 300, "Timeline: residual z-scores and score (dashed = threshold)"), use_container_width=True)
    with r:
        st.markdown("**Detector evidence**")
        st.json(d["evidence"], expanded=False)
        if PUBLIC:
            st.info("Human review is disabled in this read-only public demonstration. In a local deployment an operator "
                    "records reviews here; no review ever triggers equipment action.")
            if d.get("acknowledged_at") is not None and not pd.isna(d.get("acknowledged_at")):
                st.caption(f"Reviewed at {d['acknowledged_at']} (reviewer details are not public).")
            return
        with st.form(f"ack-{pick}"):
            st.markdown("**Human review**")
            who = st.text_input("Operator name")
            note = st.text_area("Note (findings, decision)")
            close = st.checkbox("Close incident (investigation complete)")
            if st.form_submit_button("Record review"):
                try:
                    ok = Q.acknowledge_incident(conn(), pick, who, note, close)
                    st.success("Review recorded. No equipment action was taken.") if ok else st.error("Incident not found.")
                except ValueError as e:
                    st.error(str(e))
        if d.get("acknowledged_by"):
            st.caption(f"Reviewed by {d['acknowledged_by']} at {d['acknowledged_at']}: {d.get('operator_note') or ''}")


def view_research() -> None:
    st.subheader("Research and evaluation")
    st.caption("All results below come from simulated facilities on real ERA5 weather (2024 test year). They are not real-world "
               "validation.")
    t = Q.research_tables()
    if "p1_equivalence" in t:
        st.markdown("**Streaming versus batch P0 detector on identical ordered inputs**")
        st.dataframe(t["p1_equivalence"][["site", "mode", "variant", "n_events", "restart_every", "max_abs_score_diff",
                                          "alarm_mismatches", "warming_up_events", "equivalent"]], hide_index=True, use_container_width=True)
    if "p1_equivalence_db" in t:
        st.markdown("**End to end: scores stored by the Kafka consumer versus the batch detector**")
        st.dataframe(t["p1_equivalence_db"], hide_index=True, use_container_width=True)
    if "p1_fault_replay_summary" in t:
        st.markdown("**Fault replay through the streaming pipeline (P1) compared with the P0 batch evaluation**")
        st.dataframe(t["p1_fault_replay_summary"], hide_index=True, use_container_width=True)
    if "p1_fault_replay_by_event" in t:
        ev = t["p1_fault_replay_by_event"]
        f = ev[ev.is_fault]
        fig = go.Figure()
        for i, (ft, g) in enumerate(f.groupby("fault_type")):
            fig.add_scatter(x=g.severity, y=g.delay_h_p1, mode="markers", name=ft, marker=dict(size=9, color=list(SERIES.values())[i % 4]))
        st.plotly_chart(fig_layout(fig, 300, "Detection delay by fault severity (h; missing = not detected)"), use_container_width=True)
    if "p1_incident_classification" in t:
        st.markdown("**Incident category versus injected fault type (fault-injected replay)**")
        st.dataframe(t["p1_incident_classification"], hide_index=True, use_container_width=True)
    if "p1_thresholds" in t:
        st.markdown("**P1 thresholds (fitted from processed CSV) versus P0 batch thresholds**")
        st.dataframe(t["p1_thresholds"], hide_index=True, use_container_width=True)
    c = st.columns(2)
    if "p0_minimum_detectable_leak" in t:
        m = t["p0_minimum_detectable_leak"]
        c[0].markdown("**P0 baseline: minimum detectable leak (typical uncertainty)**")
        c[0].dataframe(m[m.scenario == "typical"][["site", "mode", "detector", "mdl_status", "mdl_point_lph", "fa_clean_test_mean_per_30d"]],
                       hide_index=True, use_container_width=True)
    if "p0_forecast_performance" in t:
        c[1].markdown("**P0 forecast comparison (makeup, test year)**")
        c[1].dataframe(t["p0_forecast_performance"][["site", "mode", "horizon_h", "model", "mae_m3h", "wape_pct"]],
                       hide_index=True, use_container_width=True)
    if not t:
        st.info("No evaluation files found under reports/.")


def view_pipeline() -> None:
    st.subheader("Pipeline monitoring")
    ps = Q.pipeline_summary(conn())
    # two rows of four: eight columns cut the six-digit counts off at laptop widths ("210,8...")
    c = st.columns(4) + st.columns(4)
    for col, (label, v) in zip(c, [("Published", ps["events_published"]), ("Processed", ps["telemetry_rows"]),
                                   ("Rejected", ps["rejected"]), ("DLQ", ps["dlq"]), ("Duplicates", ps["duplicates"]),
                                   ("Late", ps["late"]), ("Gaps", ps["gaps"]), ("Scores", ps["scores"])]):
        col.metric(label, f"{v:,}")
    h = ps["health"]
    if len(h):
        c = st.columns(4)
        c[0].metric("Consumer lag", f"{int(h.consumer_lag.fillna(0).sum()):,}")
        c[1].metric("Throughput (events/s)", fmt(h.throughput_eps.fillna(0).sum(), 0))
        c[2].metric("DB write failures", int(h.db_write_failures.sum()))
        c[3].metric("Consumer starts recorded", len(Q.consumer_starts(conn())))
        hist = Q.health_history(conn(), datetime.now(timezone.utc) - timedelta(hours=6))
        if len(hist):
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            for cid, g in hist.groupby("consumer_id"):
                fig.add_scatter(x=g.reported_at, y=g.throughput_eps, name=f"{cid} events/s", line_color=SERIES["a"])
                fig.add_scatter(x=g.reported_at, y=g.consumer_lag, name=f"{cid} lag", line_color=SERIES["c"], secondary_y=True)
            st.plotly_chart(fig_layout(fig, 300, "Throughput and consumer lag (wall-clock, last 6 h)"), use_container_width=True)
        st.markdown("**Consumers**")
        st.dataframe(h.drop(columns=["lag_by_partition"]), hide_index=True, use_container_width=True)
    lat = Q.latency(conn())
    if len(lat):
        q = lat.latency_ms.quantile([0.5, 0.95, 0.99])
        st.caption(f"End-to-end latency (producer publish to database commit), last {len(lat):,} events: p50 {q[0.5]:,.0f} ms, "
                   f"p95 {q[0.95]:,.0f} ms, p99 {q[0.99]:,.0f} ms. With an unpaced replay this mostly measures queueing.")
    c = st.columns(2)
    c[0].markdown("**Data-quality and DLQ events**")
    c[0].dataframe(Q.dq_breakdown(conn()), hide_index=True, use_container_width=True)
    c[1].markdown("**Consumer starts and restarts**")
    c[1].dataframe(Q.consumer_starts(conn()), hide_index=True, use_container_width=True)
    st.markdown("**Replay runs**")
    rr = Q.replay_runs(conn())
    st.dataframe(rr.drop(columns=["parameters"]) if len(rr) else rr, hide_index=True, use_container_width=True)


def main() -> None:
    st.sidebar.markdown("## 💧 AQUAOPS")
    st.sidebar.caption("Cooling-water operations · P1" + (" · read-only public demo" if PUBLIC else ""))
    view = st.sidebar.radio("View", VIEWS, label_visibility="collapsed")
    auto = st.sidebar.toggle("Auto-refresh every 10 s", value=False)
    st.sidebar.markdown("---")
    st.sidebar.caption("Simulated facilities only. Monitoring and decision support; no equipment control.")
    banner()
    fn = {VIEWS[0]: view_overview, VIEWS[1]: view_site, VIEWS[2]: view_cooling, VIEWS[3]: view_incidents,
          VIEWS[4]: view_research, VIEWS[5]: view_pipeline}[view]
    try:
        if auto and view in (VIEWS[0], VIEWS[5]):
            st.fragment(run_every=10)(fn)()
        else:
            fn()
        st.session_state["_db_retry"] = False
    except psycopg.OperationalError:
        # the cached connection died (database restart, network blip): reconnect once on a fresh run
        _conn.clear()
        if not st.session_state.get("_db_retry"):
            st.session_state["_db_retry"] = True
            st.rerun()
        st.error("Database unavailable. The dashboard reconnects automatically; reload in a moment.")
    except Exception as e:  # noqa: BLE001  - show a readable message, never credentials
        st.error(f"Database query failed ({type(e).__name__}). Is the stack running? See docs/p1/OPERATIONS.md.")


main()
