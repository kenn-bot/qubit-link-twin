"""定频读出：线性稳态解析模型（统一 MHz 单位，纯解析，无 QuTiP 依赖）。

模型与口径（与 ``qltwin.qubit_sim.pointer_states`` 保持一致）：

* 所有频率与速率均为 **MHz**（不是 Hz / GHz），``kappa_mhz`` 是腔的**全线宽**
  （能量衰减率），因此场振幅衰减率为 ``kappa_mhz / 2``；角频率的 2π 在稳态式
  的分子分母中同时出现并抵消，与 ``pointer_states`` 的换算完全一致。
* 失谐符号：``Δ0 = f_cavity − f_probe``（腔频减探测频率）；两态失谐为
  ``Δ_g = Δ0 − χ``、``Δ_e = Δ0 + χ``，对应 ``pointer_states`` 中
  ``H_s = s·χ·n + ε(a+a†)`` 的 ``s = −1 (|g⟩)`` 与 ``s = +1 (|e⟩)``。
* 驱动归一化：以**共振参考光子数** ``nbar`` 一次性定下驱动幅度
  ``ε = √nbar · hypot(κ/2, χ)``，使 ``f_probe = f_cavity``（Δ0 = 0）时两态
  腔内光子数 ``|α_g|² = |α_e|² = nbar``；``ε`` 只依赖 ``(nbar, κ, χ)``，
  与探测/腔频无关。**全扫频固定这一幅度，禁止在每个失谐点重新归一**。
* 线性稳态解（驱动频率旋转框架）：``α_s = −i·ε / (κ/2 + i·Δ_s)``。
* 返回的两态距离 ``separation = |α_g − α_e|`` 单位是 √光子数，**不是实测保真度**：
  它不含外差/放大链噪声、判决规则、测量反作用、比特弛豫与读出脉冲包络，
  不能直接标成实验读出保真度（保真度需另配噪声模型与判别，见 ``readout_sim``）。
  本模块是解析模型，不是硬件验证。

最小用例::

    from qltwin.fixed_readout import fixed_readout_states
    r = fixed_readout_states(7000.0, 7000.0, -0.5454545, 2.94, 8.0)
    r.alpha_g, r.alpha_e, r.separation   # separation ≈ 1.968，非保真度
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class FixedReadoutResult:
    """定频读出两态稳态结果；所有频率/速率单位 MHz，振幅单位 √光子数。"""

    probe_mhz: float
    cavity_mhz: float
    chi_mhz: float
    kappa_mhz: float
    nbar: float
    drive_mhz: float          # 固定驱动幅度 ε
    detuning_mhz: float       # Δ0 = f_cavity − f_probe
    detuning_g_mhz: float     # Δ_g = Δ0 − χ
    detuning_e_mhz: float     # Δ_e = Δ0 + χ
    alpha_g: complex          # |g⟩ 扇区稳态腔场 ⟨a⟩
    alpha_e: complex          # |e⟩ 扇区稳态腔场 ⟨a⟩
    separation: float         # |α_g − α_e|，非保真度


def _finite(name: str, value: float) -> float:
    """把入参转成有限实数，否则报明确原因。"""
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是有限实数，收到 {value!r}") from exc
    if not math.isfinite(v):
        raise ValueError(f"{name} 必须是有限实数，收到 {value!r}")
    return v


def _validate_kappa(kappa_mhz: float) -> float:
    kappa = _finite("kappa_mhz", kappa_mhz)
    if kappa <= 0.0:
        raise ValueError(f"kappa_mhz 必须为正的全线宽（> 0），收到 {kappa!r}")
    return kappa


def _validate_nbar(nbar: float) -> float:
    nb = _finite("nbar", nbar)
    if nb < 0.0:
        raise ValueError(f"nbar（共振参考光子数）不能为负，收到 {nb!r}")
    return nb


def drive_amplitude_mhz(chi_mhz: float, kappa_mhz: float, nbar: float) -> float:
    """由共振参考光子数一次性确定固定驱动幅度 ε（MHz），与探测/腔频无关。

    ``ε = √nbar · hypot(κ/2, χ)``；``nbar = 0`` 时 ``ε = 0``。
    """
    chi = _finite("chi_mhz", chi_mhz)
    kappa = _validate_kappa(kappa_mhz)
    nb = _validate_nbar(nbar)
    eps = math.sqrt(nb) * math.hypot(kappa / 2.0, chi)
    if not math.isfinite(eps):
        raise ValueError("驱动幅度溢出，请检查 chi_mhz / kappa_mhz / nbar 的量级")
    return eps


def fixed_readout_states(
    probe_mhz: float,
    cavity_mhz: float,
    chi_mhz: float,
    kappa_mhz: float,
    nbar: float,
) -> FixedReadoutResult:
    """定频探测下两态腔场复振幅与距离（线性稳态解析解）。

    参数
    ----
    probe_mhz : float
        固定探测频率（MHz）。
    cavity_mhz : float
        腔共振频率（MHz）；与 ``probe_mhz`` 之差决定 ``Δ0 = cavity − probe``。
    chi_mhz : float
        色散位移 χ（MHz，可正可负）；两态失谐 ``Δ0 ∓ χ``。
    kappa_mhz : float
        腔全线宽（MHz，必须 > 0；场衰减率为 κ/2）。
    nbar : float
        共振参考光子数（≥ 0，可为 0）；仅用于固定驱动幅度 ε，不随失谐重算。

    返回
    ----
    FixedReadoutResult
        含 ``alpha_g``、``alpha_e``、``separation = |alpha_g − alpha_e|``
        及失谐/驱动中间量。``separation`` 是态间距，不是实测读出保真度。
    """
    probe = _finite("probe_mhz", probe_mhz)
    cavity = _finite("cavity_mhz", cavity_mhz)
    chi = _finite("chi_mhz", chi_mhz)
    kappa = _validate_kappa(kappa_mhz)
    nb = _validate_nbar(nbar)

    eps = drive_amplitude_mhz(chi, kappa, nb)
    d0 = cavity - probe
    dg = d0 - chi       # |g⟩：s = −1
    de = d0 + chi       # |e⟩：s = +1
    half_k = kappa / 2.0

    alpha_g = -1j * eps / (half_k + 1j * dg)
    alpha_e = -1j * eps / (half_k + 1j * de)
    separation = abs(alpha_g - alpha_e)
    if not math.isfinite(separation):
        raise ValueError("两态距离非有限，请检查输入量级")

    return FixedReadoutResult(
        probe_mhz=probe,
        cavity_mhz=cavity,
        chi_mhz=chi,
        kappa_mhz=kappa,
        nbar=nb,
        drive_mhz=eps,
        detuning_mhz=d0,
        detuning_g_mhz=dg,
        detuning_e_mhz=de,
        alpha_g=alpha_g,
        alpha_e=alpha_e,
        separation=separation,
    )
