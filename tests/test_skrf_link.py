"""链路模型（scikit-rf）单元测试：无源性、谐振公式、级联一致性、校准量。"""
from __future__ import annotations

import numpy as np
import pytest

from qltwin.chains import build_readout_chain, build_xy_chain, readout_calibration
from qltwin.config import load_config
from qltwin.skrf_link import (
    attenuator, circulator, connector, gamma_from_vswr, hanger_resonator, isolator,
    lossy_cable, make_freq, s_db, vswr_from_gamma,
)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def freq():
    return make_freq(6.6e9, 7.4e9, 201)


def test_vswr_roundtrip():
    for v in (1.0, 1.2, 1.5, 2.0, 5.0):
        g = gamma_from_vswr(v)
        assert vswr_from_gamma(g) == pytest.approx(v, rel=1e-12)
    with pytest.raises(ValueError):
        gamma_from_vswr(0.9)


def test_cable_loss_and_delay(freq):
    net = lossy_cable(freq, "c", 1.0, loss_sqrt_db_per_m_per_sqrtghz=0.25, loss_linear_db_per_m_per_ghz=0.02, eps_eff=2.05)
    f_ghz = 7.0
    i = int(np.argmin(np.abs(freq.f - f_ghz * 1e9)))
    expected_db = -(0.25 * np.sqrt(f_ghz) + 0.02 * f_ghz)
    assert s_db(net.s[i, 1, 0]) == pytest.approx(expected_db, abs=1e-9)
    # 相位对应的群时延 = √ε·L/c = 4.76 ns/m
    tau = -np.gradient(np.unwrap(np.angle(net.s[:, 1, 0])), 2 * np.pi * freq.f)
    assert np.allclose(tau * 1e9, np.sqrt(2.05) / 299792458 * 1e9, atol=1e-6)   # √ε_eff·L/c = 4.776 ns/m
    assert np.allclose(net.s[:, 0, 1], net.s[:, 1, 0])


def test_attenuator_matched_and_mismatched(freq):
    att = attenuator(freq, "a", 20.0, vswr=1.0)
    assert np.allclose(np.abs(att.s[:, 1, 0]), 0.1)
    assert np.allclose(att.s[:, 0, 0], 0.0)
    bad = attenuator(freq, "b", 20.0, vswr=2.0, mismatch_phase=0.3)
    g = abs(bad.s[0, 0, 0])
    assert g == pytest.approx(1 / 3, rel=1e-12)
    # 无源：|S11|² + |S21|² ≤ 1
    assert np.all(np.abs(bad.s[:, 0, 0]) ** 2 + np.abs(bad.s[:, 1, 0]) ** 2 <= 1.0 + 1e-12)
    assert vswr_from_gamma(bad.s[0, 0, 0]) == pytest.approx(2.0, rel=1e-12)


def test_connector_is_zero_db_mismatch(freq):
    c = connector(freq, "c", vswr=2.2)
    assert abs(c.s[0, 1, 0]) == pytest.approx(np.sqrt(1 - (1.2 / 3.2) ** 2), rel=1e-12)


