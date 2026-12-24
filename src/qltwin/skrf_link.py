"""超导量子测控链路的微波网络模型（基于 scikit-rf）。

链路 = 一串两端口的级联：同轴线 + 衰减器 + 连接器 + 谐振腔 / 隔离器 / 放大器。
每个元件都返回一个 ``skrf.Network``，级联用 ``skrf.network.connect``；
每个平面上的 前向/反向 功率用标准功率波递推算（见 :meth:`Chain.waves`）。

约定
----
* 频率单位 Hz，功率 dBm，反射系数为复数 Γ，S 参数复数。
* "样品面"指低温恒温器最低温盘（10 mK）之后、器件所在的那一级参考面。
* 所有 S 参数都是无源的（除非显式放大），可在 tests/test_skrf_link.py 里校验。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np
import skrf as rf
from skrf.network import connect

C0 = 299_792_458.0

__all__ = [
    "C0", "Component", "WaveResult", "Chain",
    "make_freq", "lossy_cable", "attenuator", "connector", "series_inductance",
    "shunt_capacitance", "circulator", "isolator", "amplifier", "amplifier_compression_db", "hanger_resonator",
    "thru", "open_load", "matched_load", "capacitive_load", "s_db", "vswr_from_gamma", "gamma_from_vswr",
]


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def s_db(x: np.ndarray | complex | float) -> np.ndarray:
    """线性幅度 → dB（0 以下给一个很低的数，避免 log(0) 报错）。"""
    a = np.abs(np.asarray(x, dtype=complex))
    return 20.0 * np.log10(np.maximum(a, 1e-15))


def vswr_from_gamma(g: np.ndarray | complex) -> np.ndarray | float:
    """VSWR = (1+|Γ|)/(1−|Γ|)。"""
    a = np.minimum(np.abs(np.asarray(g, dtype=complex)), 1.0 - 1e-12)
    return (1.0 + a) / (1.0 - a)


def gamma_from_vswr(vswr: float) -> float:
    """给定 VSWR 反推反射系数幅值 |Γ|。"""
    if vswr < 1.0:
        raise ValueError("VSWR 不能小于 1")
    return (vswr - 1.0) / (vswr + 1.0)


def make_freq(f_start: float, f_stop: float, n: int) -> rf.Frequency:
    """构造 scikit-rf 频率轴（Hz）。"""
    if n < 2:
        raise ValueError("至少需要 2 个频点")
    return rf.Frequency(f_start, f_stop, n, unit="Hz")


def _net(freq: rf.Frequency, s: np.ndarray, name: str, z0: float = 50.0) -> rf.Network:
    return rf.Network(frequency=freq, s=np.asarray(s, dtype=complex), z0=z0, name=name)


def _from_abcd(freq: rf.Frequency, a, b, c, d, name: str, z0: float = 50.0) -> rf.Network:
    """ABCD 矩阵 → S 矩阵（Z0 = z0，两侧相同）。a,b,c,d 可以是随频率变化的数组。"""
    n = len(freq.f)
    aa = np.broadcast_to(np.asarray(a, dtype=complex), (n,))
    bb = np.broadcast_to(np.asarray(b, dtype=complex), (n,))
    cc = np.broadcast_to(np.asarray(c, dtype=complex), (n,))
    dd = np.broadcast_to(np.asarray(d, dtype=complex), (n,))
    den = aa + bb / z0 + cc * z0 + dd
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 0, 0] = (aa + bb / z0 - cc * z0 - dd) / den
    s[:, 0, 1] = 2.0 * (aa * dd - bb * cc) / den
    s[:, 1, 0] = 2.0 / den
    s[:, 1, 1] = (-aa + bb / z0 - cc * z0 + dd) / den
    return _net(freq, s, name, z0)


# --------------------------------------------------------------------------- #
# 元件模型
# --------------------------------------------------------------------------- #
def lossy_cable(
    freq: rf.Frequency,
    name: str,
    length_m: float,
    loss_sqrt_db_per_m_per_sqrtghz: float = 0.25,
    loss_linear_db_per_m_per_ghz: float = 0.02,
    eps_eff: float = 2.05,
    z0: float = 50.0,
) -> rf.Network:
    """有耗同轴线（分布式模型）。

    衰减按 ``α_dB(f) = k1·√f_GHz + k2·f_GHz``（dB/m）：√f 项来自趋肤效应（导体损耗），
    f 项来自介质损耗。相速度 ``v = c/√ε_eff``（PTFE 填充约 0.70c，即 4.76 ns/m）。

    这是**一维传输线模型**：只看 TEM 模，不含高次模、连接器不连续、温度梯度。
    """
    f = freq.f
    f_ghz = f / 1e9
    alpha_db_per_m = loss_sqrt_db_per_m_per_sqrtghz * np.sqrt(f_ghz) + loss_linear_db_per_m_per_ghz * f_ghz
    alpha_np_per_m = alpha_db_per_m / 8.685889638
    beta = 2.0 * np.pi * f * np.sqrt(eps_eff) / C0
    gamma = alpha_np_per_m + 1j * beta
    s21 = np.exp(-gamma * length_m)
    s = np.zeros((len(f), 2, 2), dtype=complex)
    s[:, 0, 1] = s21
    s[:, 1, 0] = s21
    return _net(freq, s, name, z0)


def attenuator(
    freq: rf.Frequency,
    name: str,
    attenuation_db: float,
    vswr: float = 1.0,
    mismatch_phase: float = 0.0,
    z0: float = 50.0,
) -> rf.Network:
    """衰减器（两端对称）。

    * ``vswr=1.0`` 时是理想匹配衰减器：S11=S22=0，S21=S12=10^(−A/20)。
    * ``vswr>1`` 时模拟"衰减器本身不完美"：两端各有一个反射 Γ，幅值由 VSWR 定，
      相位 ``mismatch_phase``（弧度）。传输按无源约束取 ``t = 10^(−A/20)·√(1−|Γ|²)``，
      保证 |S11|²+|S21|² ≤ 1，不会凭空造功率。

    注意：真实衰减器是电阻网络，S11/S22 的相位与频率相关；这里用单频点常数近似，
    只用于演示"失配 → 反射上升"的趋势，不做精密匹配设计。
    """
    g = gamma_from_vswr(vswr)
    gamma = g * np.exp(1j * mismatch_phase)
    t = 10.0 ** (-attenuation_db / 20.0) * np.sqrt(max(1.0 - g * g, 0.0))
    n = len(freq.f)
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 0, 0] = gamma
    s[:, 1, 1] = gamma
    s[:, 0, 1] = t
    s[:, 1, 0] = t
    return _net(freq, s, name, z0)


def connector(
    freq: rf.Frequency,
    name: str,
    vswr: float = 1.0,
    mismatch_phase: float = 0.0,
    z0: float = 50.0,
) -> rf.Network:
    """连接器 = 0 dB 的失配元件（松动、压伤、混入不同阻抗的转接头）。"""
    return attenuator(freq, name, 0.0, vswr=vswr, mismatch_phase=mismatch_phase, z0=z0)


def series_inductance(freq: rf.Frequency, name: str, inductance_h: float, z0: float = 50.0) -> rf.Network:
    """串联电感（键合线 / 引线）：在 50 Ω 线上串联 Z = jωL。

    在 7 GHz、1 nH 时 Z ≈ j44 Ω，已经和 50 Ω 可比 → 反射很明显。
    这是"低温端失配"的典型来源。
    """
    z = 1j * 2.0 * np.pi * freq.f * inductance_h
    return _from_abcd(freq, 1.0, z, 0.0, 1.0, name, z0)


def shunt_capacitance(freq: rf.Frequency, name: str, capacitance_f: float, z0: float = 50.0) -> rf.Network:
    """并联电容（焊盘/连接器寄生）：在 50 Ω 线上并联 Y = jωC。"""
    y = 1j * 2.0 * np.pi * freq.f * capacitance_f
    return _from_abcd(freq, 1.0, 0.0, y, 1.0, name, z0)


def circulator(
    freq: rf.Frequency,
    name: str,
    insertion_loss_db: float = 0.3,
    isolation_db: float = 20.0,
    z0: float = 50.0,
) -> rf.Network:
    """三端口环形器：1→2→3→1 正向，反向隔离。

    S21 = S32 = S13 = 10^(−IL/20)（正向）
    S12 = S23 = S31 = 10^(−Iso/20)（反向泄漏）

    理想环形器正向无损、反向为零；真实器件有 0.2–0.5 dB 插损和 15–25 dB 隔离度。
    """
    tf = 10.0 ** (-insertion_loss_db / 20.0)
    ti = 10.0 ** (-isolation_db / 20.0)
    n = len(freq.f)
    s = np.zeros((n, 3, 3), dtype=complex)
    s[:, 1, 0] = tf
    s[:, 2, 1] = tf
    s[:, 0, 2] = tf
    s[:, 0, 1] = ti
    s[:, 1, 2] = ti
    s[:, 2, 0] = ti
    return _net(freq, s, name, z0)


def isolator(
    freq: rf.Frequency,
    name: str,
    insertion_loss_db: float = 0.3,
    isolation_db: float = 20.0,
    z0: float = 50.0,
) -> rf.Network:
    """隔离器 = 环形器 + 端口 3 接 50 Ω 匹配负载（scikit-rf 里把 1 端口并掉）。

    正向（1→2）通，反向（2→1）只剩 isolation 泄漏。放在样品和 HEMT 之间，
    吸收从 HEMT 侧反射回来的波，保护样品；它**不**保护 HEMT 不被样品侧来波打。
    """
    circ = circulator(freq, f"{name}_circ", insertion_loss_db, isolation_db, z0)
    load = matched_load(freq, f"{name}_load", z0)
    out = connect(circ, 2, load, 0)
    out.name = name
    return out


def amplifier_compression_db(gain_db: float, input_power_dbm: float, p1db_dbm: float) -> float:
    """放大器在大信号下的增益压缩量（dB，≥ 0）。

    ``p1db_dbm`` 是**输出端** 1 dB 压缩点：小信号输出功率打到 ``p1db_dbm + 1`` 时，
    实际输出正好等于 ``p1db_dbm``。用平滑饱和模型（输入功率 P_in，dBm）::

        y = P_in + gain_db                      （小信号输出功率）
        drop = 10·log10(1 + (10^0.1 − 1)·10^(y − p1db − 1)/10)
        P_out = y − drop                        → 高驱动下单调趋于 p1db + 6.87 dBm

    ``P_in ≪ p1db − gain`` 时 drop → 0；drop 随 P_in 单调增大但永不超过饱和值。
    这只是幅度-幅度（AM-AM）压缩，不含相位失真（AM-PM）。
    """
    y = float(input_power_dbm) + float(gain_db)
    expo = float(np.clip((y - float(p1db_dbm) - 1.0) / 10.0, -300.0, 300.0))
    k = 10.0 ** 0.1 - 1.0
    return float(10.0 * np.log10(1.0 + k * 10.0 ** expo))


def amplifier(
    freq: rf.Frequency,
    name: str,
    gain_db: float = 40.0,
    noise_figure_db: float = 4.0,
    s11_db: float = -20.0,
    s22_db: float = -20.0,
    s12_db: float = -45.0,
    p1db_dbm: float | None = None,
    input_power_dbm: float | None = None,
    z0: float = 50.0,
) -> rf.Network:
    """放大器的小信号 S 参数模型（含反向隔离 s12）。

    只用于**链路增益/功率**预算；噪声系数 ``noise_figure_db`` 仅作记录字段，
    本模型不做噪声相关计算（那需要相关矩阵，见 docs/仿真与简化清单.md）。

    可选的增益压缩（**默认关闭**，两个参数都不给时与纯小信号模型逐位一致）：

    * ``p1db_dbm``      : 输出端 1 dB 压缩点（dBm）。
    * ``input_power_dbm``: 该放大器输入口的驱动功率（dBm），S21 按
      :func:`amplifier_compression_db` 的压缩量下调；本模型不自行推算到达放大器的功率。
    """
    if (p1db_dbm is None) != (input_power_dbm is None):
        raise ValueError("p1db_dbm 与 input_power_dbm 必须同时给出（或都不给）")
    gain_eff_db = gain_db
    if p1db_dbm is not None and input_power_dbm is not None:
        gain_eff_db = gain_db - amplifier_compression_db(gain_db, input_power_dbm, p1db_dbm)
    n = len(freq.f)
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 1, 0] = 10.0 ** (gain_eff_db / 20.0)
    s[:, 0, 1] = 10.0 ** (s12_db / 20.0)
    s[:, 0, 0] = -10.0 ** (s11_db / 20.0)
    s[:, 1, 1] = -10.0 ** (s22_db / 20.0)
    return _net(freq, s, name, z0)


def hanger_resonator(
    freq: rf.Frequency,
    name: str,
    fr_hz: float,
    qi: float,
    qc: float,
    z0: float = 50.0,
) -> rf.Network:
    """挂在馈线旁的读出谐振腔（hanger / notch 构型，电容耦合）的标准洛伦兹模型。

    设 ``g = Qi/Qc``（耦合比）、``Ql = Qi/(1+g)``（有载 Q）、``a = Ql/Qc = g/(1+g)``、
    ``x = (f − fr)/fr``，则::

        S21(f) = 1 − a / (1 + 2j·Ql·x)      （透射：谐振处掉下去一个陷波）
        S11(f) = −a / (1 + 2j·Ql·x)         （反射：谐振处反射峰，带外趋于 0）

    物理量：
    * 谐振处 |S21| = 1/(1+g) = Ql/Qi（陷波深度 ``20log10(1+g)`` dB），|S11| = g/(1+g) = Ql/Qc
    * 线宽（FWHM）``κ/2π = fr/Ql``
    * 带外 S21 → 1、S11 → 0（电容耦合的 hanger 远离谐振时对馈线透明）
    * 功率守恒：|S21|² + |S11|² = |1−A|² + |A|² ≤ 1，A = a/(1+2jQl x)，
      因为 |A|² ≤ Re A ⟺ a ≤ 1 —— 恒成立（测试里有数值校验）
    * 过耦合（g ≫ 1，读出腔常态）：陷波很深，同时谐振处 90% 量级的入射功率被**反射**回来
      —— 这是后面样品面反射功率联锁的物理来源。

    简化：线性、单模、对称洛伦兹、无 Fano 不对称、无非线性（高功率下谐振腔频移/展宽不含）。
    """
    if qi <= 0 or qc <= 0:
        raise ValueError("Qi, Qc 必须为正")
    g = qi / qc
    ql = qi / (1.0 + g)
    a = ql / qc
    x = (freq.f - fr_hz) / fr_hz
    amp = a / (1.0 + 2j * ql * x)
    s21 = 1.0 - amp
    n = len(freq.f)
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 1, 0] = s21
    s[:, 0, 1] = s21
    s[:, 0, 0] = -amp
    s[:, 1, 1] = -amp
    return _net(freq, s, name, z0)


def thru(freq: rf.Frequency, name: str = "thru", z0: float = 50.0) -> rf.Network:
    """理想直通（用于替代样品做"直通校准"）。"""
    n = len(freq.f)
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 0, 1] = 1.0
    s[:, 1, 0] = 1.0
    return _net(freq, s, name, z0)


def open_load(freq: rf.Frequency, name: str = "open", z0: float = 50.0) -> rf.Network:
    """理想开路（1 端口，S11 = +1）。比特驱动线末端近似如此：|Γ| ≈ 1。"""
    n = len(freq.f)
    s = np.ones((n, 1, 1), dtype=complex)
    return _net(freq, s, name, z0)


def capacitive_load(freq: rf.Frequency, name: str = "cap_load", capacitance_f: float = 100e-15,
                    z0: float = 50.0) -> rf.Network:
    """1 端口电容负载：比特端口的近似（耦合电容 + 量子电容 ≈ 百 fF 量级对地电容）。

    ``Z_L = 1/(jωC)``，``S11 = (Z_L − Z0)/(Z_L + Z0)``；无损 → |Γ| = 1，只有相位随频率变。
    配合串联的键合线电感，可以演示"纯电抗失配只改相位、不改功率"。
    """
    z = 1.0 / (1j * 2.0 * np.pi * freq.f * capacitance_f)
    g = (z - z0) / (z + z0)
    s = g.reshape(-1, 1, 1)
    return _net(freq, s, name, z0)


def matched_load(freq: rf.Frequency, name: str = "load", z0: float = 50.0) -> rf.Network:
    """理想 50 Ω 匹配负载（1 端口，S11 = 0）。"""
    n = len(freq.f)
    s = np.zeros((n, 1, 1), dtype=complex)
    return _net(freq, s, name, z0)


# --------------------------------------------------------------------------- #
# 级联与逐平面功率
# --------------------------------------------------------------------------- #
@dataclass
class Component:
    """链路里的一个元件：名字、所在温区、类型、skrf 网络。"""

    name: str
    stage: str
    kind: str
    network: rf.Network

    @property
    def nports(self) -> int:
        return int(self.network.nports)


@dataclass
class WaveResult:
    """整条链路的 S 参数 + 每个参考面的前向/反向功率波。

    下标 j = 0..m：平面 0 在链首（源端口），平面 m 在链尾（负载/终端）。
    ``a_pow[:, j]`` = 平面 j 的前向功率 / 源可用功率；``b_pow[:, j]`` = 反向。
    所有功率量以 dBm 给出时都要再加上源功率 ``p_source_dbm``。
    """

    freq_hz: np.ndarray
    s11: np.ndarray
    s21: np.ndarray
    gamma_in: np.ndarray          # (nf, m+1) 从平面 j 往右看的反射系数
    a_pow: np.ndarray             # (nf, m+1) |a|²
    b_pow: np.ndarray             # (nf, m+1) |b|²
    plane_names: list[str]        # 长度 m+1：平面 0 = 源端口，之后每个元件之后一个平面
    plane_stages: list[str]
    p_source_dbm: float = 0.0
    is_1port_terminal: bool = False

    # ---- 常用指标 ---------------------------------------------------------- #
    @property
    def vswr(self) -> np.ndarray:
        return vswr_from_gamma(self.s11)

    @property
    def insertion_loss_db(self) -> np.ndarray:
        """链路传输损耗（−20log10|S21|），负值表示净增益。"""
        return -s_db(self.s21)

    def p_fwd_dbm(self, plane: int) -> np.ndarray:
        return self.p_source_dbm + 10.0 * np.log10(np.maximum(self.a_pow[:, plane], 1e-300))

    def p_back_dbm(self, plane: int) -> np.ndarray:
        return self.p_source_dbm + 10.0 * np.log10(np.maximum(self.b_pow[:, plane], 1e-300))

    def plane_index(self, name: str) -> int:
        """按平面名（"source" 或元件名）取平面序号：元件名对应"该元件之后"的平面。"""
        try:
            return self.plane_names.index(name)
        except ValueError as exc:
            raise KeyError(f"未知平面/元件: {name}") from exc

    def plane_count(self) -> int:
        """参考面总数（源端口 + 每个 2 端口元件之后一个面）。"""
        return len(self.plane_names)


class Chain:
    """一条级联链路。``components`` 里的元件按"源 → 负载"顺序排列。

    最后一个元件可以是 1 端口（开路/匹配负载），此时它是终端而不是级联段。
    """

    def __init__(self, name: str, components: Sequence[Component], freq: rf.Frequency | None = None):
        if not components:
            raise ValueError("链路不能为空")
        self.name = name
        self.components = list(components)
        self.freq = freq if freq is not None else self.components[0].network.frequency
        self._check_consistent()

    def _check_consistent(self) -> None:
        nf = len(self.freq.f)
        for c in self.components[:-1]:
            if c.nports != 2:
                raise ValueError(f"组件 {c.name} 不是 2 端口，只能放在链尾")
        if self.components[-1].nports not in (1, 2):
            raise ValueError("链尾组件必须是 1 或 2 端口")
        for c in self.components:
            if len(c.network.f) != nf:
                raise ValueError(f"组件 {c.name} 频点数与链路不一致")

    # ---- scikit-rf 级联 ------------------------------------------------ #
    @property
    def two_ports(self) -> list[Component]:
        return [c for c in self.components if c.nports == 2]

    @property
    def terminal(self) -> Component | None:
        return self.components[-1] if self.components[-1].nports == 1 else None

    def sample_plane(self) -> int:
        """样品面序号：谐振腔之后的平面；链里没有谐振腔时退化为最后一个 2 端口之后的平面。"""
        names = ["source"] + [c.name for c in self.two_ports]
        for c in self.two_ports:
            if c.kind == "resonator":
                return names.index(c.name)
        return len(self.two_ports)

    def cascade(self) -> rf.Network:
        """用 skrf.network.connect 逐个并口，得到整链 S 参数。"""
        two = self.two_ports
        out = two[0].network
        for c in two[1:]:
            out = connect(out, 1, c.network, 0)
        term = self.terminal
        if term is not None:
            out = connect(out, 1, term.network, 0)
        out.name = self.name
        return out

    def s_matrix(self) -> np.ndarray:
        """整链 S 矩阵；链尾是 1 端口时形状为 (nf,1,1)。"""
        return self.cascade().s

    # ---- 逐平面功率波递推 ---------------------------------------------- #
    def waves(self, p_source_dbm: float = 0.0, gamma_load: complex | None = None) -> WaveResult:
        """算整链 S11/S21 和每个平面的前向/反向功率波。

        递推（对每个频率独立）::

            Γ_in[m] = Γ_L
            Γ_in[k] = S11_k + S12_k·S21_k·Γ_in[k+1] / (1 − S22_k·Γ_in[k+1])
            a[0] = 1,  a[k+1] = a[k]·S21_k / (1 − S22_k·Γ_in[k+1])
            b[k] = Γ_in[k]·a[k]

        这样 S11 = b[0]/a[0]，S21 = a[m]（链尾匹配时正好等于 skrf 级联的 S21）。
        """
        nf = len(self.freq.f)
        two = self.two_ports
        m = len(two)
        term = self.terminal
        if term is not None:
            g_load = term.network.s[:, 0, 0].astype(complex).copy()
        elif gamma_load is None:
            g_load = np.zeros(nf, dtype=complex)
        else:
            g_load = np.full(nf, complex(gamma_load))

        gamma_in = np.zeros((nf, m + 1), dtype=complex)
        gamma_in[:, m] = g_load
        for k in range(m - 1, -1, -1):
            s = two[k].network.s
            den = 1.0 - s[:, 1, 1] * gamma_in[:, k + 1]
            gamma_in[:, k] = s[:, 0, 0] + s[:, 0, 1] * s[:, 1, 0] * gamma_in[:, k + 1] / den

        a = np.zeros((nf, m + 1), dtype=complex)
        a[:, 0] = 1.0
        for k in range(m):
            s = two[k].network.s
            den = 1.0 - s[:, 1, 1] * gamma_in[:, k + 1]
            a[:, k + 1] = a[:, k] * s[:, 1, 0] / den
        b = gamma_in * a

        plane_names = ["source"] + [c.name for c in two]
        plane_stages = ["source"] + [c.stage for c in two]
        return WaveResult(
            freq_hz=self.freq.f.copy(),
            s11=b[:, 0].copy(),
            s21=a[:, m].copy(),
            gamma_in=gamma_in,
            a_pow=np.abs(a) ** 2,
            b_pow=np.abs(b) ** 2,
            plane_names=plane_names,
            plane_stages=plane_stages,
            p_source_dbm=float(p_source_dbm),
            is_1port_terminal=term is not None,
        )

    # ---- 其它 ---------------------------------------------------------- #
    def thru_response(self, skip_kinds: Iterable[str] = ("resonator",)) -> np.ndarray:
        """把指定类型的元件换成直通后，整链的复传输系数 S21(f)。

        用于直通校准：读出链里把谐振腔换成直通，得到的 T_cal = T_in·T_out。
        """
        skip = set(skip_kinds)
        t = np.ones(len(self.freq.f), dtype=complex)
        for c in self.two_ports:
            if c.kind in skip:
                continue
            t = t * c.network.s[:, 1, 0]
        return t

    def stage_table(self, wave: WaveResult, freq_hz: float | None = None) -> list[dict]:
        """某个频率下每个平面的功率/反射表（给报告和作图用）。"""
        f = wave.freq_hz
        idx = int(np.argmin(np.abs(f - freq_hz))) if freq_hz is not None else len(f) // 2
        rows = []
        for j, (name, stage) in enumerate(zip(wave.plane_names, wave.plane_stages)):
            g = wave.gamma_in[idx, j]
            rows.append({
                "plane": j,
                "after": name,
                "stage": stage,
                "gamma_abs": float(np.abs(g)),
                "vswr": float(vswr_from_gamma(g)),
                "p_fwd_dbm": float(wave.p_fwd_dbm(j)[idx]),
                "p_back_dbm": float(wave.p_back_dbm(j)[idx]),
            })
        return rows

    def __len__(self) -> int:
        return len(self.components)
