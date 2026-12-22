"""振荡/衰减曲线拟合：Rabi、Ramsey、T1。

统一模型（阻尼余弦）::

    y(t) = offset + amplitude · exp(−t/τ) · cos(2π f t + φ)

* Rabi  : f = 拉比频率 → π 脉冲长度 t_π = 1/(2f)
* Ramsey: f = 失谐 δ（把比特频率往回调 δ 即可对上），τ = T2*
* T1    : y(t) = offset + amplitude·exp(−t/T1)

初值全部从数据取（FFT 峰给 f、峰谷给幅值、均值给 offset），再做有界非线性最小二乘。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
from scipy.optimize import least_squares


@dataclass
class OscillationFit:
    freq_mhz: float
    tau_ns: float
    amplitude: float
    offset: float
    phase_rad: float
    rms: float
    r2: float
    fft_guess_mhz: float
    nfev: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DecayFit:
    t1_us: float
    amplitude: float
    offset: float
    rms: float
    r2: float
    nfev: int

    def to_dict(self) -> dict:
        return asdict(self)


def _fft_peak(t: np.ndarray, y: np.ndarray) -> float:
    """FFT 主峰频率（1/时间单位）。去均值后加 Hann 窗减少泄漏。"""
    dt = float(t[1] - t[0])
    y0 = y - np.mean(y)
    w = np.hanning(len(y0))
    spec = np.abs(np.fft.rfft(y0 * w))
    freqs = np.fft.rfftfreq(len(y0), d=dt)
    if len(spec) < 2:
        return 0.0
    return float(freqs[1 + int(np.argmax(spec[1:]))])


def fit_damped_cosine(t, y, f_min: float = 0.0, f_max: float | None = None) -> OscillationFit:
    """拟合 offset + A·exp(−t/τ)·cos(2πft+φ)。t 单位任意，输出频率单位为 1/t 的倒数。"""
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    span = float(t[-1] - t[0])
    dt = float(np.median(np.diff(t)))
    if f_max is None:
        f_max = 0.48 / dt
    f_guess = float(np.clip(_fft_peak(t, y), max(f_min, 1e-6), f_max * 0.98))
    offset0 = float(np.mean(y))
    amp0 = 0.5 * float(np.max(y) - np.min(y)) or 0.1
    tau0 = max(span, 1e-9)
    # 初相位：在 FFT 频率上做一次线性最小二乘（cos/sin 系数）
    c0 = np.cos(2 * np.pi * f_guess * t)
    s0 = np.sin(2 * np.pi * f_guess * t)
    M = np.column_stack([np.ones_like(t), c0, s0])
    coef, *_ = np.linalg.lstsq(M, y - offset0, rcond=None)
    a_cos, b_sin = float(coef[1]), float(coef[2])
    phi0 = float(np.arctan2(-b_sin, a_cos))
    amp0 = float(np.clip(np.hypot(a_cos, b_sin), 1e-3, 2.0))

    def model(p, tt):
        off, amp, tau, f, phi = p
        return off + amp * np.exp(-tt / tau) * np.cos(2 * np.pi * f * tt + phi)

    def resid(p):
        return model(p, t) - y

    p0 = np.array([offset0, amp0, tau0, f_guess, phi0])
    lo = np.array([-1.0, 0.0, span / 200.0, max(f_min, 1e-7), -4 * np.pi])
    hi = np.array([2.0, 3.0, 1e9 * max(span, 1.0), f_max, 4 * np.pi])
    p0 = np.clip(p0, lo + 1e-12, hi - 1e-12)
    res = least_squares(resid, p0, bounds=(lo, hi), x_scale="jac", max_nfev=4000,
                        ftol=1e-14, xtol=1e-14, gtol=1e-14)
    off, amp, tau, f, phi = res.x
    yhat = model(res.x, t)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2)) or 1e-30
    return OscillationFit(
        freq_mhz=float(f * 1e3),          # t 以 ns 为单位时 f 是 1/ns = GHz → MHz
        tau_ns=float(tau),
        amplitude=float(amp),
        offset=float(off),
        phase_rad=float(phi),
        rms=float(np.sqrt(np.mean((y - yhat) ** 2))),
        r2=float(1.0 - ss_res / ss_tot),
        fft_guess_mhz=float(f_guess * 1e3),
        nfev=int(res.nfev),
    )


def fit_rabi(t_ns, pe) -> OscillationFit:
    """Rabi 拟合：返回 f_rabi_mhz；t_π = 1/(2·f_Rabi)。"""
    return fit_damped_cosine(t_ns, pe)


def eval_damped_cosine(t_ns, fit: OscillationFit):
    """用拟合结果在任意时间点算模型值（t 单位 ns）。"""
    t = np.asarray(t_ns, dtype=float)
    f_ghz = fit.freq_mhz * 1e-3
    return fit.offset + fit.amplitude * np.exp(-t / fit.tau_ns) * np.cos(2 * np.pi * f_ghz * t + fit.phase_rad)


def eval_decay(t_us, fit: DecayFit):
    t = np.asarray(t_us, dtype=float)
    return fit.offset + fit.amplitude * np.exp(-t / fit.t1_us)


def fit_ramsey(tau_ns, pe) -> OscillationFit:
    """Ramsey 拟合：freq_mhz 即失谐 δ，tau_ns 即 T2*。"""
    return fit_damped_cosine(tau_ns, pe)


def fit_t1(t_us, pe) -> DecayFit:
    """T1 拟合：offset + A·exp(−t/T1)。"""
    t = np.asarray(t_us, dtype=float)
    y = np.asarray(pe, dtype=float)
    off0 = float(np.mean(y[-3:]))
    amp0 = float(np.max(y[:3]) - off0) or 1.0
    t1_0 = float(t[-1] / 3.0)
    if t1_0 <= 0:
        t1_0 = 1.0
    # 用半衰点再估一次
    half = off0 + 0.5 * amp0
    below = np.where(y <= half)[0]
    if len(below):
        t1_0 = float(t[below[0]] / np.log(2.0))

    def model(p, tt):
        off, amp, t1 = p
        return off + amp * np.exp(-tt / t1)

    def resid(p):
        return model(p, t) - y

    p0 = np.array([off0, amp0, max(t1_0, 1e-6)])
    lo = np.array([-1.0, 0.05, 1e-4])
    hi = np.array([1.5, 2.0, 1e6])
    p0 = np.clip(p0, lo + 1e-12, hi - 1e-12)
    res = least_squares(resid, p0, bounds=(lo, hi), x_scale="jac", max_nfev=2000,
                        ftol=1e-14, xtol=1e-14, gtol=1e-14)
    off, amp, t1 = res.x
    yhat = model(res.x, t)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2)) or 1e-30
    return DecayFit(t1_us=float(t1), amplitude=float(amp), offset=float(off),
                    rms=float(np.sqrt(np.mean((y - yhat) ** 2))), r2=float(1.0 - ss_res / ss_tot),
                    nfev=int(res.nfev))
