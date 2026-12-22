"""纯仿真研究 1：链路 S 参数 / VSWR / 插入损耗 / 反射功率（不涉及仪器）。

产出
----
* ``figures/s21_resonance.png``      读出链整链 S21（仿真）+ 自动拟合
* ``figures/vswr_mismatch.png``      XY 驱动链：三种失配情形的源端口 VSWR
* ``figures/s11_xy.png``             XY 驱动链输入反射 |S11|（dB）
* ``figures/stage_power_profile.png`` XY 链逐平面 前向/反向 功率剖面
* ``data/link_*.csv`` 与 ``data/link_summary.json``
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from .chains import build_readout_chain, build_xy_chain
from .config import apply_overrides
from .plotting import plot_lines, plot_resonator_fit, plot_stage_profile, plot_vswr
from .resonator_fit import fit_resonator
from .skrf_link import make_freq, s_db
from .workflow import design_twin

XY_CASES = {
    "nominal": {},
    "room connector VSWR 2.2": {"xy": {"input.1": {"vswr": 2.2, "mismatch_phase": 0.0}}},
    "room adapter 0.5 pF shunt": {"xy": {"input.1": {"kind": "mismatch_capacitor", "capacitance_ff": 500.0}}},
    "4 nH bond wire (10 mK)": {"xy": {"input.10": {"inductance_nh": 4.0}}},
}
#: 逐平面剖面图只画前三个"源端口能看到差别"的情形（键合线失配在室温端口看不见，留在 CSV 里）
_PROFILE_CASES = 3


def _write_csv(path: Path, header: list[str], rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def run_link_study(cfg: dict, out_dir: str | Path, xy_cases: dict | None = None) -> dict:
    """跑链路研究。

    ``xy_cases`` 缺省用 :data:`XY_CASES`；可视化操作台（``qltwin ui``）会传入按滑块
    参数生成的失配用例（label → overrides），其余流程完全一致。
    """
    cases = XY_CASES if xy_cases is None else xy_cases
    out = Path(out_dir)
    fig_dir, data_dir = out / "figures", out / "data"
    fig_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    sw = cfg["sweep"]
    freq = make_freq(float(sw["start_hz"]), float(sw["stop_hz"]), int(sw["points"]))
    f_ghz = freq.f / 1e9
    f_op = float(cfg["link_demo"]["operating_freq_hz"])
    p_ro = float(cfg["link_demo"]["readout_power_dbm"])

    # ------------------------------------------------------------------ #
    # 读出链：整链 S21 → 拟合 → 与设计真值对比
    # ------------------------------------------------------------------ #
    chain_ro = build_readout_chain(freq, cfg)
    w_ro = chain_ro.waves(p_source_dbm=p_ro)
    fit = fit_resonator(freq.f, w_ro.s21)
    truth = design_twin(cfg)
    model = fit.model_full(freq.f)

    fig_s21 = plot_resonator_fit(freq.f, w_ro.s21, model, fig_dir / "s21_resonance.png",
                                 title="Readout chain S21 (chain model) and automatic fit",
                                 data_label="chain model (scikit-rf)", zoom_hz=12e6)
    _write_csv(
        data_dir / "link_readout_s21.csv",
        ["freq_hz", "s21_db", "s21_phase_deg", "model_db", "s11_db", "vswr_source"],
        [[f"{f:.1f}", f"{d:.5f}", f"{p:.4f}", f"{md:.5f}", f"{s11d:.4f}", f"{v:.5f}"]
         for f, d, p, md, s11d, v in zip(freq.f, s_db(w_ro.s21), np.rad2deg(np.angle(w_ro.s21)),
                                         s_db(model), s_db(w_ro.s11), w_ro.vswr)],
    )

    rows_ro = chain_ro.stage_table(w_ro, f_op)
    s21_db = s_db(w_ro.s21)
    iso = next(c for c in chain_ro.components if c.kind == "isolator")
    iso_fwd_db = float(s_db(iso.network.s[:, 1, 0])[0])
    iso_rev_db = float(s_db(iso.network.s[:, 0, 1])[0])
    ro_at_op = next(r for r in rows_ro if r["after"] == "readout_resonator")
    ro_summary = {
        "fit": fit.to_dict(),
        "truth": {"fr_hz": truth.fr_hz, "qi": truth.qi, "qc": truth.qc, "ql": truth.ql,
                  "kappa_hz": truth.kappa_hz, "notch_depth_db": truth.notch_depth_db},
        "fit_error": {
            "fr_hz": fit.fr_hz - truth.fr_hz, "qi_rel": fit.qi / truth.qi - 1.0, "qc_rel": fit.qc / truth.qc - 1.0,
        },
        "s21_db_off_resonance": float(np.median(s21_db[:40])),
        "s21_db_min": float(np.min(s21_db)),
        "vswr_source_max_over_band": float(np.max(w_ro.vswr)),
        "sample_plane": ro_at_op,
        "p_source_dbm": p_ro,
        "isolator": {"forward_il_db": iso_fwd_db, "reverse_isolation_db": -iso_rev_db},
        "stage_table_at_f_op": rows_ro,
        "figure": str(fig_s21),
    }

    # ------------------------------------------------------------------ #
    # XY 驱动链：三种失配 → VSWR / |S11| / 逐平面功率
    # ------------------------------------------------------------------ #
    vswr_curves, s11_curves, tables = {}, {}, {}
    labels = list(cases)
    xy_summary = {"p_source_dbm": 0.0, "f_op_hz": f_op, "cases": {}}
    idx_op = int(np.argmin(np.abs(freq.f - f_op)))
    for label, ov in cases.items():
        c = apply_overrides(cfg, ov)
        ch = build_xy_chain(freq, c)
        w = ch.waves(p_source_dbm=0.0)
        vswr_curves[label] = w.vswr
        s11_curves[label] = s_db(w.s11)
        tab = ch.stage_table(w, f_op)
        tables[label] = tab
        sp = ch.sample_plane()
        xy_summary["cases"][label] = {
            "vswr_at_f_op": float(w.vswr[idx_op]),
            "vswr_max_over_band": float(np.max(w.vswr)),
            "s11_db_at_f_op": float(s_db(w.s11)[idx_op]),
            "p_fwd_qubit_plane_dbm": float(w.p_fwd_dbm(sp)[idx_op]),
            "p_back_at_source_dbm": float(w.p_back_dbm(0)[idx_op]),
            "p_back_at_qubit_plane_dbm": float(w.p_back_dbm(sp)[idx_op]),
            "path_loss_source_to_qubit_db": float(-s_db(w.s21)[idx_op]),
        }

    fig_vswr = plot_vswr(freq.f, vswr_curves, fig_dir / "vswr_mismatch.png",
                         limit=float(cfg["limits"]["vswr_source_max"]))
    fig_s11 = plot_lines(f_ghz, s11_curves, fig_dir / "s11_xy.png", "frequency (GHz)", "|S11| (dB)",
                         "XY drive line: input reflection at the source port")
    prof_subset = {k: tables[k] for k in labels[:_PROFILE_CASES]}
    fig_prof = plot_stage_profile(prof_subset, fig_dir / "stage_power_profile.png",
                                  title="XY drive line: power per plane @ 7 GHz, P_source = 0 dBm")

    _write_csv(
        data_dir / "link_xy_vswr.csv",
        ["freq_hz"] + [f"vswr::{l}" for l in labels] + [f"s11_db::{l}" for l in labels],
        [[f"{f:.1f}"] + [f"{vswr_curves[l][i]:.5f}" for l in labels] + [f"{s11_curves[l][i]:.4f}" for l in labels]
         for i, f in enumerate(freq.f)],
    )
    prof_rows = []
    for i in range(len(tables[labels[0]])):
        row = [i, tables[labels[0]][i]["stage"], tables[labels[0]][i]["after"]]
        for l in labels:
            row += [f"{tables[l][i]['p_fwd_dbm']:.3f}", f"{tables[l][i]['p_back_dbm']:.3f}"]
        prof_rows.append(row)
    _write_csv(data_dir / "link_xy_stage_profile.csv",
               ["plane", "stage", "after"] + [f"{kind}::{l}" for l in labels for kind in ("p_fwd_dbm", "p_back_dbm")],
               prof_rows)

    summary = {
        "readout": ro_summary,
        "xy": xy_summary,
        "figures": {"s21": str(fig_s21), "vswr": str(fig_vswr), "s11_xy": str(fig_s11), "stage_profile": str(fig_prof)},
        "limits": cfg["limits"],
    }
    (data_dir / "link_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
