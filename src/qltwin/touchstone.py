"""本地 2 端口 Touchstone (.s2p) 文件读取与读出谐振腔拟合入口（纯离线，不接仪器）。

约定
----
* 仅处理 2 端口 S 参数 Touchstone 文件（``.s2p``），用 scikit-rf 读取；
* 频率统一返回 **Hz**（scikit-rf 按文件头的 Hz/kHz/MHz/GHz 换算），与
  :func:`qltwin.resonator_fit.fit_resonator` 的输入单位一致；
* ``S21`` 是端口 1 入射、端口 2 输出的复传输系数（``network.s[:, 1, 0]``），
  与 ``S12``（``network.s[:, 0, 1]``）严格区分，不转置、不做互易对称化；
* 文件读取（:func:`read_touchstone`）与拟合（:func:`analyze_touchstone`）分开：
  前者只做 I/O 与合法性校验，后者才调用现有 ``fit_resonator``；
* 所有异常都是 :class:`TouchstoneError`（``ValueError`` 子类），消息给出明确原因。

支持的单行格式
--------------
* 文件头：``# <freq_unit> S <format> R <z0>``（允许 ``!`` 注释和空行）；
  ``freq_unit`` ∈ {Hz, kHz, MHz, GHz}，``format`` ∈ {MA, RI, DB}，
  ``R`` 为 1 个或每端口 1 个（2 个）正有限实数参考阻抗。
* 数据行：**每个频点严格占一行、共 9 个数值列**，列顺序为
  ``f  S11  S21  S12  S22``，其中每个 S 分量占 2 列：
  ``MA`` = (幅度 ≥ 0, 相位/度)、``RI`` = (实部, 虚部)、``DB`` = (dB 幅度, 相位/度)。
  所有 9 列逐列解析并校验有限性，单位换算后的 Hz 频率也须有限（挡住 ``1e305 GHz``
  溢出成 ``inf``），再与 scikit-rf 的复数 S 矩阵逐点比对，避免 ``-Inf dB`` 等被静默换算成 0。
* 频率轴必须为正且严格递增；``analyze_touchstone`` 另要求至少 16 个频点。

局限
----
* 仅支持 ``.s2p`` / S 参数 / MA、RI、DB；不支持 ``.s1p``/``.s3p``、Y/Z/H/G 参数、
  THz、多频点续行、Touchstone 2.0 混合模式端口定义，也不做校准或去嵌入。
* 不下载、不内置实测数据；单元测试夹具均为合成数据，实测精度与噪声鲁棒性待另验。

最小用例::

    from qltwin.touchstone import read_touchstone, analyze_touchstone

    data = read_touchstone("meas.s2p")       # data.freq_hz (Hz), data.s21 (复数)
    fit = analyze_touchstone("meas.s2p")     # 调用 fit_resonator(data.freq_hz, data.s21)

数据来源说明：本模块不下载、不生成实测数据；单元测试中的 .s2p 均为合成夹具，
只验证解析/拟合链路，不代表任何 VNA 实测结果。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import skrf as rf
from skrf.io.touchstone import Touchstone

from qltwin.resonator_fit import ResonatorFit, fit_resonator

__all__ = ["TouchstoneError", "TouchstoneData", "read_touchstone", "analyze_touchstone"]

_UNIT_TO_HZ = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
_FIELDS_PER_PAIR = 2  # Touchstone 的 ma / ri / db 每个 S 分量都是两个实数
# .s2p 每行的 4 个 S 分量顺序：S11, S21, S12, S22（不是按矩阵行序）
_S_ORDER = ((0, 0), (1, 0), (0, 1), (1, 1))
_COLUMN_NAMES = (
    "频率", "S11-列1", "S11-列2", "S21-列1", "S21-列2",
    "S12-列1", "S12-列2", "S22-列1", "S22-列2",
)


class TouchstoneError(ValueError):
    """Touchstone 文件缺失、格式不合法或数据无效；消息给出明确原因。"""


@dataclass(frozen=True)
class TouchstoneData:
    """读出的 2 端口 S 参数（频率 Hz，S 为复数；各数组长度 = 频点数）。"""

    path: str
    freq_hz: np.ndarray
    s21: np.ndarray
    s12: np.ndarray
    s11: np.ndarray
    s22: np.ndarray
    frequency_unit: str          # 文件头声明的单位（hz/khz/mhz/ghz）
    data_format: str             # 文件头声明的数据格式（ma/ri/db）
    z0_ohm: float

    def __len__(self) -> int:
        return int(len(self.freq_hz))


def _check_suffix(path: Path) -> None:
    m = re.fullmatch(r"\.s(\d+)p", path.suffix.lower())
    if m is None:
        raise TouchstoneError(
            f"无效数据: 不是 Touchstone 文件（需要 .s2p），实际为 {path.name}"
        )
    nports = int(m.group(1))
    if nports != 2:
        raise TouchstoneError(
            f"错端口: 仅支持 2 端口 .s2p 文件，{path.name} 声明为 {nports} 端口"
        )


def _raw_rows(path: Path, unit_to_hz: float, fmt: str) -> tuple[np.ndarray, list[int]]:
    """逐行逐列解析原始数值（9 列），并返回换算后的频率+原始列、物理行号。

    scikit-rf 会把 ``-Inf dB`` 静默换算成 0、把非递增频点静默丢弃，
    因此必须在原始文本层核对每一列的有限性与列数。
    """
    expected_cols = 1 + 2 * 2 * _FIELDS_PER_PAIR
    rows: list[list[float]] = []
    line_numbers: list[int] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("!", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        toks = line.split()
        if len(toks) != expected_cols:
            raise TouchstoneError(
                f"无效数据: 第 {lineno} 行有 {len(toks)} 列，2 端口 {fmt.upper()} 格式应为 {expected_cols} 列"
            )
        values: list[float] = []
        for col, tok in enumerate(toks):
            try:
                val = float(tok)
            except ValueError as exc:
                raise TouchstoneError(
                    f"无效数据: 第 {lineno} 行第 {col + 1} 列（{_COLUMN_NAMES[col]}）无法解析: {tok!r}"
                ) from exc
            if not np.isfinite(val):
                raise TouchstoneError(
                    f"非有限值: 第 {lineno} 行第 {col + 1} 列（{_COLUMN_NAMES[col]}）为 {tok}"
                )
            values.append(val)
        freq_converted = values[0] * unit_to_hz
        if not np.isfinite(freq_converted):
            raise TouchstoneError(
                f"非有限值: 第 {lineno} 行第 1 列（频率）{toks[0]} 乘以单位系数 "
                f"{unit_to_hz:g} 后溢出（Hz 超出 float64 范围）"
            )
        values[0] = freq_converted
        rows.append(values)
        line_numbers.append(lineno)
    return np.asarray(rows, dtype=float).reshape(len(rows), expected_cols), line_numbers


def _columns_to_s(raw_cols: np.ndarray, fmt: str) -> np.ndarray:
    """按 MA/RI/DB 约定把原始 8 个 S 数值列还原为 (n, 2, 2) 复 S 矩阵。"""
    pairs = raw_cols.reshape(len(raw_cols), 4, 2)
    a, b = pairs[..., 0], pairs[..., 1]
    if fmt == "ri":
        val = a + 1j * b
    elif fmt == "ma":
        if np.any(a < 0):
            raise TouchstoneError("无效数据: MA 格式的幅值列必须非负")
        val = a * np.exp(1j * np.deg2rad(b))
    else:  # db
        with np.errstate(over="ignore", invalid="ignore"):
            val = 10.0 ** (a / 20.0) * np.exp(1j * np.deg2rad(b))
    if not np.all(np.isfinite(val)):
        raise TouchstoneError("非有限值: 原始 S 列换算为复数后溢出（NaN/Inf）")
    out = np.zeros((len(raw_cols), 2, 2), dtype=complex)
    for k, (i, j) in enumerate(_S_ORDER):
        out[:, i, j] = val[:, k]
    return out


def _check_resistance(ts, net) -> float:
    """校验文件头 R 与 scikit-rf 的 Z0 均为正有限实数且一致。"""
    res = ts.resistance
    items = list(res) if isinstance(res, (list, tuple)) else [res]
    if not items or len(items) > 2:
        raise TouchstoneError(f"无效数据: 参考阻抗 R 个数 {len(items)} 与 2 端口不符")
    declared: list[float] = []
    for idx, item in enumerate(items, 1):
        try:
            z = complex(item)
        except (TypeError, ValueError) as exc:
            raise TouchstoneError(f"无效数据: 参考阻抗 R{idx} 无法解析: {item!r}") from exc
        if not (np.isfinite(z.real) and np.isfinite(z.imag)):
            raise TouchstoneError(f"无效数据: 参考阻抗 R{idx} 包含非有限值（NaN/Inf）")
        if z.real <= 0 or abs(z.imag) > 1e-9 * z.real:
            raise TouchstoneError(f"无效数据: 参考阻抗 R{idx} 必须为正实数，实际为 {z}")
        declared.append(float(z.real))

    z0 = np.asarray(net.z0, dtype=complex)
    if z0.size == 0 or not np.all(np.isfinite(z0)):
        raise TouchstoneError("无效数据: 参考阻抗 Z0 包含非有限值（NaN/Inf）")
    z0_real = np.real(z0)
    if np.any(z0_real <= 0) or np.any(np.abs(np.imag(z0)) > 1e-9 * z0_real):
        raise TouchstoneError("无效数据: 参考阻抗 Z0 必须为正实数")
    allowed = np.asarray(declared, dtype=float)
    if np.any(np.min(np.abs(z0_real[..., None] - allowed), axis=-1) > 1e-6 * allowed.max()):
        raise TouchstoneError("无效数据: scikit-rf 的 Z0 与文件头声明的 R 不一致")
    return float(z0_real.flat[0])


def read_touchstone(path: str | Path) -> TouchstoneData:
    """读取本地 .s2p 文件并返回 Hz 频率与复 S21（不拟合、不接仪器）。

    校验顺序：文件存在 → 端口数 → 文件头与参考阻抗 R → 原始 9 列逐列有限性与行列数
    → 频率为正/严格递增 → scikit-rf 解析 → 频率单位换算、原始 S 列与参考阻抗一致
    → 复 S 矩阵全部有限。
    """
    p = Path(path)
    if not p.is_file():
        raise TouchstoneError(f"文件不存在: {p}")
    _check_suffix(p)

    try:
        ts = Touchstone(str(p))
    except Exception as exc:
        raise TouchstoneError(f"无效数据: 无法解析 Touchstone 文件（文件头或数据行）: {exc}") from exc
    unit = str(ts.frequency_unit).lower()
    fmt = str(ts.format).lower()
    param = str(ts.parameter).lower()
    if param != "s":
        raise TouchstoneError(f"无效数据: 仅支持 S 参数文件，文件头声明为 {param.upper()} 参数")
    if unit not in _UNIT_TO_HZ:
        raise TouchstoneError(f"无效数据: 不支持的频率单位 {unit!r}（仅 Hz/kHz/MHz/GHz）")
    if fmt not in ("ma", "ri", "db"):
        raise TouchstoneError(f"无效数据: 不支持的数据格式 {fmt!r}（仅 MA/RI/DB）")

    raw, line_numbers = _raw_rows(p, _UNIT_TO_HZ[unit], fmt)
    raw_freq_hz = raw[:, 0]
    if len(raw_freq_hz) < 2:
        raise TouchstoneError("无效数据: 频点少于 2 个，无法构成频率轴")
    if np.any(raw_freq_hz <= 0):
        raise TouchstoneError("无效数据: 频率必须为正值")
    if np.any(np.diff(raw_freq_hz) <= 0):
        bad = int(np.argmax(np.diff(raw_freq_hz) <= 0)) + 1
        raise TouchstoneError(
            f"非递增频率: 第 {line_numbers[bad]} 行（第 {bad + 1} 个频点）不大于前一个频点"
            "（频率轴须严格递增）"
        )

    try:
        net = rf.Network(str(p))
    except Exception as exc:
        raise TouchstoneError(f"无效数据: scikit-rf 无法读取 {p.name}: {exc}") from exc
    if net.nports != 2:
        raise TouchstoneError(f"错端口: 仅支持 2 端口网络，{p.name} 实际为 {net.nports} 端口")

    freq_hz = np.asarray(net.frequency.f, dtype=float)
    if not np.all(np.isfinite(freq_hz)):
        raise TouchstoneError("非有限值: 换算后的频率包含 NaN 或 Inf")
    s = np.asarray(net.s, dtype=complex)
    if freq_hz.shape != raw_freq_hz.shape or not np.allclose(
        freq_hz, raw_freq_hz, rtol=1e-9, atol=1e-6
    ):
        raise TouchstoneError(
            f"无效数据: 频率单位换算或频点数不一致（文件头 {unit.upper()}，"
            f"文件 {len(raw_freq_hz)} 点 / scikit-rf {len(freq_hz)} 点）"
        )
    if s.shape != (len(freq_hz), 2, 2):
        raise TouchstoneError(f"无效数据: S 矩阵形状 {s.shape} 与 2 端口数据不符")
    s_from_raw = _columns_to_s(raw[:, 1:], fmt)
    if not np.allclose(s_from_raw, s, rtol=1e-6, atol=1e-12):
        raise TouchstoneError("无效数据: scikit-rf 解析结果与原始各列不一致（可能存在静默换算）")
    if not np.all(np.isfinite(s)):
        raise TouchstoneError("非有限值: S 参数包含 NaN 或 Inf")

    z0_ohm = _check_resistance(ts, net)
    return TouchstoneData(
        path=str(p),
        freq_hz=freq_hz.copy(),
        s21=s[:, 1, 0].copy(),
        s12=s[:, 0, 1].copy(),
        s11=s[:, 0, 0].copy(),
        s22=s[:, 1, 1].copy(),
        frequency_unit=unit,
        data_format=fmt,
        z0_ohm=z0_ohm,
    )


def analyze_touchstone(
    path: str | Path, *, f_center_guess: float | None = None
) -> ResonatorFit:
    """读取 .s2p 的复 S21 并调用现有 :func:`qltwin.resonator_fit.fit_resonator`。

    只分离了「文件读取」与「拟合」两步；``f_center_guess`` 直接透传给
    ``fit_resonator``（Hz）。返回与现有流程完全相同的 :class:`ResonatorFit`。
    """
    data = read_touchstone(path)
    if len(data.freq_hz) < 16:
        raise TouchstoneError(
            f"无效数据: 谐振拟合至少需要 16 个频点，实际 {len(data.freq_hz)} 个"
        )
    magnitude = np.abs(data.s21)
    if np.ptp(magnitude) <= 64 * np.finfo(float).eps * magnitude.max():
        raise TouchstoneError("S21 幅度平坦，无法辨识谐振陷波")
    try:
        fit = fit_resonator(data.freq_hz, data.s21, f_center_guess=f_center_guess)
    except ValueError as exc:
        raise TouchstoneError(f"拟合失败: {exc}") from exc
    if not fit.converged:
        raise TouchstoneError("谐振拟合未收敛")
    return fit
