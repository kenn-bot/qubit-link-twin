"""Deterministic two-device protocol fixtures. Never touch a socket or a VISA driver."""
from __future__ import annotations

import numpy as np

from .model import Stop

CASES = {
    "normal": "正常链路",
    "bias": "偏置超限",
    "drift": "扫频后偏置漂移",
    "reflection": "输入端失配",
    "loss": "传输损耗增加",
    "detuned": "谐振频率偏移",
    "mixed": "失配和失谐并存",
    "weak": "信号过弱",
    "dual": "双重谐振",
    "truncated": "数据不完整",
    "timeout": "扫频确认超时",
}
IDN = {
    "vna": "Keysight Technologies,E5071C,DEMO-VNA,A.11.02",
    "dmm": "Keysight Technologies,34461A,DEMO-DMM,A.03.03",
}


def _csv(values):
    return ",".join(f"{v:+.11E}" for v in values)


def _signals(p, case):
    f = np.linspace(p.start_mhz, p.stop_mhz, p.points) * 1e6
    span = np.ptp(f)
    fr = p.target_mhz * 1e6
    if case in ("detuned", "mixed"):
        fr += span * 0.12
    gamma = span * 0.03
    notch = 0.85 / (1 + 2j * (f-fr)/gamma)
    if case == "weak":
        notch *= 0.01
    gain = 10 ** (-(p.loss_db + (7 if case == "loss" else 0))/20)
    delay = min(22e-9, 0.1/(f[1]-f[0]))
    s21 = gain * np.exp(-2j*np.pi*f*delay) * (1 - notch)
    if case == "dual":
        s21 *= (1 - 0.75 / (1 + 2j*(f-fr-0.18*span)/gamma))
    rho = 0.36 if case in ("reflection", "mixed") else 0.045
    s11 = rho * np.exp(-1j*np.pi*f*delay) - 0.6 * notch
    rng = np.random.default_rng(816)
    for a, scale in ((s21, gain), (s11, 1)):
        a += scale * 0.001 * (rng.normal(size=f.size) + 1j*rng.normal(size=f.size))
    return f, s11, s21


class DemoPair:
    def __init__(self, profile, case):
        if case not in CASES:
            raise ValueError("未知演练场景")
        self.read_count = self.triggers = 0
        self.case = case
        self.profile = profile
        f, s11, s21 = _signals(profile, case)
        self.responses = {
            "dmm": {
                "*IDN?": IDN["dmm"], ":SENS:FUNC?": '"VOLT"', ":TRIG:SOUR?": "IMM",
                ":SENS:VOLT:DC:NULL:STAT?": "0", ":CALC:SCAL:STAT?": "0",
                ":TRIG:COUN?": "+1", ":SAMP:COUN?": "1", ":SYST:ERR?": '+0,"No error"',
                ":DATA:POIN?": "1", ":FETC?": f"{profile.bias_v:+.12E}",
            },
            "vna": {
                "*IDN?": IDN["vna"], ":FORM:DATA?": "ASC", ":SENS1:SWE:TYPE?": "LIN",
                ":SENS1:SWE:POIN?": str(profile.points), ":SENS1:OFFS?": "0", ":CALC1:PAR:COUN?": "2",
                ":CALC1:PAR1:DEF?": "S11", ":CALC1:PAR2:DEF?": "S21",
                ":SENS1:CORR:STAT?": "1", ":DISP:SPL?": "D1", ":INIT1:CONT?": "1",
                ":TRIG:SCOP?": "ACT", ":TRIG:SOUR?": "BUS", ":SENS1:AVER?": "0",
                ":SOUR1:POW:PORT:COUP?": "1", ":SOUR1:POW:SLOP:STAT?": "0",
                ":SOUR1:POW?": "-4.00000E+01", ":OUTP?": "1", "*OPC?": "1",
                ":SYST:ERR?": '0,"No error"', ":SENS1:FREQ:DATA?": _csv(f),
                ":CALC1:TRAC1:DATA:SDAT?": _csv(s11.view(float)),
                ":CALC1:TRAC2:DATA:SDAT?": _csv(s21.view(float)[:-1] if case == "truncated" else s21.view(float)),
            },
        }

    def exchange(self, role, command):
        if (role, command) == ("dmm", ":READ?"):
            p = self.profile
            self.read_count += 1
            offset = (self.read_count % 3 - 1) * 0.0002
            if self.case == "bias":
                offset += p.tolerance_mv * 0.0012
            if self.case == "drift" and self.triggers:
                offset += p.drift_mv * 0.0015
            return f"{p.bias_v + offset:+.12E}"
        if (role, command) == ("vna", ":TRIG:SING"):
            self.triggers += 1
            return ""
        if self.case == "timeout" and (role, command) == ("vna", "*OPC?"):
            raise Stop("link", "网络分析仪", "演练中扫频完成确认超时", "先核对仪器状态，不要重复触发。")
        return self.responses[role][command]
