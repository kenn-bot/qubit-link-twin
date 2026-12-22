"""单比特仿真与拟合的单元测试（QuTiP 主算 + Qiskit 电路对照 + 色散读出）。"""
from __future__ import annotations

import copy

import numpy as np
import pytest

from qltwin.config import load_config
from qltwin.fitting import eval_decay, eval_damped_cosine, fit_rabi, fit_ramsey, fit_t1
from qltwin.qubit_sim import (
    dispersive_shift_ghz, pointer_states, rabi_chevron, rabi_sim, ramsey_qiskit, ramsey_sim,
    readout_sim, t1_sim,
)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def test_disperive_shift_formula():
    # f_q=4.8, f_r=7.0, alpha=-0.3, g=0.1 GHz → Δ=-2.2, Δ+α=-2.5 → χ=-0.003/5.5 GHz = -0.54545 MHz
    chi = dispersive_shift_ghz(4.8, 7.0, -0.3, 0.1)
    assert chi == pytest.approx(-0.003 / 5.5, rel=1e-12)
    assert chi * 1e3 == pytest.approx(-0.5454545, rel=1e-5)


def test_rabi_simulation_and_fit(cfg):
    q = cfg["qubit"]
    sim = rabi_sim(cfg)
    t, pe = sim["t_ns"], sim["pe"]
    assert len(t) == q["rabi"]["points"] and pe[0] == pytest.approx(0.0, abs=1e-9)
    assert np.max(pe) > 0.9
    # 4 能级下强驱动会有 |2⟩ 泄漏，但非谐性抑制使泄漏很小
    assert 0.0 <= np.max(sim["leakage"]) < 0.05
    fit = fit_rabi(t, pe)
    assert fit.freq_mhz == pytest.approx(q["rabi"]["drive_mhz"], rel=0.01)
    assert fit.r2 > 0.999
    t_pi = 1e3 / (2.0 * fit.freq_mhz)
    assert t_pi == pytest.approx(1e3 / (2.0 * q["rabi"]["drive_mhz"]), rel=0.01)
    assert np.allclose(eval_damped_cosine(t, fit), pe, atol=0.03)


def test_rabi_chevron(cfg):
    det = np.array([-12.0, 0.0, 12.0])
    chev = rabi_chevron(cfg, detunings_mhz=det)
    pe = chev["pe"]
    assert pe.shape == (3, int(cfg["qubit"]["rabi"]["points"]))
    assert np.all((pe >= -1e-12) & (pe <= 1 + 1e-12))
    # 共振行与 4 能级 sesolve 的 |1⟩ 布居一致（rabi_sim 给的是 ⟨n⟩ = P1 + 2P2 + …，含少量 |2⟩ 泄漏）
    import qutip as qt
    from qltwin.qubit_sim import TWO_PI, duffing_operators
    q = cfg["qubit"]
    a, n, ann = duffing_operators(int(q["nlevel"]))
    H = (0.5 * TWO_PI * q["rabi"]["drive_mhz"] * 1e-3 * (a + a.dag())
         + TWO_PI * q["alpha_ghz"] * ann)
    sim = rabi_sim(cfg)
    t = np.linspace(0.0, q["rabi"]["t_max_ns"], int(q["rabi"]["points"]))
    res = qt.sesolve(H, qt.basis(int(q["nlevel"]), 0), t, e_ops=[qt.basis(int(q["nlevel"]), 1).proj()])
    assert np.max(np.abs(pe[1] - np.asarray(res.expect[0]))) < 1e-6
    assert np.max(np.abs(pe[1] - sim["pe"])) < 0.01         # 与 ⟨n⟩ 只差 |2⟩ 泄漏
    # 失谐行的广义拉比频率 Ω_eff = √(Ω² + δ²) 更高、振幅更小：√(16²+12²) = 20 MHz
    f0 = fit_rabi(chev["t_ns"], pe[1])
    fd = fit_rabi(chev["t_ns"], pe[2])
    assert f0.freq_mhz == pytest.approx(16.0, rel=0.05)
    assert fd.freq_mhz == pytest.approx(20.0, rel=0.1)
    assert fd.amplitude < f0.amplitude


