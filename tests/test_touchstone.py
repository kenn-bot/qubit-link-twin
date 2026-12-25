"""R1-B：本地 .s2p 解析、方向性、单位换算与谐振拟合入口的单元测试。

全部文件由 tmp_path 内的合成夹具生成，不下载、不读取实测文件；合成夹具不计实测。
"""
from __future__ import annotations

import numpy as np
import pytest

from qltwin.resonator_fit import resonator_model
from qltwin.touchstone import TouchstoneError, analyze_touchstone, read_touchstone

_UNIT_FACTOR = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}
# Touchstone .s2p 每行标准列顺序：S11, S21, S12, S22
_ORDER = ((0, 0), (1, 0), (0, 1), (1, 1))


def _pair(value: complex, fmt: str) -> tuple[float, float]:
    if fmt == "ri":
        return float(value.real), float(value.imag)
    if fmt == "db":
        return float(20.0 * np.log10(max(abs(value), 1e-300))), float(np.degrees(np.angle(value)))
    return float(np.abs(value)), float(np.degrees(np.angle(value)))


def _write_s2p(
    path,
    freq_hz: np.ndarray,
    s: np.ndarray,
    *,
    unit: str = "GHz",
    fmt: str = "ma",
    option: str | None = None,
) -> None:
    """写原始 Touchstone 文本（列顺序显式写死，不依赖 scikit-rf 的写文件逻辑）。"""
    factor = _UNIT_FACTOR[unit]
    lines = [option or f"# {unit} S {fmt.upper()} R 50", "! synthetic fixture, not measured data"]
    for k, f in enumerate(freq_hz):
        fields: list[str] = [f"{f / factor:.12e}"]
        for i, j in _ORDER:
            fields.extend(f"{v:.12e}" for v in _pair(s[k, i, j], fmt))
        lines.append(" ".join(fields))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _asymmetric_network(freq_hz: np.ndarray) -> np.ndarray:
    """构造 S21 != S12 且带复相位的 2 端口数据（非互易，便于查颠倒）。"""
    n = len(freq_hz)
    s = np.zeros((n, 2, 2), dtype=complex)
    s[:, 0, 0] = 0.30 * np.exp(1j * np.linspace(0.2, 0.6, n))
    s[:, 1, 0] = 0.80 * np.exp(1j * np.deg2rad(37.0))       # S21
    s[:, 0, 1] = 0.15 * np.exp(1j * np.deg2rad(-120.0))     # S12
    s[:, 1, 1] = 0.25 * np.exp(1j * np.deg2rad(-50.0))
    return s


def test_s21_not_swapped_with_s12_and_ghz_to_hz(tmp_path):
    f_hz = np.array([6.9e9, 7.0e9, 7.1e9])
    s = _asymmetric_network(f_hz)
    path = tmp_path / "asym_ghz.s2p"
    _write_s2p(path, f_hz, s, unit="GHz", fmt="ma")

    data = read_touchstone(path)
    assert data.frequency_unit == "ghz"
    assert data.data_format == "ma"
    assert data.z0_ohm == pytest.approx(50.0)
    assert np.allclose(data.freq_hz, f_hz, rtol=0, atol=1e-3)
    assert np.allclose(data.s21, s[:, 1, 0], rtol=0, atol=1e-9)
    assert np.allclose(data.s12, s[:, 0, 1], rtol=0, atol=1e-9)
    assert np.allclose(data.s11, s[:, 0, 0], rtol=0, atol=1e-9)
    assert np.allclose(data.s22, s[:, 1, 1], rtol=0, atol=1e-9)
    assert float(np.angle(data.s21[0], deg=True)) == pytest.approx(37.0, abs=1e-8)
    assert not np.allclose(data.s21, data.s12)


def test_mhz_unit_and_ri_complex_phase(tmp_path):
    f_hz = np.array([6.9e9, 7.0e9, 7.1e9])
    s = _asymmetric_network(f_hz)
    path = tmp_path / "asym_mhz_ri.s2p"
    _write_s2p(path, f_hz, s, unit="MHz", fmt="ri")

    data = read_touchstone(path)
    assert data.frequency_unit == "mhz"
    assert np.allclose(data.freq_hz, f_hz, rtol=0, atol=1e-3)
    assert np.allclose(data.s21, s[:, 1, 0], rtol=0, atol=1e-9)
    assert np.allclose(data.s12, s[:, 0, 1], rtol=0, atol=1e-9)