def test_hanger_resonator_on_resonance_formulas(freq, cfg):
    rp = cfg["resonator"]
    net = hanger_resonator(freq, "r", rp["fr_hz"], rp["qi"], rp["qc"])
    g = rp["qi"] / rp["qc"]
    i0 = len(freq.f) // 2
    assert freq.f[i0] == pytest.approx(rp["fr_hz"])
    assert abs(net.s[i0, 1, 0]) == pytest.approx(1.0 / (1.0 + g), rel=1e-12)
    assert abs(net.s[i0, 0, 0]) == pytest.approx(g / (1.0 + g), rel=1e-12)
    # 带外透明
    assert abs(net.s[0, 1, 0]) == pytest.approx(1.0, abs=2e-3)
    assert abs(net.s[0, 0, 0]) < 5e-3
    # 无源 + 互易
    total = np.abs(net.s[:, 0, 0]) ** 2 + np.abs(net.s[:, 1, 0]) ** 2
    assert np.all(total <= 1.0 + 1e-12)
    assert np.allclose(net.s[:, 0, 1], net.s[:, 1, 0])
    # 线宽：|S21|² 半高全宽 = κ = fr/Ql（用 5 kHz 细网格量）
    ql = rp["qi"] / (1.0 + g)
    kappa = rp["fr_hz"] / ql
    fine = make_freq(rp["fr_hz"] - 20e6, rp["fr_hz"] + 20e6, 8001)
    net_fine = hanger_resonator(fine, "rf", rp["fr_hz"], rp["qi"], rp["qc"])
    power = np.abs(net_fine.s[:, 1, 0]) ** 2
    dip = 1.0 - power                      # 吸收谱：谐振处最大、带外趋于 0
    half = 0.5 * dip.max()
    i0 = int(np.argmax(dip))
    iL = iR = i0
    while iL > 0 and dip[iL - 1] >= half:
        iL -= 1
    while iR < len(dip) - 1 and dip[iR + 1] >= half:
        iR += 1
    fwhm = fine.f[iR] - fine.f[iL]
    assert fwhm == pytest.approx(kappa, rel=0.03)


def test_circulator_and_isolator(freq):
    circ = circulator(freq, "c", insertion_loss_db=0.5, isolation_db=25.0)
    assert abs(circ.s[10, 1, 0]) == pytest.approx(10 ** (-0.5 / 20), rel=1e-12)
    assert abs(circ.s[10, 0, 1]) == pytest.approx(10 ** (-25 / 20), rel=1e-12)
    iso = isolator(freq, "i", insertion_loss_db=0.4, isolation_db=30.0)
    assert iso.nports == 2
    assert abs(iso.s[10, 1, 0]) == pytest.approx(10 ** (-0.4 / 20), rel=1e-12)
    assert abs(iso.s[10, 0, 1]) == pytest.approx(10 ** (-30 / 20), rel=1e-12)
    assert abs(iso.s[10, 0, 0]) < 1e-12 and abs(iso.s[10, 1, 1]) < 1e-12   # 端口匹配


def test_waves_matches_skrf_cascade_readout(cfg, freq):
    ch = build_readout_chain(freq, cfg)
    w = ch.waves(p_source_dbm=0.0)
    casc = ch.cascade().s
    assert np.allclose(w.s21, casc[:, 1, 0])
    assert np.allclose(w.s11, casc[:, 0, 0], atol=1e-12)


def test_waves_xy_open_terminal(cfg, freq):
    ch = build_xy_chain(freq, cfg)
    w = ch.waves(p_source_dbm=0.0)
    assert w.is_1port_terminal
    casc = ch.cascade()
    assert casc.nports == 1
    assert np.allclose(w.s11, casc.s[:, 0, 0], atol=1e-12)
    assert ch.sample_plane() == len(ch.two_ports) == w.plane_count() - 1
    sp = ch.sample_plane()
    # 标称：源端口匹配（VSWR≈1），比特面近似全反射
    assert np.max(w.vswr) < 1.01
    assert np.allclose(np.abs(w.gamma_in[:, sp]), 1.0, atol=1e-9)   # 无损终端：|Γ| = 1
    # 功率守恒：源端口 |a|²−|b|² = 0（全反射，无耗）+ 各级耗散 ≥ 0
    assert np.all(w.a_pow[:, 0] - w.b_pow[:, 0] >= -1e-12)
    dp = w.a_pow[:, 0] - w.b_pow[:, 0]
    assert np.all(dp >= -1e-12)


