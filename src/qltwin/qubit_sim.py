"""单比特表征仿真：Rabi / Ramsey / T1 / 色散读出（QuTiP 主算，Qiskit 做电路级对照）。

单位约定：频率 GHz、MHz；时间 ns（T1 用 µs）；哈密顿量用角频率 rad/ns。
Transmon 用 Duffing 振子（电荷色散可忽略的区域）::

    H = (ω01 − ωd)·n + (α/2)·n(n−1) + (Ω/2)(a + a†)

* ``n = a†a`` 是激发数；``α = ω12 − ω01 < 0`` 是负非谐性（典型 −0.25 ~ −0.35 GHz）
* Rabi 用 4 能级：可以看到强驱动下向 |2⟩ 的泄漏（真实 transmon 的非谐性效应）
* Ramsey / T1 用 2 能级 + Lindblad 耗散（T1 弛豫、Tφ 纯退相位）
* 色散读出：腔 + 比特的色散哈密顿量 ``H = ±χ·a†a + ε(a+a†)``，稳态指针态 → 蒙特卡洛判别

这些是**模型**，不是实验数据：噪声、脉冲失真、寄生模、电荷噪声、准粒子都没有。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import qutip as qt

TWO_PI = 2.0 * np.pi


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def duffing_operators(nlevel: int):
    """返回 (a, n, H_anharm)，H_anharm = (α/2)·n(n−1)，α 由调用方乘进去。"""
    a = qt.destroy(nlevel)
    n = a.dag() * a
    return a, n, (n * n - n) / 2.0


def dispersive_shift_ghz(f_q_ghz: float, f_r_ghz: float, alpha_ghz: float, g_ghz: float) -> float:
    """色散位移（二阶微扰，transmon）::

        χ/2π = g²·α / (Δ·(Δ+α)),   Δ = f_q − f_r

    χ 是"腔内每有一个光子，比特频率被推走多少"；读出信号就来自它。
    """
    delta = f_q_ghz - f_r_ghz
    return (g_ghz ** 2) * alpha_ghz / (delta * (delta + alpha_ghz))


# --------------------------------------------------------------------------- #
# Rabi
# --------------------------------------------------------------------------- #
def rabi_sim(cfg: dict) -> dict:
    """共振驱动下的 Rabi 振荡：固定驱动幅度 Ω，扫描脉冲长度 t，输出 ⟨n⟩(t)。

    旋转框架在驱动频率上（驱动共振：Δ=0）：H = (Ω/2)(a+a†) + (α/2)n(n−1)。
    """
    q = cfg["qubit"]
    nlevel = int(q.get("nlevel", 4))
    a, n, ann = duffing_operators(nlevel)
    alpha = TWO_PI * q["alpha_ghz"]
    omega = TWO_PI * q["rabi"]["drive_mhz"] * 1e-3          # MHz → GHz → rad/ns
    H = 0.5 * omega * (a + a.dag()) + alpha * ann
    t = np.linspace(0.0, q["rabi"]["t_max_ns"], int(q["rabi"]["points"]))
    e_ops = [n] + ([qt.basis(nlevel, 2).proj()] if nlevel > 2 else [])
    res = qt.sesolve(H, qt.basis(nlevel, 0), t, e_ops=e_ops)
    pe = np.asarray(res.expect[0], dtype=float)
    leakage = np.asarray(res.expect[1], dtype=float) if nlevel > 2 else np.zeros_like(t)
    return {"t_ns": t, "pe": pe, "leakage": leakage, "drive_mhz": q["rabi"]["drive_mhz"],
            "alpha_ghz": q["alpha_ghz"], "nlevel": nlevel}


def rabi_chevron(cfg: dict, detunings_mhz: np.ndarray | None = None) -> dict:
    """Rabi 雪佛龙（chevron）：驱动失谐 × 脉冲长度 的二维 ⟨n⟩ 图。

    用 4×4 矩阵的本征分解算 P_e(t)：|⟨1|e^{−iHt}|0⟩|²，比逐点 sesolve 快得多。
    """
    q = cfg["qubit"]
    nlevel = int(q.get("nlevel", 4))
    a, n, ann = duffing_operators(nlevel)
    alpha = TWO_PI * q["alpha_ghz"]
    omega = TWO_PI * q["rabi"]["drive_mhz"] * 1e-3
    t = np.linspace(0.0, q["rabi"]["t_max_ns"], int(q["rabi"]["points"]))
    if detunings_mhz is None:
        detunings_mhz = np.linspace(-50.0, 50.0, 51)
    psi0 = np.zeros(nlevel, dtype=complex)
    psi0[0] = 1.0
    pe = np.zeros((len(detunings_mhz), len(t)))
    for i, df in enumerate(detunings_mhz):
        H = TWO_PI * df * 1e-3 * n + 0.5 * omega * (a + a.dag()) + alpha * ann
        evals, evecs = np.linalg.eigh(H.full())
        c0 = evecs.conj().T @ psi0                       # 初态在各本征态上的分量
        psi_t = evecs @ (np.exp(-1j * np.outer(evals, t)) * c0[:, None])
        pe[i] = np.abs(psi_t[1, :]) ** 2
    return {"t_ns": t, "detunings_mhz": detunings_mhz, "pe": pe}


# --------------------------------------------------------------------------- #
# Ramsey / T1
# --------------------------------------------------------------------------- #
def _two_level_dephasing(t1_us: float, t2star_us: float):
    """(T1, T2*) → 纯退相位时间 Tφ：1/T2* = 1/(2T1) + 1/Tφ。"""
    g_phi = 1.0 / t2star_us - 1.0 / (2.0 * t1_us)
    return max(g_phi, 0.0)


def ramsey_sim(cfg: dict) -> dict:
    """Ramsey 干涉：π/2 − 自由演化 τ（失谐 δ + 退相位）− π/2 → P_e(τ)。

    旋转框架在驱动频率：H_free = (δ/2)σz，H_x = (Ω/2)σx（π/2 脉冲 = Ω 持续 t_π/2）。
    """
    q = cfg["qubit"]
    rc = q["ramsey"]
    t1_ns = q["t1_us"] * 1e3
    # 注意单位：_two_level_dephasing 返回的是 1/µs 的纯退相位速率，换算成 ns 时间是 1e3/rate
    g_phi_per_us = _two_level_dephasing(q["t1_us"], q["t2star_us"])
    tphi_ns = 1e3 / g_phi_per_us if g_phi_per_us > 0 else np.inf

    sm = qt.sigmam()
    sx = qt.sigmax()
    sz = qt.sigmaz()
    g = qt.basis(2, 0).proj()
    e = qt.basis(2, 1).proj()
    delta = TWO_PI * rc["detuning_mhz"] * 1e-3
    omega = np.pi / (2.0 * rc["t_pi2_ns"])            # t_π/2 = π/(2Ω) → Ω = π/(2·t_π/2)
    H_x = 0.5 * omega * sx
    H_free = 0.5 * delta * sz
    c_ops = [np.sqrt(1.0 / t1_ns) * sm]
    if np.isfinite(tphi_ns):
        c_ops.append(np.sqrt(1.0 / (2.0 * tphi_ns)) * sz)

    taus = np.linspace(0.0, rc["t_max_ns"], int(rc["points"]))
    rho0 = g
    pe = np.zeros_like(taus)
    for i, tau in enumerate(taus):
        rho1 = qt.mesolve(H_x, rho0, [0.0, rc["t_pi2_ns"]]).states[-1]
        rho2 = qt.mesolve(H_free, rho1, [0.0, tau], c_ops=c_ops).states[-1] if tau > 0 else rho1
        rho3 = qt.mesolve(H_x, rho2, [0.0, rc["t_pi2_ns"]]).states[-1]
        pe[i] = float(np.real(qt.expect(e, rho3)))
    return {"tau_ns": taus, "pe": pe, "detuning_mhz": rc["detuning_mhz"],
            "t2star_input_us": q["t2star_us"], "t1_input_us": q["t1_us"]}


def t1_sim(cfg: dict) -> dict:
    """能量弛豫 T1：制备 |1⟩，自由演化，P_e(t) = e^{−t/T1}（3 能级 Lindblad）。"""
    q = cfg["qubit"]
    nlevel = max(int(q.get("nlevel", 4)), 3)
    a, n, ann = duffing_operators(nlevel)
    t1_ns = q["t1_us"] * 1e3
    H = TWO_PI * q["alpha_ghz"] * ann                  # 旋转框架：只看非谐性
    rho0 = qt.basis(nlevel, 1).proj()
    t = np.linspace(0.0, q["t1"]["t_max_us"] * 1e3, int(q["t1"]["points"]))
    res = qt.mesolve(H, rho0, t, c_ops=[np.sqrt(1.0 / t1_ns) * a], e_ops=[n])
    return {"t_us": t / 1e3, "pe": np.asarray(res.expect[0], dtype=float), "t1_input_us": q["t1_us"]}


# --------------------------------------------------------------------------- #
# 色散读出
# --------------------------------------------------------------------------- #
@dataclass
class ReadoutResult:
    chi_mhz: float
    kappa_mhz: float
    nbar: float
    alpha_g: complex
    alpha_e: complex
    separation: float          # |α_g − α_e|
    fidelity_mc: float         # 蒙特卡洛（外差噪声 σ²=1/2 每象限）最近质心判别
    n_samples: int


def pointer_states(chi_mhz: float, kappa_mhz: float, nbar: float, nlevel: int | None = None):
    """解两个"经典比特态"扇区的稳态主方程，取腔场幅值 ⟨a⟩ 作为 IQ 指针态。

    H_s = s·χ·n + ε(a + a†)，s = ±1；耗散 √κ·a。取 ε 使两个扇区平均光子数都 = nbar。
    返回 (alpha_minus, alpha_plus)（分别对应比特 |g⟩、|e⟩，靠符号约定区分，不影响 |Δα|）。

    光子数截断：相干态 |α⟩（|α|² = n̄）要求截断 ≥ ~4n̄+12，否则 ⟨a⟩ 会被截断压低
    （本仓库用 n̄=8 的算例验证过：截断 10 时分离度只有正确值的 59%）。
    """
    if nlevel is None:
        nlevel = max(12, int(4.0 * nbar) + 12)
    a = qt.destroy(nlevel)
    n = a.dag() * a
    chi = TWO_PI * chi_mhz * 1e-3
    kappa = TWO_PI * kappa_mhz * 1e-3
    eps = np.sqrt(max(nbar, 1e-9)) * np.sqrt((kappa / 2.0) ** 2 + chi ** 2)
    out = []
    for s in (-1.0, +1.0):
        H = s * chi * n + eps * (a + a.dag())
        rho = qt.steadystate(H, [np.sqrt(kappa) * a])
        out.append(complex(qt.expect(a, rho)))
    return out[0], out[1]


def readout_sim(chi_mhz: float, kappa_mhz: float, nbar: float, n_samples: int = 20000,
                seed: int = 20261220) -> tuple[ReadoutResult, np.ndarray, np.ndarray]:
    """色散读出指针态 + 单次判别保真度估计。

    噪声模型：外差探测的散粒噪声，每象限方差 σ² = 1/2（真空噪声单位）。
    样本 = α_s + (n1 + i·n2)/√2，n ~ N(0,1)；最近质心判别，返回经验保真度与两组样本。
    """
    alpha_g, alpha_e = pointer_states(chi_mhz, kappa_mhz, nbar)
    sep = abs(alpha_g - alpha_e)
    rng = np.random.default_rng(seed)
    noise = (rng.standard_normal((n_samples, 2)) @ np.array([1.0, 1j])) / np.sqrt(2.0)   # 形状 (n_samples,)
    smp_g = alpha_g + noise
    smp_e = alpha_e + noise
    # 最近质心（两点连线的垂直平分线）
    mid = 0.5 * (alpha_g + alpha_e)
    d = (alpha_e - alpha_g) / max(sep, 1e-12)
    proj_g = np.real((smp_g - mid) * np.conj(d))
    proj_e = np.real((smp_e - mid) * np.conj(d))
    fid = float(0.5 * (np.mean(proj_g < 0) + np.mean(proj_e > 0)))   # 两个态各判一次，再平均
    return ReadoutResult(float(chi_mhz), float(kappa_mhz), float(nbar), alpha_g, alpha_e, float(sep), fid, n_samples), smp_g, smp_e


def readout_curve(chi_mhz: float, kappa_mhz: float, nbars, n_samples: int = 20000,
                  seed: int = 20261220) -> list[ReadoutResult]:
    """扫描读出光子数 n̄ → 保真度曲线（每个点用不同种子，但完全可复现）。"""
    res = []
    for i, nb in enumerate(nbars):
        r, _, _ = readout_sim(chi_mhz, kappa_mhz, float(nb), n_samples=n_samples, seed=seed + i)
        res.append(r)
    return res


# --------------------------------------------------------------------------- #
# Qiskit：电路级 Ramsey（含散粒噪声）
# --------------------------------------------------------------------------- #
def ramsey_qiskit(cfg: dict) -> dict:
    """Qiskit 电路版 Ramsey：H − Rz(2πδτ) − H − 测量，Aer 有限次采样。

    电路里相位累积 δτ 用 Rz 门表示；每次测量只得到一个比特（0/1），
    所以 P_e(τ) 带散粒噪声 —— 和 QuTiP 的"无噪声期望值"形成对照。
    """
    from qiskit import QuantumCircuit, transpile
    from qiskit_aer import AerSimulator

    qc_cfg = cfg["qubit"]["qiskit_ramsey"]
    delta_mhz = qc_cfg["detuning_mhz"]
    taus = np.linspace(0.0, qc_cfg["t_max_ns"], int(qc_cfg["points"]))
    shots = int(qc_cfg["shots"])
    sim = AerSimulator(seed_simulator=int(cfg["meta"].get("seed", 0)) + 7)
    pe = np.zeros_like(taus)
    for i, tau in enumerate(taus):
        qc = QuantumCircuit(1, 1)
        qc.h(0)
        qc.rz(TWO_PI * delta_mhz * 1e-3 * tau, 0)   # 失谐累积的相位（弧度）
        qc.h(0)
        qc.measure(0, 0)
        counts = sim.run(transpile(qc, sim), shots=shots).result().get_counts()
        pe[i] = counts.get("1", 0) / shots
    return {"tau_ns": taus, "pe": pe, "detuning_mhz": delta_mhz, "shots": shots}