def test_analyze_synthetic_resonator_frequency_error_within_one_bin(tmp_path):
    # 801 点、6.6–7.4 GHz → 频点间隔 1 MHz
    f_hz = np.linspace(6.6e9, 7.4e9, 801)
    df_hz = float(f_hz[1] - f_hz[0])
    truth = dict(fr_hz=7.013e9, qi=45000.0, qc=2200.0)
    s21 = resonator_model(
        f_hz, gain=0.85, phase0_rad=0.35, delay_ns=18.0,
        gain_slope_db_per_ghz=1.2, f_ref_hz=7.0e9, **truth,
    )
    s = np.zeros((len(f_hz), 2, 2), dtype=complex)
    s[:, 1, 0] = s21
    s[:, 0, 1] = 0.12 * np.exp(1j * np.linspace(0.1, -0.7, len(f_hz)))  # 反向与前向不同
    s[:, 0, 0] = 0.05 * np.exp(1j * 0.3)
    s[:, 1, 1] = 0.04 * np.exp(1j * -0.2)
    path = tmp_path / "resonator.s2p"
    _write_s2p(path, f_hz, s, unit="GHz", fmt="ma")

    # 读与拟合分开：先验证读出的 Hz 频率与复 S21
    data = read_touchstone(path)
    assert len(data) == 801
    assert np.allclose(data.freq_hz, f_hz, rtol=0, atol=1e-2)
    assert np.allclose(data.s21, s21, rtol=0, atol=1e-6)
    assert np.allclose(data.s12, s[:, 0, 1], rtol=0, atol=1e-6)

    fit = analyze_touchstone(path)
    assert fit.success and fit.converged
    assert abs(fit.fr_hz - truth["fr_hz"]) <= df_hz
    assert fit.fr_hz == pytest.approx(truth["fr_hz"], abs=df_hz)
    assert fit.qi == pytest.approx(truth["qi"], rel=0.03)
    assert fit.qc == pytest.approx(truth["qc"], rel=0.03)
    assert fit.fit_rms_db < 0.01
    assert fit.kappa_hz == pytest.approx(fit.fr_hz / fit.ql, rel=1e-12)

    # f_center_guess 透传给 fit_resonator
    fit_guess = analyze_touchstone(path, f_center_guess=truth["fr_hz"])
    assert abs(fit_guess.fr_hz - fit.fr_hz) < 1e3


@pytest.mark.parametrize("suffix", [".s1p", ".s3p"])
def test_rejects_wrong_port_count(tmp_path, suffix):
    f_hz = np.array([6.9e9, 7.0e9])
    s = np.zeros((2, 2, 2), dtype=complex)
    path = tmp_path / f"wrong{suffix}"
    if suffix == ".s1p":
        path.write_text("# GHz S MA R 50\n6.9 0.5 30.0\n7.0 0.5 30.0\n", encoding="utf-8")
    else:
        _write_s2p(path, f_hz, s)
    with pytest.raises(TouchstoneError, match="错端口"):
        read_touchstone(path)


@pytest.mark.parametrize(
    "content",
    [
        "this is not a touchstone file\n",
        "# GHz Y MA R 50\n7.0 0.5 30.0 0.2 -45.0 0.1 10.0 0.3 60.0\n",
        "# GHz S MA R 50\n7.0 0.5 30.0 0.2 -45.0 0.1 10.0\n",
        "# GHz S MA R 50\n7.0 0.5 nan 0.2 -45.0 0.1 10.0 0.3 60.0\n"
        "7.1 0.5 30.0 0.2 -45.0 0.1 10.0 0.3 60.0\n",
        "# GHz S MA R 50\n7.0 inf 30.0 0.2 -45.0 0.1 10.0 0.3 60.0\n"
        "7.1 0.5 30.0 0.2 -45.0 0.1 10.0 0.3 60.0\n",
    ],
)
def test_rejects_invalid_or_nonfinite_data(tmp_path, content):
    path = tmp_path / "bad.s2p"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(TouchstoneError, match="无效数据|非有限值"):
        read_touchstone(path)


@pytest.mark.parametrize(
    "freq_ghz",
    [
        [7.1, 7.0],          # 递减
        [7.0, 7.0],          # 重复
        [7.0, 7.2, 7.1],     # 先增后减（scikit-rf 会静默丢点）
    ],
)
def test_rejects_non_increasing_frequency(tmp_path, freq_ghz):
    f_hz = np.asarray(freq_ghz, dtype=float) * 1e9
    s = _asymmetric_network(f_hz)
    path = tmp_path / "nonmono.s2p"
    _write_s2p(path, f_hz, s, unit="GHz", fmt="ma")
    with pytest.raises(TouchstoneError, match="非递增频率"):
        read_touchstone(path)


def test_analyze_rejects_too_few_points_and_missing_file(tmp_path):
    f_hz = np.array([6.9e9, 7.0e9])
    path = tmp_path / "short.s2p"
    _write_s2p(path, f_hz, _asymmetric_network(f_hz))
    assert len(read_touchstone(path)) == 2
    with pytest.raises(TouchstoneError, match="至少需要 16 个频点"):
        analyze_touchstone(path)
    with pytest.raises(TouchstoneError, match="文件不存在"):
        read_touchstone(tmp_path / "missing.s2p")


