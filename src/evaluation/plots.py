"""Static report figures (matplotlib). Fixed categorical order, thin marks, recessive axes."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
DETECTOR_COLOR = {"static_threshold": SERIES[0], "physics_residual": SERIES[1], "isolation_forest": SERIES[2]}
FAULT_SHADE = {"leak": "#f4723033", "stuck_blowdown": "#6a4ce233", "makeup_meter_drift": "#f2a60033", "fan_staging": "#99999933"}


def _style(ax: plt.Axes) -> None:
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(TEXT2)
    ax.tick_params(colors=TEXT2, labelsize=8)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def residual_plot(path: Path, panels: Sequence[Mapping[str, object]], title: str) -> None:
    """Each panel: time, residual (L/h), threshold (L/h) or None, events frame, label."""
    fig, axes = plt.subplots(len(panels), 1, figsize=(11, 2.8 * len(panels)), sharex=False)
    axes = np.atleast_1d(axes)
    for ax, p in zip(axes, panels):
        t = pd.DatetimeIndex(p["time"])  # type: ignore[arg-type]
        ev: pd.DataFrame = p["events"]  # type: ignore[assignment]
        for _, r in ev.iterrows():
            ax.axvspan(r["start_time_utc"], r["end_time_utc"], color=FAULT_SHADE[r["fault_type"]], linewidth=0)
        ax.plot(t, p["residual"], color=SERIES[0], linewidth=0.8, label="water-balance residual (12 h mean, recalibrated)")
        ax.axhline(0, color=TEXT2, linewidth=0.6)
        ax.set_ylabel("L/h", color=TEXT2, fontsize=8)
        ax.set_title(str(p["label"]), loc="left", fontsize=9, color=TEXT)
        _style(ax)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in FAULT_SHADE.values()]
    axes[0].legend([axes[0].lines[0], *handles], ["residual", *FAULT_SHADE.keys()], fontsize=7, ncol=5, loc="upper left", frameon=False)
    fig.suptitle(title, x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.text(0.01, 0.005, "Synthetic facility measurements (synthetic=true) driven by real Open-Meteo weather.", fontsize=7, color=TEXT2)
    fig.tight_layout(rect=(0, 0.02, 1, 0.97))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def pd_curves(path: Path, df: pd.DataFrame, title: str, target: float) -> None:
    """Detection probability vs leak size; one panel per site x mode, one line per detector."""
    keys = list(df.groupby(["site", "mode"]).groups)
    ncol = 2
    nrow = int(np.ceil(len(keys) / ncol))
    fig, axes = plt.subplots(nrow, ncol, figsize=(10, 2.9 * nrow), squeeze=False)
    for ax, (site, mode) in zip(axes.ravel(), keys):
        sub = df[(df.site == site) & (df["mode"] == mode)]
        for det, g in sub.groupby("detector"):
            g = g.sort_values("leak_lph")
            g = g[g.leak_lph > 0]
            col = DETECTOR_COLOR.get(str(det), SERIES[3])
            if "pd_ci95_low" in g:
                ax.fill_between(g.leak_lph, g.pd_ci95_low, g.pd_ci95_high, color=col, alpha=0.15, linewidth=0)
            ax.plot(g.leak_lph, g.pd, marker="o", markersize=3, linewidth=1.5, color=col, label=det)
        ax.axhline(target, color=TEXT2, linewidth=0.7, linestyle="--")
        ax.set_xscale("log")
        ax.set_ylim(-0.02, 1.02)
        ax.set_title(f"{site} - {mode}", loc="left", fontsize=9, color=TEXT)
        ax.set_xlabel("leak size (L/h)", fontsize=8, color=TEXT2)
        ax.set_ylabel("P(detect)", fontsize=8, color=TEXT2)
        _style(ax)
    for ax in axes.ravel()[len(keys):]:
        ax.set_visible(False)
    axes[0, 0].legend(fontsize=7, frameon=False)
    fig.suptitle(title, x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def sensitivity_plot(path: Path, mdl: pd.DataFrame, scenarios: Sequence[str], title: str) -> None:
    """MDL by uncertainty scenario; one panel per detector, one line per site x mode."""
    dets = list(mdl.detector.unique())
    fig, axes = plt.subplots(1, len(dets), figsize=(4.2 * len(dets), 3.4), squeeze=False)
    combos = list(mdl.groupby(["site", "mode"]).groups)
    x = np.arange(len(scenarios))
    for ax, det in zip(axes.ravel(), dets):
        for i, (site, mode) in enumerate(combos):
            g = mdl[(mdl.detector == det) & (mdl.site == site) & (mdl["mode"] == mode)].set_index("scenario").reindex(scenarios)
            col = SERIES[i % len(SERIES)]
            xo = x + (i - len(combos) / 2) * 0.04
            ax.plot(xo, g.mdl_point_lph, marker="o", markersize=4, linewidth=1.2, color=col, label=f"{site}/{mode}")
            lo = g.mdl_optimistic_lph.fillna(g.mdl_point_lph)
            hi = g.mdl_conservative_lph.fillna(g.max_leak_tested_lph)
            ax.vlines(xo, lo, hi, color=col, linewidth=1.0, alpha=0.6)
        ax.set_xticks(x, scenarios, fontsize=8)
        if (mdl[mdl.detector == det].mdl_point_lph > 0).any():
            ax.set_yscale("log")
            ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
            ax.yaxis.set_minor_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}" if str(int(v))[0] in "25" else ""))
        else:
            ax.text(0.5, 0.5, "target not reached in tested range", transform=ax.transAxes, ha="center", fontsize=8, color=TEXT2)
        ax.set_title(det, loc="left", fontsize=9, color=TEXT)
        ax.set_ylabel("MDL (L/h): point, bar = Wilson bracket", fontsize=8, color=TEXT2)
        _style(ax)
    axes[0, 0].legend(fontsize=6, frameon=False)
    fig.suptitle(title, x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, dpi=130)
    plt.close(fig)
