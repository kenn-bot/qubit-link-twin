"""读出谐振腔的复 S21 自动拟合：一次拟合出 增益/增益斜率/相位/时延/谐振频率/线宽/Q。

模型（整链测得的复传输）::

    S21(f) = A · 10^(s·(f−f_ref)/1e9/20) · exp(j(φ0 − 2π f τ)) · [1 − a / (1 + 2j·Ql·(f−fr)/fr)]

    a = Ql/Qc = g/(1+g),   g = Qi/Qc,   Ql = Qi/(1+g)

* ``A, s, φ0, τ``：链路增益、增益斜率（dB/GHz，吸收线缆损耗随频率的倾斜）、固定相移、线缆时延
* ``fr``：谐振中心频率；``Qi``：内损耗品质因数；``Qc``：耦合品质因数
* 有载品质因数 ``Ql = Qi/(1+g)``，线宽 ``κ = fr/Ql``，陷波深度 ``20log10(1+g)`` dB
* 谐振处 |S21| = 1/(1+g)，|S11| = g/(1+g) = Ql/Qc

先把带外相位斜率拟合成 τ、截距拟合成 φ0，把时延除掉；再从陷波形状（最低点、深度、半高宽）
取 fr / Qi / Qc 初值；最后用 scipy ``least_squares`` 对复残差做有界非线性最小二乘。
初值全部来自数据本身，没有写死"正确答案"。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
from scipy.optimize import least_squares


@dataclass
class ResonatorFit:
    fr_hz: float
    qi: float
    qc: float
    ql: float
    kappa_hz: float            # 线宽 FWHM（Hz）
    notch_depth_db: float      # 谐振处相对带外的陷波深度
    gain: float                # 线性增益 A（在 f_ref 处）
    gain_slope_db_per_ghz: float
    f_ref_hz: float            # 增益参考频率（拟合频带中心）
    phase0_rad: float
    delay_ns: float
    fit_rms_db: float          # |S21| 的拟合残差 RMS（dB）
    fit_max_db: float          # 最大残差（dB）
    converged: bool
    success: bool
    nfev: int

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def g(self) -> float:
        return self.qi / self.qc

    @property
    def s11_at_resonance(self) -> float:
        """谐振处的反射系数幅值 |S11(fr)| = g/(1+g) = Ql/Qc。"""
        return self.g / (1.0 + self.g)

    def _amp(self, freq_hz: np.ndarray) -> np.ndarray:
        """A(f) = a/(1 + 2j·Ql·x)：S21 = 1 − A，S11 = −A。"""
        f = np.asarray(freq_hz, dtype=float)
        x = (f - self.fr_hz) / self.fr_hz
        a = self.ql / self.qc
        return a / (1.0 + 2j * self.ql * x)

    def s21_sample(self, freq_hz: np.ndarray) -> np.ndarray:
        """样品（谐振腔）自身的复传输 S21，已去掉链路增益和时延：1 − A(f)。"""
        return 1.0 - self._amp(freq_hz)

    def s11_sample(self, freq_hz: np.ndarray) -> np.ndarray:
        """样品（谐振腔）自身的复反射 S11：−A(f)。"""
        return -self._amp(freq_hz)

    def model_full(self, freq_hz: np.ndarray) -> np.ndarray:
        """整链的复 S21 模型（含增益、增益斜率与线缆时延）。"""
        f = np.asarray(freq_hz, dtype=float)
        gain_f = self.gain * 10.0 ** (self.gain_slope_db_per_ghz * (f - self.f_ref_hz) / 1e9 / 20.0)
        return gain_f * np.exp(1j * (self.phase0_rad - 2 * np.pi * f * self.delay_ns * 1e-9)) * self.s21_sample(f)


def resonator_model(freq_hz, gain, phase0_rad, delay_ns, fr_hz, qi, qc,
                    gain_slope_db_per_ghz: float = 0.0, f_ref_hz: float | None = None):
    """参数化模型（供拟合内部使用）：增益·斜率·时延·[1 − a/(1+2j Ql x)]。"""
    f = np.asarray(freq_hz, dtype=float)
    f_ref = float(f_ref_hz) if f_ref_hz is not None else 0.5 * float(f[0] + f[-1])
    g = qi / qc
    ql = qi / (1.0 + g)
    a = ql / qc
    x = (f - fr_hz) / fr_hz
    s21_res = 1.0 - a / (1.0 + 2j * ql * x)
    gain_f = gain * 10.0 ** (gain_slope_db_per_ghz * (f - f_ref) / 1e9 / 20.0)
    return gain_f * np.exp(1j * (phase0_rad - 2 * np.pi * f * delay_ns * 1e-9)) * s21_res


def _initial_guess(freq_hz: np.ndarray, s21: np.ndarray):
    """从数据本身取初值：带外相位 → τ,φ0；去时延后的陷波 → fr, Qi, Qc。"""
    f = np.asarray(freq_hz, dtype=float)
    n = len(f)
    edge = np.zeros(n, dtype=bool)
    edge[: max(n // 8, 3)] = True
    edge[-max(n // 8, 3):] = True
    # ---- 1. 带外相位（两端各 ~12% 的点，避开拓扑相位翻转的谐振区）
    ph = np.unwrap(np.angle(s21))
    slope, intercept = np.polyfit(f[edge], ph[edge], 1)
    tau_ns = float(np.clip(-slope / (2 * np.pi) * 1e9, -5.0, 300.0))
    phi0 = float(intercept)
    # ---- 2. 去掉时延后的幅值
    s_de = s21 * np.exp(-1j * (phi0 - 2 * np.pi * f * tau_ns * 1e-9))
    mag = np.abs(s_de)
    gain0 = float(np.median(mag[edge]))
    if gain0 <= 0:
        gain0 = float(np.max(mag)) or 1.0
    idx = np.where(~edge)[0]
    i_min = idx[np.argmin(mag[idx])]
    fr0 = float(f[i_min])
    depth = float(np.clip(1.0 - mag[i_min] / gain0, 1e-3, 0.999))
    g0 = float(np.clip(depth / (1.0 - depth), 0.01, 500.0))
    # 半高宽 → Ql → Qi/Qc
    half = gain0 * (1.0 - 0.5 * depth)
    left = np.where(mag[:i_min] >= half)[0]
    right = np.where(mag[i_min:] >= half)[0]
    if len(left) and len(right):
        f_l = f[left[-1]]
        f_r = f[i_min + right[0]]
        fwhm = max(f_r - f_l, (f[-1] - f[0]) / n)
    else:
        fwhm = (f[-1] - f[0]) / 10.0
    ql0 = fr0 / fwhm
    qi0 = float(np.clip(ql0 * (1.0 + g0), 200.0, 5e6))
    qc0 = float(np.clip(qi0 / g0, 50.0, 5e6))
    return gain0, phi0, tau_ns, fr0, qi0, qc0


def fit_resonator(freq_hz, s21, f_center_guess: float | None = None) -> ResonatorFit:
    """对整链复 S21 做有界非线性最小二乘拟合，返回 :class:`ResonatorFit`。

    参数向量（已缩放，量纲归一）::

        [gain, gain_slope_db_per_ghz, phi0, tau_ns, df_mhz, log10(Qi), log10(Qc)]

    ``df_mhz`` 是 fr 相对频带中心的偏移，避免 fr 与 Q 强相关。
    """
    f = np.asarray(freq_hz, dtype=float)
    y = np.asarray(s21, dtype=complex)
    if f.ndim != 1 or y.shape != f.shape or len(f) < 16:
        raise ValueError("拟合至少需要 16 个频点的一维数组")
    if not np.isfinite(f).all() or f[0] <= 0 or np.any(np.diff(f) <= 0):
        raise ValueError("频率必须有限、为正且严格递增")
    if not np.isfinite(y).all() or not np.any(y):
        raise ValueError("S21 包含非有限值或全零")
    f_ref = float(f_center_guess) if f_center_guess is not None else 0.5 * (f[0] + f[-1])
    if not np.isfinite(f_ref) or not f[0] <= f_ref <= f[-1]:
        raise ValueError("拟合中心必须位于扫频范围内")
    gain0, phi0, tau0, fr0, qi0, qc0 = _initial_guess(f, y)
    scale = float(np.sqrt(np.mean(np.abs(y) ** 2))) or 1.0
    span_mhz = (f[-1] - f[0]) / 1e6

    def unpack(p):
        gain, slope, phi0_, tau_ns, df_mhz, lqi, lqc = p
        return gain, slope, phi0_, tau_ns, f_ref + df_mhz * 1e6, 10.0 ** lqi, 10.0 ** lqc

    def model(p):
        gain, slope, phi0_, tau_ns, fr, qi, qc = unpack(p)
        return resonator_model(f, gain, phi0_, tau_ns, fr, qi, qc, slope, f_ref)

    def residual(p):
        r = (model(p) - y) / scale
        return np.concatenate([r.real, r.imag])

    p0 = np.array([gain0, 0.0, phi0, tau0, (fr0 - f_ref) / 1e6, np.log10(qi0), np.log10(qc0)], dtype=float)
    lo = np.array([1e-6 * scale, -60.0, -np.inf, -10.0, -0.45 * span_mhz, 2.0, 1.5])
    hi = np.array([1e4 * scale, 60.0, np.inf, 400.0, 0.45 * span_mhz, 7.0, 7.0])
    p0 = np.clip(p0, lo + 1e-9, hi - 1e-9)

    def solve(start):
        return least_squares(residual, start, bounds=(lo, hi), method="trf", x_scale="jac",
                             max_nfev=6000, ftol=1e-13, xtol=1e-13, gtol=1e-13)

    res = solve(p0)
    nfev = res.nfev
    # 深陷波处的噪声可能让全带解缠多绕一圈。仅在复残差过大或未收敛时，
    # 分别拟合两端的相位斜率，避免把跨陷波的整圈误差当作电缆时延。
    if not res.success or np.sqrt(2 * res.cost / len(f)) > 0.2:
        k = max(len(f) // 8, 3)
        ends = (slice(None, k), slice(-k, None))
        slopes = [np.polyfit(f[s], np.unwrap(np.angle(y[s])), 1)[0] for s in ends]
        retry = p0.copy()
        retry[3] = np.clip(-np.mean(slopes) * 1e9 / (2 * np.pi), lo[3], hi[3])
        edge = np.r_[:k, len(f) - k:len(f)]
        retry[2] = np.angle(np.mean(y[edge] * np.exp(2j * np.pi * f[edge] * retry[3] * 1e-9)))
        alt = solve(retry)
        nfev += alt.nfev
        if alt.success and (not res.success or alt.cost < res.cost):
            res = alt
    gain, slope, phi0_, tau_ns, fr, qi, qc = unpack(res.x)
    model_y = resonator_model(f, gain, phi0_, tau_ns, fr, qi, qc, slope, f_ref)
    db_err = 20.0 * np.log10(np.maximum(np.abs(model_y), 1e-15)) - 20.0 * np.log10(np.maximum(np.abs(y), 1e-15))

    g = qi / qc
    ql = qi / (1.0 + g)
    return ResonatorFit(
        fr_hz=float(fr),
        qi=float(qi),
        qc=float(qc),
        ql=float(ql),
        kappa_hz=float(fr / ql),
        notch_depth_db=float(20.0 * np.log10(1.0 + g)),
        gain=float(gain),
        gain_slope_db_per_ghz=float(slope),
        f_ref_hz=float(f_ref),
        phase0_rad=float(phi0_),
        delay_ns=float(tau_ns),
        fit_rms_db=float(np.sqrt(np.mean(db_err ** 2))),
        fit_max_db=float(np.max(np.abs(db_err))),
        converged=bool(res.success),
        success=bool(res.status > 0),
        nfev=int(nfev),
    )