def test_xy_nominal_path_loss(cfg, freq):
    ch = build_xy_chain(freq, cfg)
    w = ch.waves(-30.0)
    sp = ch.sample_plane()
    i = int(np.argmin(np.abs(freq.f - 7e9)))
    # ① 衰减器之和 60 dB + 线缆 ~1.7 dB：键合线之前（平面 10）的路径损耗
    loss_to_wire = -30.0 - w.p_fwd_dbm(10)[i]
    assert 61.0 < loss_to_wire < 62.5
    # ② 比特面（平面 11）的波幅还叠加了键合线—端口电容的驻波，比平面 10 高约 2.2 dB
    #   （100 fF 在 7 GHz 近似短路，入射波与反射波同相叠加 → 电压抬高；不是链路净放大）
    loss = -s_db(w.s21)[i]
    assert w.p_fwd_dbm(sp)[i] == pytest.approx(-30.0 - loss, abs=1e-9)
    assert loss_to_wire - loss == pytest.approx(2.16, abs=0.25)
    assert 59.2 < loss < 59.9


def test_xy_room_connector_fault_raises_vswr(cfg, freq):
    from qltwin.config import apply_overrides
    nominal = build_xy_chain(freq, cfg).waves(0.0)
    faulty = build_xy_chain(freq, apply_overrides(cfg, {"xy": {"input.1": {"vswr": 2.2}}})).waves(0.0)
    i = np.argmin(np.abs(freq.f - 7e9))
    assert nominal.vswr[i] == pytest.approx(1.0, abs=1e-4)
    assert faulty.vswr[i] == pytest.approx(1.86, abs=0.02)
    # 反射回源端的功率上涨 100 dB 量级
    assert faulty.p_back_dbm(0)[i] - nominal.p_back_dbm(0)[i] > 90.0


def test_reactive_cold_mismatch_changes_only_phase(cfg, freq):
    """10 mK 的键合线（纯电抗）+ 全反射端口电容：无损网络 |Γ| 恒为 1。

    * 源端口看到的 VSWR、反射功率、各平面的｜a｜²（键合线之前）**一个都不变**——
      源端口也看不到冷端失配（被 60 dB 衰减链吃掉）。
    * 变的是相位（驻波位置移动），以及**键合线之后的比特面波幅**：
      2.4 nH→4 nH 后 L-C 更接近串联谐振，比特面电压驻波被抬高约 8 dB。
      这提醒我们：电抗性失配不吸收功率，但会改变样品面上的驱动幅度与相位。
    """
    from qltwin.config import apply_overrides
    nominal = build_xy_chain(freq, cfg).waves(0.0)
    cold = build_xy_chain(freq, apply_overrides(cfg, {"xy": {"input.10": {"inductance_nh": 4.0}}})).waves(0.0)
    assert np.allclose(nominal.vswr, cold.vswr, rtol=1e-9)
    assert np.allclose(np.abs(nominal.gamma_in), np.abs(cold.gamma_in), rtol=1e-9)
    # 键合线之前（平面 0..10）的功率分布完全一致；源端口净输入功率也一致
    assert np.allclose(nominal.a_pow[:, :11], cold.a_pow[:, :11], rtol=1e-9)
    assert np.allclose(nominal.p_fwd_dbm(0) - nominal.p_back_dbm(0),
                       cold.p_fwd_dbm(0) - cold.p_back_dbm(0), atol=1e-9)
    # 键合线输入端相位变了（驻波位置移动），而负载面（11）本身 Γ 不变
    assert not np.allclose(nominal.gamma_in[:, 10], cold.gamma_in[:, 10])
    assert np.allclose(nominal.gamma_in[:, 11], cold.gamma_in[:, 11], rtol=1e-9)
    # 比特面（11）的向前波幅变大：L-C 更接近串联谐振
    i = int(np.argmin(np.abs(freq.f - 7e9)))
    assert cold.a_pow[i, 11] > nominal.a_pow[i, 11] * 1.5


def test_calibration_and_thru(cfg, freq):
    ch = build_readout_chain(freq, cfg)
    cal = readout_calibration(freq, cfg)
    w = ch.waves(0.0)
    # 用拟合前的设计真值做去嵌入：S21_chain / T_cal ≈ 样品 S21（差多次反射纹波 < 0.1 dB）
    s21_res_truth = ch.components[[c.kind for c in ch.components].index("resonator")].network.s[:, 1, 0]
    resid_db = s_db(w.s21) - s_db(cal.t_cal) - s_db(s21_res_truth)
    assert np.sqrt(np.mean(resid_db ** 2)) < 0.1
    assert np.allclose(cal.t_cal, cal.t_in * cal.t_out)
    assert abs(s_db(cal.t_in)[100] + 61.7) < 0.3


