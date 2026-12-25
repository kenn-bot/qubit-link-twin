"""定频读出线性稳态解析模型的单元测试（解析对照，合成参数，非实测数据）。"""
from __future__ import annotations

import math

import pytest

from qltwin.config import load_config
from qltwin.fixed_readout import drive_amplitude_mhz, fixed_readout_states
from qltwin.qubit_sim import dispersive_shift_ghz, pointer_states


@pytest.fixture(scope="module")
def default_example():
    """仓库默认示例：f_p = f_c = 7000 MHz，χ/2π ≈ −0.545 MHz，κ/2π = 2.94 MHz，n̄ = 8。"""
    cfg = load_config()
    q = cfg["qubit"]
    ro = q["readout"]
    chi = dispersive_shift_ghz(q["f01_ghz"], 7.0, q["alpha_ghz"], ro["g_mhz"] * 1e-3) * 1e3
    return {"chi": chi, "kappa": float(ro["kappa_mhz"]), "nbar": float(ro["nbar_demo"])}


def test_zero_detuning_matches_pointer_states(default_example):
    """零失谐（探测=腔频）的复振幅与现有 pointer_states 主方程稳态解一致。"""
    chi, kappa, nbar = default_example["chi"], default_example["kappa"], default_example["nbar"]
    r = fixed_readout_states(7000.0, 7000.0, chi, kappa, nbar)
    ag_q, ae_q = pointer_states(chi, kappa, nbar)

    assert r.alpha_g == pytest.approx(ag_q, abs=1e-9)
    assert r.alpha_e == pytest.approx(ae_q, abs=1e-9)
    assert r.separation == pytest.approx(abs(ag_q - ae_q), rel=1e-9)
    assert r.separation == pytest.approx(
        2.0 * math.sqrt(nbar) * abs(chi) / math.hypot(kappa / 2.0, chi), rel=1e-12
    )
    assert r.drive_mhz == pytest.approx(drive_amplitude_mhz(chi, kappa, nbar), rel=1e-14)
    assert r.detuning_g_mhz == pytest.approx(-chi)
    assert r.detuning_e_mhz == pytest.approx(chi)

    # χ 取正号时同样对照 pointer_states，验证两态符号约定没有写反
    r_pos = fixed_readout_states(7000.0, 7000.0, -chi, kappa, nbar)
    ag_p, ae_p = pointer_states(-chi, kappa, nbar)
    assert r_pos.alpha_g == pytest.approx(ag_p, abs=1e-9)
    assert r_pos.alpha_e == pytest.approx(ae_p, abs=1e-9)


def test_detuning_sign_convention(default_example):
    """Δ = 腔频 − 探测频率，两态为 Δ − χ（|g⟩）与 Δ + χ（|e⟩）。"""
    chi, kappa, nbar = default_example["chi"], default_example["kappa"], default_example["nbar"]
    # 令腔频 = 7000 + χ → |g⟩ 恰好共振（Δ_g = 0），|e⟩ 失谐 2χ
    r = fixed_readout_states(7000.0, 7000.0 + chi, chi, kappa, nbar)
    assert r.detuning_mhz == pytest.approx(chi)
    assert r.detuning_g_mhz == pytest.approx(0.0, abs=1e-12)
    assert r.detuning_e_mhz == pytest.approx(2.0 * chi)
    assert r.alpha_g == pytest.approx(-1j * r.drive_mhz / (kappa / 2.0), abs=1e-12)
    assert r.alpha_e == pytest.approx(-1j * r.drive_mhz / (kappa / 2.0 + 2j * chi), abs=1e-12)


def test_fixed_drive_no_per_detuning_renormalization(default_example):
    """扫腔频时驱动幅度固定，不做逐点归一，腔内光子数按洛伦兹线型衰减。"""
    chi, kappa, nbar = default_example["chi"], default_example["kappa"], default_example["nbar"]
    offsets = (-12.0, -3.0, 0.0, 3.0, 12.0)
    results = [fixed_readout_states(7000.0, 7000.0 + d, chi, kappa, nbar) for d in offsets]
    eps = results[0].drive_mhz

    assert eps == pytest.approx(math.sqrt(nbar) * math.hypot(kappa / 2.0, chi), rel=1e-14)
    for r in results:
        assert r.drive_mhz == pytest.approx(eps, rel=1e-15)
        assert r.alpha_g == pytest.approx(-1j * eps / (kappa / 2.0 + 1j * r.detuning_g_mhz), abs=1e-12)
        assert r.alpha_e == pytest.approx(-1j * eps / (kappa / 2.0 + 1j * r.detuning_e_mhz), abs=1e-12)

    # 若逐点重新归一，|α_g|² 会恒定；固定驱动下应随 |Δ0| 增大而下降
    by_offset = dict(zip(offsets, results))
    n0 = abs(by_offset[0.0].alpha_g) ** 2
    n3 = abs(by_offset[3.0].alpha_g) ** 2
    n12 = abs(by_offset[12.0].alpha_g) ** 2
    assert n0 > n3 > n12 > 0.0


