"""Fixed E5071C (A.09.60+) / 34461A program. This is not the mock power ramp."""
from __future__ import annotations

import math
import re
import time

import numpy as np

from .model import MODELS, ROLES, Stop, check_bias

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_ON = ("1", "+1", "ON")
_OFF = ("0", "+0", "OFF")


def numbers(text, count, role, name):
    cols = text.split(",")
    if len(cols) != count:
        raise Stop("length", ROLES[role], f"{name} 需要 {count} 个数值，收到 {len(cols)} 个",
                   "检查点数、数据格式与传输完整性。缺失的数据不能用于判定。")
    data = []
    for i, s in enumerate(cols):
        if len(s) > 48 or not _NUMBER.fullmatch(s.strip()) or abs(v := float(s)) >= 1e30:
            raise Stop("invalid", ROLES[role], f"{name} 第 {i+1} 个值无效或仪器过载",
                       "检查量程、接线和 ASCII 返回格式，确认没有过载标记。")
        data.append(v)
    return np.asarray(data)


def identify(exchange):
    result = {}
    for role, model in MODELS.items():
        raw = exchange(role, "*IDN?")
        parts = [p.strip() for p in raw.split(",")]
        if (len(parts) != 4 or parts[0].lower() not in ("agilent technologies", "keysight technologies")
                or parts[1].upper() != model or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", parts[2])
                or not re.fullmatch(r"[a-zA-Z0-9_.+ -]{1,64}", parts[3])):
            raise Stop("identity", ROLES[role], f"仪器身份与 {model} 不匹配或响应不完整",
                       "确认两个 IP 没有填反，并检查型号及序列号。")
        if role == "vna":
            revision = re.fullmatch(r"A\.(\d{1,2})\.(\d{1,2})(?:\.\d+)*", parts[3], re.I)
            if not revision or tuple(map(int, revision.groups())) < (9, 60):
                raise Stop("firmware", ROLES[role], "无法确认 E5071C 固件支持按编号读取迹线",
                           "当前驱动要求 A.09.60 或更高版本。")
        result[role] = {"manufacturer": parts[0], "model": model, "serial": parts[2], "firmware": parts[3]}
    return result


def _enum(reply):
    reply = reply.strip().upper()
    if len(reply) >= 2 and reply[0] in "\"'" and reply[-1] == reply[0]:
        return reply[1:-1]
    return reply


