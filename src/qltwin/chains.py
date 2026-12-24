"""把配置里的 JSON 规格变成 :class:`~qltwin.skrf_link.Chain` 对象。

配置驱动的好处：场景（健康 / 失谐 / 连接器劣化）只需要改几个字段，
不需要复制粘贴一套链路代码。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import skrf as rf

from .skrf_link import (
    Chain, Component, amplifier, attenuator, capacitive_load, circulator, connector, hanger_resonator,
    isolator, lossy_cable, matched_load, open_load, series_inductance, shunt_capacitance,
    thru,
)


def build_component(freq: rf.Frequency, spec: dict, cable_defaults: dict | None = None,
                    resonator_params: dict | None = None) -> Component:
    """按 spec["kind"] 造一个元件。"""
    cd = dict(cable_defaults or {})
    kind, name = spec["kind"], spec["name"]
    stage = spec.get("stage", "")

    if kind == "cable":
        net = lossy_cable(
            freq, name, spec["length_m"],
            loss_sqrt_db_per_m_per_sqrtghz=cd.get("loss_sqrt_db_per_m_per_sqrtghz", 0.25),
            loss_linear_db_per_m_per_ghz=cd.get("loss_linear_db_per_m_per_ghz", 0.02),
            eps_eff=cd.get("eps_eff", 2.05),
            z0=cd.get("z0", 50.0),
        )
    elif kind == "attenuator":
        net = attenuator(freq, name, spec["attenuation_db"], spec.get("vswr", 1.0), spec.get("mismatch_phase", 0.0))
    elif kind == "connector":
        net = connector(freq, name, spec.get("vswr", 1.0), spec.get("mismatch_phase", 0.0))
    elif kind == "mismatch_inductor":
        net = series_inductance(freq, name, spec["inductance_nh"] * 1e-9)
    elif kind == "mismatch_capacitor":
        net = shunt_capacitance(freq, name, spec["capacitance_ff"] * 1e-15)
    elif kind == "circulator":
        net = circulator(freq, name, spec.get("insertion_loss_db", 0.3), spec.get("isolation_db", 20.0))
    elif kind == "isolator":
        net = isolator(freq, name, spec.get("insertion_loss_db", 0.3), spec.get("isolation_db", 20.0))
    elif kind == "amplifier":
        net = amplifier(
            freq, name, spec.get("gain_db", 40.0), spec.get("noise_figure_db", 4.0),
            p1db_dbm=spec.get("p1db_dbm"), input_power_dbm=spec.get("input_power_dbm"),
        )
    elif kind == "resonator":
        rp = resonator_params or {}
        net = hanger_resonator(freq, name, rp["fr_hz"], rp["qi"], rp["qc"])
    elif kind == "open":
        net = open_load(freq, name)
    elif kind == "capacitive_load":
        net = capacitive_load(freq, name, spec.get("capacitance_ff", 100.0) * 1e-15)
    elif kind == "matched_load":
        net = matched_load(freq, name)
    elif kind == "thru":
        net = thru(freq, name)
    else:
        raise ValueError(f"未知元件类型: {kind}")
    return Component(name=name, stage=stage, kind=kind, network=net)


def _build_list(freq, specs, cable_defaults, resonator_params) -> list[Component]:
    return [build_component(freq, s, cable_defaults, resonator_params) for s in specs]


def build_readout_chain(freq: rf.Frequency, cfg: dict) -> Chain:
    """读出链：源 → 输入衰减链 → 谐振腔 → 隔离器 → HEMT → 室温放大 → 接收机（匹配负载）。

    链尾没有 1 端口元件，:meth:`Chain.waves` 默认按 50 Ω 匹配接收机处理，S21 即整链传输。
    """
    c = cfg["chains"]
    cd = c.get("cable_defaults", {})
    rp = cfg["resonator"]
    comps = (_build_list(freq, c["readout"]["input"], cd, rp)
             + _build_list(freq, c["readout"]["sample"], cd, rp)
             + _build_list(freq, c["readout"]["output"], cd, rp))
    return Chain("readout", comps, freq)


def build_xy_chain(freq: rf.Frequency, cfg: dict) -> Chain:
    """XY 驱动链：源 → 输入衰减链 → 键合线 → 比特端口（近似 100 fF 对地电容，|Γ| = 1）。"""
    c = cfg["chains"]
    cd = c.get("cable_defaults", {})
    comps = (_build_list(freq, c["xy"]["input"], cd, None)
             + _build_list(freq, c["xy"]["termination"], cd, None))
    return Chain("xy_drive", comps, freq)


@dataclass
class ReadoutCalibration:
    """读出链的直通校准量（把谐振腔换成直通后测得的复传输系数）。

    * ``t_in(f)``  : 源 → 样品面（谐振腔之前）的复传输，用来把源功率换算成**样品面前向功率**
    * ``t_out(f)`` : 谐振腔之后 → 接收机的复传输（含隔离器、HEMT、室温放大器）
    * ``t_cal(f)`` : ``t_in·t_out``，即"直通校准"常数；测得整链 S21 后，
      样品本身的响应为 ``S_sample(f) = S21_meas(f) / t_cal(f)``
    """

    freq_hz: np.ndarray
    t_in: np.ndarray
    t_out: np.ndarray
    t_cal: np.ndarray

    def at(self, f: float, which: str = "t_cal") -> complex:
        """在任意频点 f 上线性插值取复数传输系数。"""
        arr = getattr(self, which)
        return complex(np.interp(f, self.freq_hz, arr.real) + 1j * np.interp(f, self.freq_hz, arr.imag))


def readout_calibration(freq: rf.Frequency, cfg: dict) -> ReadoutCalibration:
    """从配置算出读出链的直通校准量（解析地取各段 S21 之积，与级联顺序一致）。"""
    c = cfg["chains"]
    cd = c.get("cable_defaults", {})
    t_in = np.ones(len(freq.f), dtype=complex)
    for s in c["readout"]["input"]:
        comp = build_component(freq, s, cd)
        if comp.nports == 2:
            t_in = t_in * comp.network.s[:, 1, 0]
    t_out = np.ones(len(freq.f), dtype=complex)
    for s in c["readout"]["output"]:
        comp = build_component(freq, s, cd)
        if comp.nports == 2:
            t_out = t_out * comp.network.s[:, 1, 0]
    return ReadoutCalibration(freq_hz=freq.f.copy(), t_in=t_in, t_out=t_out, t_cal=t_in * t_out)
