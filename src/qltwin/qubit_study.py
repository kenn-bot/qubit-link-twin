"""纯仿真研究 2：单比特 Rabi / Ramsey / T1 / 色散读出 + 自动拟合。

产出（``outputs/figures/``）
--------------------------
* ``rabi_fit.png`` / ``rabi_chevron.png``
* ``ramsey_fit.png`` / ``t1_decay.png`` / ``qiskit_ramsey_fit.png``
* ``readout_iq.png`` / ``readout_fidelity.png``
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from .fitting import eval_damped_cosine, eval_decay, fit_rabi, fit_ramsey, fit_t1
from .plotting import (
    plot_chevron, plot_rabi, plot_ramsey, plot_readout_fidelity, plot_readout_iq, plot_t1,
)
from .qubit_sim import (
    dispersive_shift_ghz, rabi_chevron, rabi_sim, ramsey_qiskit, ramsey_sim, readout_curve,
    readout_sim, t1_sim,
)


def _write_csv(path: Path, header: list[str], rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def run_qubit_study(cfg: dict, out_dir: str | Path) -> dict:
    out = Path(out_dir)
    fig_dir, data_dir = out / "figures", out / "data"
    fig_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    q = cfg["qubit"]
    summary: dict = {"inputs": {
        "f01_ghz": q["f01_ghz"], "alpha_ghz": q["alpha_ghz"], "nlevel": q["nlevel"],
        "t1_us": q["t1_us"], "t2star_us": q["t2star_us"], "rabi_drive_mhz": q["rabi"]["drive_mhz"],
        "ramsey_detuning_mhz": q["ramsey"]["detuning_mhz"],
    }, "figures": {}}

    # ---------------- Rabi ----------------
    rabi = rabi_sim(cfg)
    fr = fit_rabi(rabi["t_ns"], rabi["pe"])
    t_pi = 1e3 / (2.0 * fr.freq_mhz) if fr.freq_mhz > 0 else float("nan")
    t_dense = np.linspace(rabi["t_ns"][0], rabi["t_ns"][-1], 600)
    annot = (f"f_R = {fr.freq_mhz:.3f} MHz (drive {rabi['drive_mhz']} MHz)\n"
             f"t_pi = {t_pi:.2f} ns\nR^2 = {fr.r2:.6f}")
    summary["figures"]["rabi"] = str(plot_rabi(rabi["t_ns"], rabi["pe"], t_dense, eval_damped_cosine(t_dense, fr),
                                               annot, fig_dir / "rabi_fit.png"))
    rabi_truth = float(rabi["drive_mhz"])
    summary["rabi"] = {
        "fit": fr.to_dict(), "t_pi_ns": t_pi, "truth_mhz": rabi_truth,
        "freq_error_khz": (fr.freq_mhz - rabi_truth) * 1e3,
        "max_leakage_to_level2": float(np.max(rabi["leakage"])),
    }
    _write_csv(data_dir / "rabi.csv", ["t_ns", "pe", "leakage_level2"],
               [[f"{t:.2f}", f"{p:.6f}", f"{lk:.3e}"] for t, p, lk in zip(rabi["t_ns"], rabi["pe"], rabi["leakage"])])

    # ---------------- Rabi chevron ----------------
    chev = rabi_chevron(cfg)
    summary["figures"]["rabi_chevron"] = str(plot_chevron(chev["t_ns"], chev["detunings_mhz"], chev["pe"],
                                                          fig_dir / "rabi_chevron.png"))
    summary["rabi_chevron"] = {"detuning_range_mhz": [float(chev["detunings_mhz"][0]), float(chev["detunings_mhz"][-1])],
                               "shape": list(chev["pe"].shape)}

    # ---------------- Ramsey（QuTiP，含 T1/T2* 耗散） ----------------
    ram = ramsey_sim(cfg)
    fr_r = fit_ramsey(ram["tau_ns"], ram["pe"])
    t_dense = np.linspace(ram["tau_ns"][0], ram["tau_ns"][-1], 800)
    annot = (f"detuning = {fr_r.freq_mhz:.4f} MHz (input {ram['detuning_mhz']} MHz)\n"
             f"T2* = {fr_r.tau_ns/1e3:.4f} µs (input {ram['t2star_input_us']} µs)\nR^2 = {fr_r.r2:.5f}")
    summary["figures"]["ramsey"] = str(plot_ramsey(ram["tau_ns"], ram["pe"], t_dense, eval_damped_cosine(t_dense, fr_r),
                                                   annot, fig_dir / "ramsey_fit.png",
                                                   title="Ramsey fringes (QuTiP, T1 + pure dephasing)"))
    summary["ramsey"] = {
        "fit": fr_r.to_dict(), "truth_detuning_mhz": float(ram["detuning_mhz"]),
        "detuning_error_khz": (fr_r.freq_mhz - ram["detuning_mhz"]) * 1e3,
        "t2star_fit_us": fr_r.tau_ns / 1e3, "t2star_input_us": float(ram["t2star_input_us"]),
    }
    _write_csv(data_dir / "ramsey.csv", ["tau_ns", "pe"],
               [[f"{t:.2f}", f"{p:.6f}"] for t, p in zip(ram["tau_ns"], ram["pe"])])

    # ---------------- T1 ----------------
    t1 = t1_sim(cfg)
    ft1 = fit_t1(t1["t_us"], t1["pe"])
    t_dense = np.linspace(t1["t_us"][0], t1["t_us"][-1], 400)
    annot = f"T1 = {ft1.t1_us:.3f} µs (input {t1['t1_input_us']} µs)\nR^2 = {ft1.r2:.6f}"
    summary["figures"]["t1"] = str(plot_t1(t1["t_us"], t1["pe"], t_dense, eval_decay(t_dense, ft1), annot,
                                           fig_dir / "t1_decay.png"))
    summary["t1"] = {"fit": ft1.to_dict(), "truth_us": float(t1["t1_input_us"]),
                     "t1_error_us": ft1.t1_us - float(t1["t1_input_us"])}
    _write_csv(data_dir / "t1.csv", ["t_us", "pe"], [[f"{t:.3f}", f"{p:.6f}"] for t, p in zip(t1["t_us"], t1["pe"])])

    # ---------------- Ramsey（Qiskit 电路 + 散粒噪声） ----------------
    qk = ramsey_qiskit(cfg)
    fq = fit_ramsey(qk["tau_ns"], qk["pe"])
    t_dense = np.linspace(qk["tau_ns"][0], qk["tau_ns"][-1], 500)
    annot = f"detuning = {fq.freq_mhz:.4f} MHz (input {qk['detuning_mhz']} MHz)\nshots = {qk['shots']}"
    summary["figures"]["qiskit_ramsey"] = str(plot_ramsey(qk["tau_ns"], qk["pe"], t_dense, eval_damped_cosine(t_dense, fq),
                                                          annot, fig_dir / "qiskit_ramsey_fit.png",
                                                          title="Ramsey (Qiskit circuit + Aer shot noise)"))
    summary["qiskit_ramsey"] = {"fit": fq.to_dict(), "truth_detuning_mhz": float(qk["detuning_mhz"]),
                                "detuning_error_khz": (fq.freq_mhz - qk["detuning_mhz"]) * 1e3, "shots": int(qk["shots"])}
    _write_csv(data_dir / "qiskit_ramsey.csv", ["tau_ns", "pe"],
               [[f"{t:.2f}", f"{p:.6f}"] for t, p in zip(qk["tau_ns"], qk["pe"])])

    # ---------------- 色散读出 ----------------
    ro_cfg = q["readout"]
    chi_ghz = dispersive_shift_ghz(q["f01_ghz"], float(cfg["resonator"]["fr_hz"]) / 1e9, q["alpha_ghz"], ro_cfg["g_mhz"] * 1e-3)
    chi_mhz = chi_ghz * 1e3
    kappa_mhz = float(ro_cfg["kappa_mhz"])
    seed = int(cfg["meta"].get("seed", 0))
    res, smp_g, smp_e = readout_sim(chi_mhz, kappa_mhz, float(ro_cfg["nbar_demo"]), n_samples=int(ro_cfg["mc_samples"]), seed=seed)
    annot = (f"χ/2π = {chi_mhz:.3f} MHz, κ/2π = {kappa_mhz:.2f} MHz\n"
             f"|Δα| = {res.separation:.3f},  n̄ = {res.nbar:g}\nF = {res.fidelity_mc:.4f} (MC {res.n_samples})")
    summary["figures"]["readout_iq"] = str(plot_readout_iq(smp_g.ravel(), smp_e.ravel(), res.alpha_g, res.alpha_e, annot,
                                                           fig_dir / "readout_iq.png"))
    curve = readout_curve(chi_mhz, kappa_mhz, ro_cfg["nbar_list"], n_samples=int(ro_cfg["mc_samples"]), seed=seed)
    summary["figures"]["readout_fidelity"] = str(plot_readout_fidelity(
        [c.nbar for c in curve], [c.fidelity_mc for c in curve], fig_dir / "readout_fidelity.png"))
    summary["readout"] = {
        "chi_mhz": chi_mhz, "kappa_mhz": kappa_mhz, "chi_over_kappa": chi_mhz / kappa_mhz,
        "nbar_demo": res.nbar, "separation": res.separation, "fidelity_demo": res.fidelity_mc,
        "alpha_g": [res.alpha_g.real, res.alpha_g.imag], "alpha_e": [res.alpha_e.real, res.alpha_e.imag],
        "curve": [{"nbar": c.nbar, "separation": c.separation, "fidelity": c.fidelity_mc} for c in curve],
    }
    _write_csv(data_dir / "readout_fidelity.csv", ["nbar", "separation", "fidelity_mc"],
               [[f"{c.nbar:g}", f"{c.separation:.5f}", f"{c.fidelity_mc:.6f}"] for c in curve])

    (data_dir / "qubit_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
