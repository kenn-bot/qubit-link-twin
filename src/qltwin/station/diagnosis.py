"""Bounded conclusions from measured S-parameters, never a unique component diagnosis."""
from __future__ import annotations

import numpy as np
from scipy.signal import find_peaks

from ..resonator_fit import fit_resonator
from .model import Finding


def db(curve):
    return 20 * np.log10(np.maximum(np.abs(curve), 1e-15))


def analyze(profile, frequency, s11, s21):
    """Quantify the background separately from the resonator's expected reflection peak."""
    n = len(frequency)
    k = max(10, n // 10)
    edges = np.r_[:k, n-k:n]
    transmission = db(s21)
    loss = -float(np.median(transmission[edges]))
    rho = float(np.median(abs(s11[edges])))
    metrics = {"loss_db": loss, "background_rho": rho}
    findings = []
    if rho < 1:
        metrics["vswr"] = (1 + rho) / (1 - rho)
        if metrics["vswr"] > profile.vswr_max:
            findings.append(Finding("reflection", "输入端匹配",
                f"频带两端的背景驻波比 {metrics['vswr']:.3f}，高于 {profile.vswr_max:g}",
                "先核对端口 1 的参考面与校准，再分段复测连接器、转接头和线缆。"))
    if np.max(np.abs(s11)) >= 1:
        findings.append(Finding("reflection_range", "反射数据",
            "存在 |S11| ≥ 1 的频点，被动链路假设不再可靠",
            "核对校准、参考阻抗和链路是否有源，不把该点换算为普通驻波比。", "uncertain"))
    delta = loss - profile.loss_db
    if abs(delta) > profile.loss_tol_db:
        action = ("确认端口 2 接收路径，逐段旁路衰减器和线缆，并用已知直通复测。"
                  if delta > 0 else "确认有源增益、衰减配置和参考面是否与基线一致。")
        findings.append(Finding("loss", "传输链路",
            f"带边插入损耗 {loss:.2f} dB，相对基线 {delta:+.2f} dB，容差 ±{profile.loss_tol_db:g} dB", action))

    def uncertain(code, why):
        findings.append(Finding(code, "谐振与数据质量", why,
            "检查传输方向与扫频范围，加密频点并用已知直通复测。先排除噪声、基线起伏和多重谐振。", "uncertain"))
        return metrics, findings

    # Demand a resolved interior dip, not just one low sample or a converged optimizer.
    robust = np.median(np.lib.stride_tricks.sliding_window_view(transmission, 3), axis=1)
    idx = int(np.argmin(robust)) + 1
    depth = -loss - float(robust[idx - 1])
    metrics["dip_db"] = depth
    diff = np.r_[np.diff(transmission[:k]), np.diff(transmission[-k:])]
    noise = float(np.median(np.abs(diff - np.median(diff))) / 0.954)
    metrics["edge_noise_db"] = noise
    if depth < max(profile.min_dip_db, 6*noise):
        return uncertain("weak", f"有效凹陷仅 {depth:.2f} dB，未达到深度或信噪要求。")
    if not k <= idx < n-k:
        return uncertain("edge", "最深凹陷在频带边缘，无法可靠分离背景和谐振。")
    peaks, _ = find_peaks(-robust, prominence=max(profile.min_dip_db, 6*noise), distance=3)
    if len(peaks) != 1:
        return uncertain("ambiguous", "没有唯一、清晰的谐振凹陷。")
    baseline = np.median(np.abs(s21[edges]))
    if baseline < 1e-14 or np.any(np.abs(s21) == 0):
        return uncertain("floor", "传输幅度为零或接近数值下限。")
    y = s21 / baseline
    try:
        fit = fit_resonator(frequency, y)
        residual = float(np.sqrt(np.mean(abs(fit.model_full(frequency) - y)**2)))
    except (ValueError, ArithmeticError, RuntimeError, np.linalg.LinAlgError):
        return uncertain("fit", "复数 S21 拟合失败。")
    if not fit.converged or not np.isfinite([fit.fr_hz, fit.kappa_hz, residual]).all():
        return uncertain("fit", "拟合未收敛或参数无效。")
    step = float(np.median(np.diff(frequency)))
    metrics["residual"] = residual
    if (residual > 0.1 or fit.kappa_hz < 4*step or fit.kappa_hz > np.ptp(frequency)/5
            or abs(fit.fr_hz-frequency[idx]) > max(2*step, fit.kappa_hz/2)
            or not frequency[k] <= fit.fr_hz <= frequency[-k-1]):
        return uncertain("quality", "拟合残差、线宽分辨率或谐振位置未通过检查。")
    fr = fit.fr_hz / 1e6
    offset = fr - profile.target_mhz
    metrics.update(fr_mhz=fr, offset_mhz=offset, linewidth_mhz=fit.kappa_hz/1e6)
    if abs(offset) > profile.detune_mhz:
        findings.append(Finding("detuning", "谐振频率",
            f"拟合中心 {fr:.6f} MHz，偏移 {offset:+.4f} MHz，容差 ±{profile.detune_mhz:g} MHz",
            "确认目标频率及参考时钟，再比较不同温度与偏置条件的重复测量，检查谐振器或负载变化。"))
    return metrics, findings