def test_cavity_offset_pm12_symmetric_and_reduced(default_example):
    """固定 7000 MHz 探测、腔偏移 ±12 MHz：距离对称，且在默认示例下明显下降。"""
    chi, kappa, nbar = default_example["chi"], default_example["kappa"], default_example["nbar"]
    base = fixed_readout_states(7000.0, 7000.0, chi, kappa, nbar)
    plus = fixed_readout_states(7000.0, 7012.0, chi, kappa, nbar)
    minus = fixed_readout_states(7000.0, 6988.0, chi, kappa, nbar)

    assert plus.separation == pytest.approx(minus.separation, rel=1e-12)
    assert plus.separation < base.separation
    assert plus.separation < 0.1 * base.separation     # 默认参数约 0.033 vs 1.968
    assert base.separation == pytest.approx(1.967911, rel=1e-5)
    assert plus.separation == pytest.approx(0.0331657, rel=1e-4)

    # 探测频率偏置 ±12 MHz（腔频固定 7000）也给出同一对称结果
    probe_plus = fixed_readout_states(7012.0, 7000.0, chi, kappa, nbar)
    probe_minus = fixed_readout_states(6988.0, 7000.0, chi, kappa, nbar)
    assert probe_plus.separation == pytest.approx(probe_minus.separation, rel=1e-12)
    assert probe_plus.separation == pytest.approx(plus.separation, rel=1e-12)


def test_zero_photons(default_example):
    """零光子：驱动为 0，两态振幅和距离均为 0。"""
    chi, kappa = default_example["chi"], default_example["kappa"]
    r = fixed_readout_states(7000.0, 7000.0, chi, kappa, 0.0)
    assert r.drive_mhz == 0.0
    assert r.alpha_g == 0j and r.alpha_e == 0j
    assert r.separation == 0.0


def test_zero_chi_gives_zero_separation(default_example):
    """χ = 0 时两态无频移，指针态重合。"""
    kappa, nbar = default_example["kappa"], default_example["nbar"]
    r = fixed_readout_states(7000.0, 7000.0, 0.0, kappa, nbar)
    assert r.drive_mhz == pytest.approx(math.sqrt(nbar) * kappa / 2.0)
    assert r.separation == pytest.approx(0.0, abs=1e-14)


@pytest.mark.parametrize(
    "args",
    [
        (7000.0, 7000.0, 0.5, 0.0, 8.0),                  # 非法线宽：零
        (7000.0, 7000.0, 0.5, -2.94, 8.0),                # 非法线宽：负
        (7000.0, 7000.0, 0.5, 2.94, -1.0),                # 负光子数
        (float("nan"), 7000.0, 0.5, 2.94, 8.0),           # 非有限探测频率
        (7000.0, float("inf"), 0.5, 2.94, 8.0),           # 非有限腔频
        (7000.0, 7000.0, float("-inf"), 2.94, 8.0),       # 非有限 χ
        (7000.0, 7000.0, 0.5, float("nan"), 8.0),         # 非有限 κ
        (7000.0, 7000.0, 0.5, 2.94, float("inf")),        # 非有限 nbar
        (7000.0, 7000.0, 0.5, 2.94, "abc"),               # 非数值
    ],
)
def test_rejects_invalid_inputs(args):
    """非法线宽、负光子数、非有限/非数值输入必须报明确错误。"""
    with pytest.raises(ValueError):
        fixed_readout_states(*args)


@pytest.mark.parametrize("chi,kappa,nbar", [(0.5, 0.0, 8.0), (0.5, 2.94, -1.0), (0.5, float("nan"), 8.0)])
def test_drive_amplitude_validates_inputs(chi, kappa, nbar):
    with pytest.raises(ValueError):
        drive_amplitude_mhz(chi, kappa, nbar)


def test_separation_is_not_fidelity(default_example):
    """距离是 √光子数单位的态间距，可大于 1，不能当作实测保真度。"""
    chi, kappa = default_example["chi"], default_example["kappa"]
    r = fixed_readout_states(7000.0, 7000.0, chi, kappa, 16.0)
    assert r.separation > 1.0
    assert not hasattr(r, "fidelity") and not hasattr(r, "fidelity_mc")
