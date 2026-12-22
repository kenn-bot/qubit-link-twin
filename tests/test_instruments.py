"""仪器抽象层测试：mock SCPI 状态机、联锁拒功率、录制/回放、PyVISA 缺失行为。"""
from __future__ import annotations

import sys

import numpy as np
import pytest

from qltwin.config import load_config, scenario_config
from qltwin.instruments import (
    InterlockActive, InstrumentError, ReadoutRack, RecordingTransport, ReplayTransport, TransportError,
)
from qltwin.instruments.scpi import (
    ERR_INTERLOCK, SCPI, format_sweep, parse_err, parse_float, parse_sweep,
)
from qltwin.instruments.transport import MockPlant, PyVisaTransport, make_mock_transport


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def cfg_fault(cfg):
    return scenario_config(cfg, "connector_fault")


def test_scpi_parsing_helpers():
    assert parse_err('0,"No error"') == (0, "No error")
    assert parse_err('-222,"Interlock latched: power change refused"')[0] == ERR_INTERLOCK
    assert parse_err("") == (-1, "")
    assert parse_float(" 1.5\n") == 1.5
    assert parse_float("1.5,extra") == 1.5
    s = np.array([10 ** (-20 / 20) * np.exp(1j * 0.0), 0.01 * np.exp(1j * np.pi / 2)])
    f = np.array([6.9e9, 7.1e9])
    f2, s2 = parse_sweep(format_sweep(f, s))
    assert np.allclose(f, f2)
    assert np.allclose(s.real, s2.real, atol=1e-4) and np.allclose(s.imag, s2.imag, atol=1e-4)
    with pytest.raises(ValueError):
        parse_sweep("")
    with pytest.raises(ValueError):
        parse_sweep("1,2,3,4;5,6,7,8")


def test_mock_rack_basic_io(cfg):
    t = make_mock_transport(cfg)
    rack = ReadoutRack(t)
    assert rack.idn() == "QLTWIN,MOCK-VNA-1,00000001,0.1.0"
    rack.set_frequency(7.0e9)
    assert rack.get_frequency() == pytest.approx(7.0e9, rel=1e-9)
    rack.set_power(-30.0)
    assert rack.get_power() == pytest.approx(-30.0, abs=1e-3)
    assert rack.get_output() is False
    rack.output(True)
    assert rack.get_output() is True
    # 标称链路：源端口 VSWR ≈ 1，整链 S21 在谐振处约 −20 dB
    assert rack.read_vswr() == pytest.approx(1.0, abs=0.03)
    assert rack.read_s21_db() == pytest.approx(-19.95, abs=0.3)
    v = rack.read_s21()
    assert abs(v) == pytest.approx(10 ** (rack.read_s21_db() / 20), rel=0.05)
    rack.close()


def test_mock_plant_fault_raises_vswr(cfg, cfg_fault):
    rack_ok = ReadoutRack(make_mock_transport(cfg))
    rack_bad = ReadoutRack(make_mock_transport(cfg_fault))
    for r in (rack_ok, rack_bad):
        r.set_frequency(7.0e9)
    assert rack_bad.read_vswr() == pytest.approx(1.73, abs=0.05)
    assert rack_bad.read_vswr() > rack_ok.read_vswr() + 0.5
    rack_ok.close()
    rack_bad.close()


def test_mock_power_below_min_and_bad_header(cfg):
    t = make_mock_transport(cfg)
    rack = ReadoutRack(t)
    with pytest.raises(InstrumentError) as ei:
        rack.set_power(-80.0)
    assert ei.value.code == -222 and "minimum" in ei.value.message
    # 未知指令 → 错误队列 −113
    with pytest.raises(InstrumentError) as ei2:
        rack._write("FOO:BAR 1")
    assert ei2.value.code == -113
    # 超带宽频率在 mock 写指令时直接拒绝
    with pytest.raises(ValueError):
        rack.set_frequency(9.0e9)
    # 非法扫频 → 空数据 + −222
    with pytest.raises(InstrumentError):
        rack.sweep(7.2e9, 7.0e9, 11)
    rack.close()