class Capture:
    def __init__(self, profile, mode, expected_ids, power_limit, exchange, step, result, clock=time.monotonic):
        self.p = profile
        self.fresh = mode != "snapshot"
        self.expected_ids = expected_ids
        self.power_limit = power_limit
        self.ask = exchange
        self.step = step
        self.result = result
        self.clock = clock
        self.t0 = clock()
        self.samples = result["samples"]

    def _require(self, role, query, allowed, hint):
        response = _enum(self.ask(role, query))
        if response not in allowed:
            raise Stop("setup", ROLES[role], f"{query} 返回 {response[:50]}，要求 {allowed[0]}", hint)
        return response

    def _one(self, role, query):
        return float(numbers(self.ask(role, query), 1, role, query)[0])

    def _errors(self, role):
        # Read one error at a time only in the explicitly authorized acquisition.
        msg = self.ask(role, ":SYST:ERR?")
        if not re.fullmatch(r"[+-]?0+\s*,\s*.+", msg):
            raise Stop("device_error", ROLES[role], f"仪器错误队列返回 {msg[:100]}",
                       "检查前面板错误和设置。程序不会自动清空错误队列或重试触发。")

    def _meter(self):
        hint = "将 34461A 设为直流电压，关闭相对值和比例换算，确认表笔接在偏置监测点。"
        self._require("dmm", ":SENS:FUNC?", ("VOLT", "VOLT:DC", "VOLTAGE:DC"), hint)
        self._require("dmm", ":SENS:VOLT:DC:NULL:STAT?", _OFF, hint)
        self._require("dmm", ":CALC:SCAL:STAT?", _OFF, hint)
        if self.fresh:
            self._require("dmm", ":TRIG:SOUR?", ("IMM", "IMMEDIATE"), "使用立即触发，单次触发采一个值。")
            for command in (":SAMP:COUN?", ":TRIG:COUN?"):
                if self._one("dmm", command) != 1:
                    raise Stop("meter_count", ROLES["dmm"], f"{command} 不是 1", "触发计数和采样数均须为 1。")
            self._errors("dmm")
        elif self._one("dmm", ":DATA:POIN?") != 1:
            raise Stop("cache", ROLES["dmm"], "缓存中没有且仅有一条电压读数",
                       "请在仪器上单独完成一次直流电压采样，保留一条读数。")

    def _read_bias(self, phase, count):
        for _ in range(count):
            # Bound the age from the start of the read. Network, meter integration
            # and the subsequent error queue check all consume the same budget.
            self.last_read_started = self.clock()
            value = self._one("dmm", ":READ?" if self.fresh else ":FETC?")
            self.samples.append({"phase": phase, "volts": value,
                                 "elapsed_ms": int((self.clock() - self.t0) * 1000)})
            if self.fresh:
                check_bias(self.p, self.samples)
        if self.fresh:
            self._errors("dmm")

    def _vna(self):
        require = lambda query, allowed, hint: self._require("vna", query, allowed, hint)
        require(":FORM:DATA?", ("ASC", "ASCII"), "传输格式应为 ASCII。")
        require(":SENS1:SWE:TYPE?", ("LIN", "LINEAR"), "仅支持通道 1 的线性扫频。")
        require(":SENS1:OFFS?", _OFF, "请核对频偏模式。当前程序仅支持收发同频的 S 参数。")
        if self._one("vna", ":SENS1:SWE:POIN?") != self.p.points:
            raise Stop("points", ROLES["vna"], "仪器点数与台架配置不符", "核对通道 1 线性扫频的点数。")
        if self._one("vna", ":CALC1:PAR:COUN?") != 2:
            raise Stop("trace_count", ROLES["vna"], "通道 1 需要恰好两条迹线", "在面板上只保留 S11 和 S21。")
        traces = [_enum(self.ask("vna", f":CALC1:PAR{i}:DEF?")) for i in (1, 2)]
        if sorted(traces) != ["S11", "S21"]:
            raise Stop("traces", ROLES["vna"], "未找到独立的 S11、S21 两条迹线",
                       "检查端口方向。S12 不能替代 S21。")
        correction = require(":SENS1:CORR:STAT?", _ON + _OFF, "核对仪器的误差校正状态。") in _ON
        power = self._one("vna", ":SOUR1:POW?")
        output = require(":OUTP?", _ON + _OFF, "请在仪器端核对 RF 输出状态。") in _ON
        self.result["settings"] = dict(traces=traces, correction=correction, source_dbm=power, rf_on=output)
        if self.fresh:
            if not correction:
                raise Stop("calibration", ROLES["vna"], "仪器校正开关未开启", "先确认两端口校准及参考面。")
            if not output:
                raise Stop("output", ROLES["vna"], "当前 RF 输出关闭", "本程序不会开启射频输出，请核对现场操作许可。")
            if not -150 <= power <= self.power_limit:
                raise Stop("power_limit", ROLES["vna"], f"源设定 {power:g} dBm 不在许可范围，上限 {self.power_limit:g} dBm",
                           "核对源设定和实际台架许可，程序不会调整功率。")
            require(":DISP:SPL?", ("D1",), "仅显示通道 1，关闭其他通道。")
            require(":TRIG:SCOP?", ("ACT", "ACTIVE"), "触发范围须为当前活动通道。")
            require(":TRIG:SOUR?", ("BUS",), "触发源须为 BUS，不接受内部连续扫频。")
            require(":INIT1:CONT?", _ON, "通道 1 须处于 BUS 等待触发状态。")
            require(":SENS1:AVER?", _OFF, "关闭平均，避免混入历史数据。")
            require(":SOUR1:POW:PORT:COUP?", _ON, "需要端口功率耦合。")
            require(":SOUR1:POW:SLOP:STAT?", _OFF, "请核实源功率斜率为关闭状态。")
        else:
            # A paused view is mandatory. Re-read both traces below to catch changes.
            require(":INIT1:CONT?", _OFF, "读取缓存前请在仪器上将通道 1 置于 Hold。")
        axis = numbers(self.ask("vna", ":SENS1:FREQ:DATA?"), self.p.points, "vna", "频率轴")
        target = np.linspace(self.p.start_mhz * 1e6, self.p.stop_mhz * 1e6, self.p.points)
        if not np.all(np.diff(axis) > 0) or not np.allclose(axis, target, rtol=2e-9, atol=0.01):
            raise Stop("frequency", ROLES["vna"], "频率轴与期望线性扫频范围不一致",
                       "检查起止频率、单位和扫频类型，不对缺失点插值。")
        if self.fresh:
            self._errors("vna")
        return self.result["settings"], axis

    def _traces(self, traces):
        curves = {}
        for i, name in enumerate(traces, 1):
            data = numbers(self.ask("vna", f":CALC1:TRAC{i}:DATA:SDAT?"), 2*self.p.points, "vna", name)
            curve = data[0::2] + 1j * data[1::2]
            if np.max(np.abs(curve)) > 1e6 or not np.any(curve):
                raise Stop("range", ROLES["vna"], f"{name} 全零或超出解析范围",
                           "核实输出状态、参考面和仪器数据有效性。")
            curves[name] = curve
        return curves

    def capture(self):
        self.step("identity", "核验两台仪器")
        ids = identify(self.ask)
        self.result["devices"] = ids
        if ids != self.expected_ids:
            raise Stop("changed_id", "连接", "核验后仪器身份发生变化", "核对设备和地址后重新识别。")
        self.step("setup", "检查电压档、扫频配置和数据格式")
        self._meter()
        settings, freq = self._vna()
        self.step("bias", "检查偏置" if self.fresh else "读取万用表缓存")
        self._read_bias("before" if self.fresh else "cache", 3 if self.fresh else 1)
        if self.fresh:
            # Re-read critical settings at the trigger boundary. Never issue OUTP or set power.
            check, check_freq = self._vna()
            age = self.clock() - self.last_read_started
            if settings != check or not np.array_equal(freq, check_freq) or not 0 <= age <= 3:
                raise Stop("stale", "触发前检查", "设置变化或偏置读数已过期", "确认台架独占并重新检查通信延迟。")
            self.step("sweep", "触发一次扫频并等待完成")
            self.result["trigger"] = "unknown"
            self.ask("vna", ":TRIG:SING")
            if self._one("vna", "*OPC?") != 1:
                raise Stop("completion", ROLES["vna"], "未收到扫描完成确认", "在面板上核实状态，禁止自动重试。")
            self._errors("vna")
            self.result["trigger"] = "confirmed"
            self.step("after", "复测直流偏置")
            self._meter()
            self._read_bias("after", 3)
        self.step("curves", "读取两条复数迹线并复核设置")
        curves = self._traces(settings["traces"])
        final, final_freq = self._vna()
        if final != settings or not np.array_equal(final_freq, freq):
            raise Stop("changed", ROLES["vna"], "采集期间设置或频率发生变化", "保证台架由单一操作员独占后重新采集。")
        if not self.fresh:
            again = self._traces(settings["traces"])
            if any(not np.array_equal(curves[k], again[k]) for k in curves):
                raise Stop("unstable", ROLES["vna"], "缓存迹线正在更新", "冻结通道后重新读取。")
        return freq, curves["S11"], curves["S21"]