def test_amplifier_gain(freq):
    from qltwin.skrf_link import amplifier
    a = amplifier(freq, "amp", gain_db=40.0)
    assert s_db(a.s[0, 1, 0]) == pytest.approx(40.0, abs=1e-9)
    assert s_db(a.s[0, 0, 1]) == pytest.approx(-45.0, abs=1e-9)


def test_amplifier_compression_point_and_default_off(freq):
    from qltwin.skrf_link import amplifier, amplifier_compression_db
    # 默认关闭：不给新参数时与显式 None 逐位一致，S21 仍是小信号增益 40 dB
    off = amplifier(freq, "amp", gain_db=40.0)
    none = amplifier(freq, "amp", gain_db=40.0, p1db_dbm=None, input_power_dbm=None)
    assert np.array_equal(off.s, none.s)
    # 输出 1 dB 压缩点 10 dBm、小信号增益 40 dB → 输入压缩点 = 10 − 40 + 1 = −29 dBm
    a1 = amplifier(freq, "amp", gain_db=40.0, p1db_dbm=10.0, input_power_dbm=-29.0)
    assert s_db(a1.s[0, 1, 0]) == pytest.approx(39.0, abs=1e-9)
    assert amplifier_compression_db(40.0, -29.0, 10.0) == pytest.approx(1.0, abs=1e-9)
    # 远低于压缩点：压缩量可忽略，仍约 40 dB
    low = amplifier(freq, "amp", gain_db=40.0, p1db_dbm=10.0, input_power_dbm=-80.0)
    assert s_db(low.s[0, 1, 0]) == pytest.approx(40.0, abs=1e-3)
    # 深压缩：输出功率单调上升并趋于饱和（p1db + 6.87 dBm），不会超过它
    pins = [-20.0, -10.0, 0.0, 10.0]
    pouts = [p + s_db(amplifier(freq, "amp", gain_db=40.0, p1db_dbm=10.0,
                                input_power_dbm=p).s[0, 1, 0]) for p in pins]
    assert all(b > a for a, b in zip(pouts, pouts[1:]))
    assert all(p < 10.0 + 6.87 for p in pouts)
    assert pouts[-1] == pytest.approx(10.0 + 6.87, abs=0.02)
    # 参数必须成对给出
    with pytest.raises(ValueError):
        amplifier(freq, "amp", p1db_dbm=10.0)
    with pytest.raises(ValueError):
        amplifier(freq, "amp", input_power_dbm=-30.0)


def test_amplifier_compression_in_readout_chain(cfg, freq):
    from qltwin.config import apply_overrides
    from qltwin.skrf_link import amplifier, amplifier_compression_db
    base = build_readout_chain(freq, cfg).waves(0.0)
    # 默认配置里室温放大器（readout.output 最后一项）不改：整链 S21 与基线一致
    out_specs = cfg["chains"]["readout"]["output"]
    assert out_specs[-1]["name"] == "room_amp" and "p1db_dbm" not in out_specs[-1]
    # 给室温放大器加压缩参数（插损端已把大信号压到 0 dBm 附近，深压缩）
    patch = {"readout": {f"output.{len(out_specs) - 1}": {
        "p1db_dbm": 10.0, "input_power_dbm": 0.0}}}
    comp = build_readout_chain(freq, apply_overrides(cfg, patch)).waves(0.0)
    drop = amplifier_compression_db(30.0, 0.0, 10.0)
    assert drop > 1.0
    ratio = np.abs(comp.s21) / np.abs(base.s21)
    assert np.allclose(ratio, 10.0 ** (-drop / 20.0), rtol=1e-9)
