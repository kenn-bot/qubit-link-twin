"""模拟台架专用指令表。不得将这些模板下发到实物。双仪器适配见 qltwin.station。"""
from __future__ import annotations

import numpy as np

#: 指令模板。``{...}`` 是格式化占位。
SCPI = {
    "idn": "*IDN?",
    "rst": "*RST",
    "opc": "*OPC?",
    "err": "SYST:ERR?",
    "set_freq": "SOUR:FREQ {hz:.6e}",
    "get_freq": "SOUR:FREQ?",
    "set_power": "SOUR:POW {dbm:.3f}",
    "get_power": "SOUR:POW?",
    "set_output": "OUTP {state}",
    "get_output": "OUTP?",
    "read_vswr": "CALC:MEAS:DATA? VSWR",
    "read_s21db": "CALC:MEAS:DATA? S21DB",
    "read_s21ph": "CALC:MEAS:DATA? S21PH",
    "sweep_start": "CALC:SWE:STAR {hz:.6e}",
    "sweep_stop": "CALC:SWE:STOP {hz:.6e}",
    "sweep_points": "CALC:SWE:NPTS {n:d}",
    "sweep_data": "CALC:SWE:DATA?",
    "interlock_trip": "OUTP:INT:TRIP",
    "interlock_status": "OUTP:INT:STAT?",
    "interlock_reset": "OUTP:INT:RESET",
}

INTERLOCK_STATUS_TRIPPED = "TRIPPED"
INTERLOCK_STATUS_NORMAL = "NORMAL"
ERR_INTERLOCK = -222          # "Data out of range" 语义：联锁锁存后拒绝改功率


def err_query() -> str:
    return SCPI["err"]


def parse_err(resp: str) -> tuple[int, str]:
    """解析 ``SYST:ERR?`` 的返回：``0,"No error"`` 或 ``-222,"..."``。"""
    resp = (resp or "").strip()
    if "," in resp:
        code_s, msg = resp.split(",", 1)
        msg = msg.strip().strip('"')
        try:
            return int(float(code_s)), msg
        except ValueError:
            return -1, resp
    try:
        return int(float(resp)), ""
    except ValueError:
        return -1, resp


def parse_float(resp: str) -> float:
    return float((resp or "").strip().split(",")[0])


def parse_sweep(resp: str) -> tuple[np.ndarray, np.ndarray]:
    """解析扫频返回：``f,s21db,s21phdeg;f,s21db,s21phdeg;...`` → (f_hz, s21 复数)。"""
    rows = [r for r in (resp or "").strip().split(";") if r.strip()]
    if not rows:
        raise ValueError("空扫频数据")
    data = np.array([[float(x) for x in r.split(",")] for r in rows], dtype=float)
    if data.ndim != 2 or data.shape[1] != 3:
        raise ValueError("扫频数据格式应为 f,s21db,s21ph")
    f = data[:, 0]
    s21 = 10.0 ** (data[:, 1] / 20.0) * np.exp(1j * np.deg2rad(data[:, 2]))
    return f, s21


def format_sweep(f_hz, s21: np.ndarray) -> str:
    """把扫频数据编码成 SCPI 返回字符串（mock 侧用）。"""
    db = 20.0 * np.log10(np.maximum(np.abs(s21), 1e-15))
    ph = np.rad2deg(np.angle(s21))
    return ";".join(f"{fi:.6e},{d:.5f},{p:.4f}" for fi, d, p in zip(f_hz, db, ph))