def test_mock_sweep_dip_at_resonance(cfg):
    rack = ReadoutRack(make_mock_transport(cfg))
    f, s21 = rack.sweep(6.9e9, 7.1e9, 201)
    db = 20 * np.log10(np.abs(s21))
    assert len(f) == 201
    assert db.max() == pytest.approx(6.66, abs=0.15)           # 带外被 40 dB HEMT + 30 dB 室温放大抬高
    assert db.min() == pytest.approx(-19.95, abs=0.5)
    assert abs(f[np.argmin(db)] - 7.0e9) < 2e6
    rack.close()


def test_interlock_latches_and_refuses_power(cfg):
    t = make_mock_transport(cfg)
    rack = ReadoutRack(t)
    rack.set_frequency(7e9)
    rack.set_power(10.0)
    rack.output(True)
    assert rack.interlock_status() == "NORMAL"
    rack.trigger_interlock()
    assert rack.interlock_status() == "TRIPPED"
    assert rack.get_output() is False
    assert rack.get_power() == pytest.approx(-60.0, abs=1e-6)
    # 锁存后改功率必须被拒（仪器压 -222，软件抛 InterlockActive）
    with pytest.raises(InterlockActive):
        rack.set_power(5.0)
    assert rack.get_power() == pytest.approx(-60.0, abs=1e-6)
    # 开输出也被拒
    with pytest.raises(InterlockActive):
        rack.output(True)
    assert rack.get_output() is False
    # 只有显式复位才能解锁
    rack.reset_interlock()
    assert rack.interlock_status() == "NORMAL"
    rack.set_power(-10.0)
    assert rack.get_power() == pytest.approx(-10.0, abs=1e-3)
    assert any(m == SCPI["set_power"].format(dbm=5.0) for d, m, _ in t.history if d == "W")
    rack.close()


def test_recording_and_replay_roundtrip(cfg, tmp_path):
    trace = tmp_path / "trace.jsonl"
    rec = RecordingTransport(make_mock_transport(cfg), trace)
    rack = ReadoutRack(rec)
    idn = rack.idn()
    rack.set_frequency(7.0e9)
    rack.set_power(-30.0)
    rack.output(True)
    vswr = rack.read_vswr()
    s21_db = rack.read_s21_db()
    f, s21 = rack.sweep(6.95e9, 7.05e9, 11)
    rack.close()
    assert trace.exists() and len(trace.read_text(encoding="utf-8").splitlines()) > 10

    rep = ReplayTransport(trace)
    rack2 = ReadoutRack(rep)
    assert rack2.idn() == idn
    rack2.set_frequency(7.0e9)
    rack2.set_power(-30.0)
    rack2.output(True)
    assert rack2.read_vswr() == pytest.approx(vswr, rel=0, abs=1e-12)
    assert rack2.read_s21_db() == pytest.approx(s21_db, rel=0, abs=1e-12)
    f2, s21_2 = rack2.sweep(6.95e9, 7.05e9, 11)
    assert np.array_equal(f, f2) and np.array_equal(s21, s21_2)
    assert rep.remaining == 0
    rack2.close()

    # 指令对不上 → 报错，而不是"自由发挥"
    rep2 = ReplayTransport(trace)
    assert rep2.query("*IDN?") == idn
    with pytest.raises(TransportError):
        rep2.query("SOUR:FREQ?")
    # 记录用完还问 → 报错
    rep3 = ReplayTransport(trace)
    with pytest.raises(TransportError):
        rep3.write("SOUR:FREQ 7e9")
    with pytest.raises(TransportError):
        rep3.write("SOUR:FREQ 7e9")


def test_pyvisa_transport_missing_driver(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyvisa", None)
    with pytest.raises(TransportError):
        PyVisaTransport("TCPIP::127.0.0.1::inst0::INSTR")


def test_mock_plant_band_guard(cfg):
    plant = MockPlant(cfg)
    with pytest.raises(ValueError):
        plant.vswr_at(8.0e9)
    with pytest.raises(ValueError):
        plant.sweep(6.9e9, 7.8e9, 5)