def test_db_format_mhz_unit_and_complex_phase(tmp_path):
    f_hz = np.array([6.9e9, 7.0e9, 7.1e9])
    s = np.zeros((3, 2, 2), dtype=complex)
    s[:, 1, 0] = 10.0 ** (-6.0206 / 20.0) * np.exp(1j * np.deg2rad(37.0))
    s[:, 0, 1] = 10.0 ** (-20.0 / 20.0) * np.exp(1j * np.deg2rad(-120.0))
    s[:, 0, 0] = 10.0 ** (-12.0 / 20.0) * np.exp(1j * np.deg2rad(15.0))
    s[:, 1, 1] = 10.0 ** (-14.0 / 20.0) * np.exp(1j * np.deg2rad(-30.0))
    path = tmp_path / "normal_db.s2p"
    _write_s2p(path, f_hz, s, unit="MHz", fmt="db")

    data = read_touchstone(path)
    assert data.frequency_unit == "mhz" and data.data_format == "db"
    assert data.z0_ohm == pytest.approx(50.0)
    assert np.allclose(data.freq_hz, f_hz, rtol=0, atol=1e-3)
    assert np.allclose(data.s21, s[:, 1, 0], rtol=0, atol=1e-6)
    assert np.allclose(data.s12, s[:, 0, 1], rtol=0, atol=1e-6)
    assert float(np.angle(data.s21[0], deg=True)) == pytest.approx(37.0, abs=1e-6)
    assert float(20.0 * np.log10(abs(data.s21[0]))) == pytest.approx(-6.0206, abs=1e-6)
    assert not np.allclose(data.s21, data.s12)


def test_accepts_two_per_port_reference_impedances(tmp_path):
    f_hz = np.array([6.9e9, 7.0e9, 7.1e9])
    s = _asymmetric_network(f_hz)
    path = tmp_path / "two_r.s2p"
    _write_s2p(path, f_hz, s, unit="MHz", fmt="db", option="# MHz S DB R 50 75")
    data = read_touchstone(path)
    assert data.z0_ohm == pytest.approx(50.0)
    assert np.allclose(data.s21, s[:, 1, 0], rtol=0, atol=1e-6)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize(
    "header,bad_row",
    [
        ("# MHz S DB R 50", "7000 0.0 0.0 -Inf 90.0 -20.0 -10.0 0.0 0.0"),
        ("# MHz S DB R 50", "7000 0.0 0.0 -6.0 Inf -20.0 -10.0 0.0 0.0"),
        ("# MHz S DB R 50", "7000 0.0 0.0 10000 90.0 -20.0 -10.0 0.0 0.0"),
        ("# MHz S MA R 50", "7000 0.3 10.0 nan 37.0 0.1 -10.0 0.2 20.0"),
        ("# MHz S MA R 50", "7000 0.3 10.0 -0.5 37.0 0.1 -10.0 0.2 20.0"),
        ("# MHz S RI R 50", "7000 0.3 0.0 0.2 -45.0 0.1 -10.0 0.2 inf"),
        ("# MHz S DB R 50", "nan 0.0 0.0 -6.0 37.0 -20.0 -10.0 0.0 0.0"),
    ],
)
def test_rejects_nonfinite_or_invalid_raw_s_columns(tmp_path, header, bad_row):
    """回归：-Inf dB 会被 scikit-rf 静默换算成 0，必须在原始列层拒绝。"""
    path = tmp_path / "raw_bad.s2p"
    good_row = "7100 0.0 0.0 -6.0206 37.0 -20.0 -10.0 0.0 0.0"
    path.write_text(f"{header}\n{bad_row}\n{good_row}\n", encoding="utf-8")
    with pytest.raises(TouchstoneError, match="非有限值|MA 格式的幅值列必须非负"):
        read_touchstone(path)


@pytest.mark.parametrize(
    "r_token", ["nan", "inf", "-inf", "0", "-50", "50+10j", "50 nan", "nan 50"]
)
def test_rejects_invalid_reference_impedance(tmp_path, r_token):
    """回归：头部 R nan 不能返回 z0_ohm=nan。"""
    path = tmp_path / "bad_r.s2p"
    path.write_text(
        f"# MHz S DB R {r_token}\n"
        "7000 0.0 0.0 -6.0206 37.0 -20.0 -10.0 0.0 0.0\n"
        "7100 0.0 0.0 -6.0206 37.0 -20.0 -10.0 0.0 0.0\n",
        encoding="utf-8",
    )
    with pytest.raises(TouchstoneError, match="参考阻抗"):
        read_touchstone(path)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize(
    "unit,first_freq,overflow_freq",
    [("GHz", "6", "1e305"), ("MHz", "6000", "1e305")],
)
def test_rejects_frequency_overflow_after_unit_conversion(tmp_path, unit, first_freq, overflow_freq):
    """回归：原始频率有限，但乘以单位系数换算成 Hz 后溢出为 inf。"""
    path = tmp_path / "freq_overflow.s2p"
    path.write_text(
        f"# {unit} S DB R 50\n"
        f"{first_freq} -20 0 -6 90 -30 0 -20 0\n"
        f"{overflow_freq} -20 0 -6 90 -30 0 -20 0\n",
        encoding="utf-8",
    )
    with pytest.raises(TouchstoneError, match="非有限值.*溢出"):
        read_touchstone(path)
