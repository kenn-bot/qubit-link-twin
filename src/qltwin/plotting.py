"""作图（matplotlib，Agg 后端，无交互窗口）。

图里统一用英文坐标轴标签，避免中文字体缺失导致方块字；中文说明放在报告正文里。
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

C_DATA = "#1f4e79"
C_FIT = "#d9480f"
C_ALT = "#2b8a3e"
C_WARN = "#c92a2a"
C_LIMIT = "#c92a2a"
C_GRID = "#d9d9d9"


def _style(ax, xlabel: str, ylabel: str, title: str | None = None) -> None:
    ax.grid(True, color=C_GRID, lw=0.6, alpha=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, fontsize=10.5, loc="left")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _save(fig, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(p, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return p


# --------------------------------------------------------------------------- #
# 链路类
# --------------------------------------------------------------------------- #
def plot_resonator_fit(freq_hz, s21_meas, s21_fit, path, title: str = "Readout chain S21 and fit",
                       data_label: str = "chain model", zoom_hz: float = 12e6) -> Path:
    """上：|S21|（dB）全带；中：谐振附近放大；下：拟合残差（dB）。"""
    f = np.asarray(freq_hz) / 1e9
    y = 20 * np.log10(np.maximum(np.abs(s21_meas), 1e-15))
    yh = 20 * np.log10(np.maximum(np.abs(s21_fit), 1e-15))
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(7.4, 7.2),
                                        gridspec_kw={"height_ratios": [2.6, 2.2, 1.2]})
    ax1.plot(f[::3], y[::3], "o", ms=2.2, color=C_DATA, alpha=0.5, label=data_label)
    ax1.plot(f, yh, "-", lw=1.5, color=C_FIT, label="model fit")
    _style(ax1, "", "|S21| (dB)", title)
    ax1.legend(frameon=False, fontsize=8.5, loc="lower right")
    # 放大：谐振中心附近 ±zoom
    f_c = f[int(np.argmin(yh))]
    m = (f >= f_c - zoom_hz / 1e9) & (f <= f_c + zoom_hz / 1e9)
    if m.sum() >= 4:
        ax2.plot(f[m], y[m], "o", ms=3.0, color=C_DATA, alpha=0.6)
        ax2.plot(f[m], yh[m], "-", lw=1.6, color=C_FIT)
        ax2.set_xlim(f[m][0], f[m][-1])
        _style(ax2, "", "|S21| (dB)", f"zoom ±{zoom_hz/1e6:g} MHz around resonance")
    ax3.plot(f[::3], (y - yh)[::3], "o", ms=2.2, color=C_ALT, alpha=0.6)
    ax3.axhline(0, color="k", lw=0.6)
    _style(ax3, "frequency (GHz)", "residual (dB)")
    return _save(fig, path)


def plot_lines(x, curves: Mapping[str, np.ndarray], path, xlabel: str, ylabel: str,
               title: str | None = None, hline: tuple[float, str] | None = None,
               ylim: tuple[float, float] | None = None) -> Path:
    fig, ax = plt.subplots(figsize=(7.4, 4.2))
    colors = [C_DATA, C_FIT, C_ALT, "#5f3dc4", "#0b7285"]
    for i, (label, y) in enumerate(curves.items()):
        ax.plot(x, y, lw=1.6, color=colors[i % len(colors)], label=label)
    if hline is not None:
        ax.axhline(hline[0], color=C_LIMIT, ls="--", lw=1.1)
        ax.text(0.995, hline[0], f" {hline[1]}", color=C_LIMIT, fontsize=8, va="bottom", ha="right",
                transform=ax.get_yaxis_transform())
    _style(ax, xlabel, ylabel, title)
    if ylim:
        ax.set_ylim(*ylim)
    ax.legend(frameon=False, fontsize=8.5)
    return _save(fig, path)


def plot_vswr(freq_hz, curves: Mapping[str, np.ndarray], path, limit: float | None = None,
              title: str = "Source-port VSWR (XY drive line)") -> Path:
    f = np.asarray(freq_hz) / 1e9
    fig, ax = plt.subplots(figsize=(7.4, 4.0))
    colors = [C_DATA, C_FIT, C_ALT, "#5f3dc4"]
    for i, (label, y) in enumerate(curves.items()):
        ax.plot(f, y, lw=1.6, color=colors[i % len(colors)], label=label)
    if limit is not None:
        ax.axhline(limit, color=C_LIMIT, ls="--", lw=1.1)
        ax.text(0.995, limit, f" interlock limit VSWR={limit}", color=C_LIMIT, fontsize=8,
                va="bottom", ha="right", transform=ax.get_yaxis_transform())
    _style(ax, "frequency (GHz)", "VSWR", title)
    ax.set_ylim(0.95, max(1.15, float(np.nanmax([np.nanmax(v) for v in curves.values()])) * 1.12))
    ax.legend(frameon=True, framealpha=0.92, edgecolor="none", fontsize=8.3, loc="center left")
    return _save(fig, path)


def plot_stage_profile(tables: Mapping[str, Sequence[dict]], path,
                       title: str = "Power along the chain (forward / backward)") -> Path:
    """各平面（元件之后）的前向（实线）/ 反向（虚线）功率剖面：每条线一个场景。"""
    fig, ax = plt.subplots(figsize=(8.6, 4.3))
    colors = [C_DATA, C_FIT, C_ALT]
    names = None
    for i, (label, rows) in enumerate(tables.items()):
        x = np.arange(len(rows))
        yf = [r["p_fwd_dbm"] for r in rows]
        yb = [r["p_back_dbm"] for r in rows]
        ax.plot(x, yf, "o-", ms=3.5, lw=1.5, color=colors[i % len(colors)], label=f"{label} (forward)")
        ax.plot(x, yb, "x--", ms=4.5, lw=1.1, color=colors[i % len(colors)], alpha=0.65, label=f"{label} (backward)")
        if names is None:
            names = [f"{r['stage']}" for r in rows]
    ax.set_xticks(np.arange(len(names)))
    ax.set_xticklabels(names, rotation=55, ha="right", fontsize=7.5)
    _style(ax, "stage (after component)", "power (dBm)", title)
    ax.legend(frameon=False, fontsize=7.6, ncol=2)
    return _save(fig, path)


# --------------------------------------------------------------------------- #
# 比特类
# --------------------------------------------------------------------------- #
def plot_rabi(t_ns, pe, t_fit_ns, pe_fit, annot: str, path) -> Path:
    fig, ax = plt.subplots(figsize=(7.2, 4.0))
    ax.plot(t_ns, pe, "o", ms=5, color=C_DATA, label="QuTiP simulation")
    ax.plot(t_fit_ns, pe_fit, "-", lw=1.7, color=C_FIT, label="fit")
    _style(ax, "drive pulse length t (ns)", "excited-state population P$_e$", "Single-qubit Rabi oscillation")
    ax.text(0.98, 0.04, annot, transform=ax.transAxes, ha="right", va="bottom", fontsize=9,
            bbox=dict(boxstyle="round,pad=0.35", fc="#fff8f0", ec="#f0c9a0"))
    ax.legend(frameon=False, fontsize=8.5, loc="upper right")
    ax.set_ylim(-0.05, 1.05)
    return _save(fig, path)


def plot_chevron(t_ns, det_mhz, pe2d, path) -> Path:
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    im = ax.pcolormesh(t_ns, det_mhz, pe2d, shading="auto", cmap="viridis", vmin=0, vmax=1)
    cb = fig.colorbar(im, ax=ax)
    cb.set_label("P$_e$")
    _style(ax, "drive pulse length t (ns)", "drive detuning (MHz)", "Rabi chevron (Duffing 4-level)")
    return _save(fig, path)


def plot_ramsey(tau_ns, pe, tau_fit_ns, pe_fit, annot: str, path, title="Ramsey fringes") -> Path:
    fig, ax = plt.subplots(figsize=(7.2, 4.0))
    ax.plot(tau_ns, pe, "o", ms=4.2, color=C_DATA, label="QuTiP simulation")
    ax.plot(tau_fit_ns, pe_fit, "-", lw=1.6, color=C_FIT, label="fit")
    _style(ax, "free precession time τ (ns)", "excited-state population P$_e$", title)
    ax.text(0.98, 0.04, annot, transform=ax.transAxes, ha="right", va="bottom", fontsize=9,
            bbox=dict(boxstyle="round,pad=0.35", fc="#fff8f0", ec="#f0c9a0"))
    ax.legend(frameon=False, fontsize=8.5, loc="upper right")
    ax.set_ylim(-0.05, 1.05)
    return _save(fig, path)


def plot_t1(t_us, pe, t_fit_us, pe_fit, annot: str, path) -> Path:
    fig, ax = plt.subplots(figsize=(7.2, 4.0))
    ax.plot(t_us, pe, "o", ms=4.5, color=C_DATA, label="QuTiP simulation")
    ax.plot(t_fit_us, pe_fit, "-", lw=1.6, color=C_FIT, label="fit")
    _style(ax, "time (µs)", "excited-state population P$_e$", "Energy relaxation T1")
    ax.text(0.98, 0.6, annot, transform=ax.transAxes, ha="right", va="bottom", fontsize=9,
            bbox=dict(boxstyle="round,pad=0.35", fc="#fff8f0", ec="#f0c9a0"))
    ax.legend(frameon=False, fontsize=8.5, loc="upper right")
    return _save(fig, path)


def plot_readout_iq(smp_g, smp_e, alpha_g, alpha_e, annot: str, path) -> Path:
    fig, ax = plt.subplots(figsize=(5.6, 5.0))
    n = min(2500, len(smp_g))
    ax.plot(np.real(smp_g[:n]), np.imag(smp_g[:n]), ".", ms=3, color=C_DATA, alpha=0.35, label="qubit |g⟩")
    ax.plot(np.real(smp_e[:n]), np.imag(smp_e[:n]), ".", ms=3, color=C_FIT, alpha=0.35, label="qubit |e⟩")
    ax.plot([alpha_g.real], [alpha_g.imag], "o", ms=10, mfc="white", mec=C_DATA, mew=2)
    ax.plot([alpha_e.real], [alpha_e.imag], "o", ms=10, mfc="white", mec=C_FIT, mew=2)
    ax.annotate("", xy=(alpha_e.real, alpha_e.imag), xytext=(alpha_g.real, alpha_g.imag),
                arrowprops=dict(arrowstyle="<->", color="k", lw=1.3))
    _style(ax, "I (quadrature)", "Q (quadrature)", "Dispersive readout pointer states (heterodyne)")
    ax.text(0.98, 0.03, annot, transform=ax.transAxes, ha="right", va="bottom", fontsize=8.8,
            bbox=dict(boxstyle="round,pad=0.35", fc="#fff8f0", ec="#f0c9a0"))
    ax.legend(frameon=False, fontsize=8.5, loc="upper left", markerscale=3)
    ax.set_aspect("equal", adjustable="datalim")
    return _save(fig, path)


def plot_readout_fidelity(nbars, fids, path) -> Path:
    fig, ax = plt.subplots(figsize=(7.0, 4.0))
    ax.semilogx(nbars, fids, "o-", ms=5, lw=1.6, color=C_DATA)
    _style(ax, "readout photons n̄", "single-shot assignment fidelity", "Readout fidelity vs photon number")
    ax.set_ylim(0.4, 1.02)
    return _save(fig, path)


# --------------------------------------------------------------------------- #
# 联锁 / 爬坡
# --------------------------------------------------------------------------- #
def plot_power_ramp(p_src, p_fwd, p_ref, limit_fwd: float, limit_ref: float,
                    trip_index: int | None, path, vswr=None, vswr_limit: float | None = None) -> Path:
    """功率爬坡：左轴样品面前向/反射功率 + 两条限值；右轴 VSWR。"""
    fig, ax = plt.subplots(figsize=(7.6, 4.3))
    x = np.asarray(p_src)
    ax.plot(x, p_fwd, "o-", ms=4, lw=1.5, color=C_DATA, label="P forward @ sample")
    ax.plot(x, p_ref, "s-", ms=4, lw=1.5, color=C_FIT, label="P reflected @ sample")
    ax.axhline(limit_fwd, color=C_DATA, ls="--", lw=1.0, alpha=0.7)
    ax.axhline(limit_ref, color=C_FIT, ls="--", lw=1.0, alpha=0.7)
    ax.text(x[-1], limit_fwd, f" forward limit {limit_fwd:g} dBm", color=C_DATA, fontsize=8, va="bottom", ha="right")
    ax.text(x[-1], limit_ref, f" reflected limit {limit_ref:g} dBm", color=C_FIT, fontsize=8, va="bottom", ha="right")
    if trip_index is not None:
        ax.axvline(x[trip_index], color=C_WARN, lw=1.2, ls=":")
        ax.text(x[trip_index], ax.get_ylim()[0], f" interlock trip @ {x[trip_index]:g} dBm", color=C_WARN,
                fontsize=8.5, rotation=90, va="bottom", ha="right")
    _style(ax, "source power (dBm)", "power at sample plane (dBm)", "Power ramp with safety interlock")
    ax.legend(frameon=True, framealpha=0.92, edgecolor="none", fontsize=8.5, loc="lower right")
    if vswr is not None:
        ax2 = ax.twinx()
        ax2.plot(x, vswr, "^--", ms=4, lw=1.2, color=C_ALT, alpha=0.9, label="VSWR @ source")
        ax2.set_ylabel("VSWR @ source", color=C_ALT)
        ax2.tick_params(axis="y", colors=C_ALT)
        if vswr_limit is not None:
            ax2.axhline(vswr_limit, color=C_ALT, ls=":", lw=1.0, alpha=0.8)
            ax2.text(x[0], vswr_limit, f" VSWR limit {vswr_limit}", color=C_ALT, fontsize=8, va="bottom")
        ax2.spines["top"].set_visible(False)
    return _save(fig, path)
