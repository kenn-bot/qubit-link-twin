"""谐振腔复 S21 自动拟合的单元测试：已知真值恢复、整链数据、边界情况。"""
from __future__ import annotations

import numpy as np
import pytest

from qltwin.chains import build_readout_chain
from qltwin.config import load_config
from qltwin.resonator_fit import ResonatorFit, fit_resonator, resonator_model
from qltwin.skrf_link import make_freq


def test_fit_recovers_synthetic_parameters():
    f = np.linspace(6.6e9, 7.4e9, 801)
    truth = dict(fr_hz=7.010e9, qi=40000.0, qc=2000.0)
    y = resonator_model(f, gain=0.9, phase0_rad=0.4, delay_ns=22.0,
                        gain_slope_db_per_ghz=1.5, f_ref_hz=7.0e9, **truth)
    fit = fit_resonator(f, y)
    assert fit.converged and fit.success
    assert fit.fr_hz == pytest.approx(truth["fr_hz"], abs=5e3)
    assert fit.qi == pytest.approx(truth["qi"], rel=0.02)
    assert fit.qc == pytest.approx(truth["qc"], rel=0.02)
    assert fit.gain == pytest.approx(0.9 * 10 ** (1.5 * 0.01 / 20), rel=0.01)
    assert fit.gain_slope_db_per_ghz == pytest.approx(1.5, abs=0.1)
    assert fit.delay_ns == pytest.approx(22.0, abs=0.5)
    assert fit.fit_rms_db < 0.01
    # 派生量的自洽性
    g = fit.qi / fit.qc
    assert fit.ql == pytest.approx(fit.qi / (1 + g), rel=1e-12)
    assert fit.kappa_hz == pytest.approx(fit.fr_hz / fit.ql, rel=1e-12)
    assert fit.notch_depth_db == pytest.approx(20 * np.log10(1 + g), rel=1e-12)
    assert fit.s11_at_resonance == pytest.approx(g / (1 + g), rel=1e-12)
    # 模型与数据吻合
    assert np.allclose(np.abs(fit.model_full(f)), np.abs(y), rtol=1e-4)


def test_fit_on_simulated_readout_chain():
    cfg = load_config()
    f = make_freq(6.6e9, 7.4e9, 801)
    chain = build_readout_chain(f, cfg)
    w = chain.waves(p_source_dbm=0.0)
    fit = fit_resonator(f.f, w.s21)
    rp = cfg["resonator"]
    assert fit.converged and fit.success
    assert fit.fr_hz == pytest.approx(rp["fr_hz"], abs=0.5e6)
    assert fit.qi == pytest.approx(rp["qi"], rel=0.05)
    assert fit.qc == pytest.approx(rp["qc"], rel=0.05)
    assert fit.fit_rms_db < 0.15          # 整链有多次反射纹波，允许略大于纯模型
    assert fit.delay_ns > 0


def test_fit_rejects_short_input():
    with pytest.raises(ValueError):
        fit_resonator(np.linspace(6.9e9, 7.1e9, 8), np.ones(8, dtype=complex))
    with pytest.raises(ValueError):
        fit_resonator(np.linspace(6.9e9, 7.1e9, 32), np.ones(16, dtype=complex))


def test_resonator_fit_sample_models():
    fit = ResonatorFit(fr_hz=7e9, qi=50000, qc=2500, ql=50000 / 21, kappa_hz=7e9 / (50000 / 21),
                       notch_depth_db=20 * np.log10(21), gain=1.0, gain_slope_db_per_ghz=0.0,
                       f_ref_hz=7e9, phase0_rad=0.0, delay_ns=0.0, fit_rms_db=0.0, fit_max_db=0.0,
                       converged=True, success=True, nfev=0)
    f = np.array([7e9, 7.2e9])          # 谐振处 / 偏离 200 MHz（约 68 个线宽）→ 带外透明
    s21 = fit.s21_sample(f)
    s11 = fit.s11_sample(f)
    assert abs(s21[0]) == pytest.approx(1 / 21, rel=1e-12)
    assert abs(s11[0]) == pytest.approx(20 / 21, rel=1e-12)
    assert abs(s21[1] - 1.0) < 0.02                 # 带外趋于透明
    assert np.all(np.abs(s21) ** 2 + np.abs(s11) ** 2 <= 1.0 + 1e-12)   # 无源

@pytest.mark.parametrize("delay_ns", [0.0, 22.0])
def test_deep_notch_phase_wrap_with_noise(delay_ns):
    f = np.linspace(6.95e9, 7.05e9, 501)
    fr = 7.00007e9
    rng = np.random.default_rng(20261221)
    y = resonator_model(f, 1, 0, 0, fr, 50000, 2500)
    y += 0.05 * (rng.normal(size=f.size) + 1j * rng.normal(size=f.size))
    fit = fit_resonator(f, y * np.exp(-2j * np.pi * f * delay_ns * 1e-9))
    assert fit.converged
    assert abs(fit.fr_hz - fr) < 1e5
    assert abs(fit.delay_ns - delay_ns) < 0.1