def test_ramsey_simulation_and_fit(cfg):
    q = cfg["qubit"]
    sim = ramsey_sim(cfg)
    tau, pe = sim["tau_ns"], sim["pe"]
    fit = fit_ramsey(tau, pe)
    assert fit.freq_mhz == pytest.approx(q["ramsey"]["detuning_mhz"], abs=0.05)
    assert fit.tau_ns / 1e3 == pytest.approx(q["t2star_us"], rel=0.08)
    assert fit.r2 > 0.99
    assert pe[0] == pytest.approx(1.0, abs=0.02)          # τ=0 时两个 π/2 合成 π 脉冲
    # 包络衰减：后半段包络幅度 < 前半段
    mid = len(pe) // 2
    assert np.ptp(pe[mid:]) < np.ptp(pe[:mid])


def test_t1_simulation_and_fit(cfg):
    q = cfg["qubit"]
    sim = t1_sim(cfg)
    t_us, pe = sim["t_us"], sim["pe"]
    fit = fit_t1(t_us, pe)
    assert fit.t1_us == pytest.approx(q["t1_us"], rel=0.01)
    assert fit.r2 > 0.999
    assert pe[0] == pytest.approx(1.0, abs=1e-3)
    assert eval_decay(t_us, fit)[-1] == pytest.approx(pe[-1], abs=0.01)


def test_qiskit_ramsey_with_shot_noise(cfg):
    c = copy.deepcopy(cfg)
    c["qubit"]["qiskit_ramsey"].update({"points": 25, "shots": 2048})
    sim = ramsey_qiskit(c)
    tau, pe = sim["tau_ns"], sim["pe"]
    assert len(tau) == 25 and sim["shots"] == 2048
    assert np.all((pe >= 0) & (pe <= 1)) and np.any(np.abs(pe * 2048 - np.round(pe * 2048)) < 1e-9)
    fit = fit_ramsey(tau, pe)
    assert fit.freq_mhz == pytest.approx(3.0, abs=0.15)
    assert fit.r2 > 0.85


def test_pointer_states_and_readout(cfg):
    r = cfg["qubit"]["readout"]
    chi = dispersive_shift_ghz(cfg["qubit"]["f01_ghz"], cfg["sweep"]["start_hz"] * 0 + 7.0,
                               cfg["qubit"]["alpha_ghz"], r["g_mhz"] * 1e-3) * 1e3
    assert chi == pytest.approx(-0.54545, abs=1e-3)
    ag, ae = pointer_states(chi, r["kappa_mhz"], 8.0)
    sep = abs(ag - ae)
    # 解析分离度 |Δα| = 2·√n̄·χ / √((κ/2)² + χ²)
    analytic = 2 * np.sqrt(8.0) * abs(chi) / np.sqrt((r["kappa_mhz"] / 2) ** 2 + chi ** 2)
    assert sep == pytest.approx(analytic, rel=0.03)
    # 截断不够会低估 ⟨a⟩：n̄=8 时用小截断必然偏小
    ag_small, _ = pointer_states(chi, r["kappa_mhz"], 8.0, nlevel=8)
    assert abs(ag_small) < 0.8 * np.sqrt(8.0)

    res, smp_g, smp_e = readout_sim(chi, r["kappa_mhz"], 8.0, n_samples=4000, seed=1)
    assert res.separation == pytest.approx(sep, rel=1e-12)
    assert smp_g.shape == (4000,) and smp_e.shape == (4000,)
    assert res.fidelity_mc > 0.9
    # 光子数越低，分离度越小、保真度越低
    low, _, _ = readout_sim(chi, r["kappa_mhz"], 0.5, n_samples=4000, seed=1)
    assert low.separation < res.separation
    assert low.fidelity_mc < res.fidelity_mc
