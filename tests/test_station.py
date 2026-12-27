"""Synthetic lab + raw response failures. These tests never touch external hardware."""
from dataclasses import asdict
import json
import time

import numpy as np
import pytest

from qltwin.station.demo import CASES, DemoPair, IDN
from qltwin.station.lan import LanPair
from qltwin.station.model import Profile, Stop, endpoints
from qltwin.station.protocol import identify, numbers
from qltwin.station.runs import demo, history, record, replay
from qltwin.station.service import Station

P = Profile()
IDS = identify(lambda role, _: IDN[role])
HOSTS = {"vna": "192.168.22.1", "dmm": "192.168.22.2"}


def run_pair(root, pair, mode="single", override=None):
    def exchange(role, command):
        if override:
            result = override(role, command)
            if result is not None:
                return result
        return pair.exchange(role, command)
    return record(root, P, mode, IDS, -30, exchange, lambda _: None)


@pytest.mark.parametrize("case, status, trigger, codes", [
    ("normal", "clear", "confirmed", []),
    ("bias", "blocked", "none", ["bias_range"]),
    ("drift", "blocked", "confirmed", ["bias_drift"]),
    ("reflection", "issue", "confirmed", ["reflection"]),
    ("loss", "issue", "confirmed", ["loss"]),
    ("detuned", "issue", "confirmed", ["detuning"]),
    ("mixed", "issue", "confirmed", ["reflection", "detuning"]),
    ("weak", "uncertain", "confirmed", ["weak"]),
    ("dual", "uncertain", "confirmed", ["ambiguous"]),
    ("truncated", "blocked", "confirmed", ["length"]),
    ("timeout", "blocked", "unknown", ["link"]),
])
def test_rehearsal_and_strict_replay(case, status, trigger, codes, tmp_path, monkeypatch):
    monkeypatch.setattr(LanPair, "__enter__", lambda self: pytest.fail("attempted hardware access"))
    result = demo(tmp_path, P, case)
    assert result["status"] == status and result["trigger"] == trigger
    assert [f["code"] for f in result["findings"]] == codes
    if case == "normal":
        assert result["metrics"]["fr_mhz"] == pytest.approx(P.target_mhz, abs=0.01)
        assert result["metrics"]["vswr"] < 1.5
        assert len(result["samples"]) == 6
    if status == "blocked":
        assert "plot" not in result
    if status == "uncertain":
        assert "fr_mhz" not in result["metrics"]
    directory = tmp_path/result["run_id"]
    assert "合成数据" in (directory/"report.md").read_text(encoding="utf-8")
    if "plot" in result:
        assert len((directory/"sweep.csv").read_text().splitlines()) == P.points+1
    checked = replay(tmp_path, result["run_id"])
    assert checked["replay"] and checked["metrics"] == result["metrics"]
    assert checked["audit_hash"] == result["audit_hash"]
    assert len(history(tmp_path, False)) == 1


@pytest.mark.parametrize("name,bad", [
    ("points", True), ("points", 501.0), ("points", 3), ("points", 1602),
    ("target_mhz", 7051), ("detune_mhz", -1), ("bias_v", "1"), ("loss_db", float("inf")),
    ("min_dip_db", float("nan")), ("drift_mv", 101), ("start_mhz", 7010),
    ("extra", 1), ("vswr_max", 1),
])
def test_profile_strict(name, bad):
    with pytest.raises(ValueError):
        Profile.parse({**asdict(P), name: bad})


@pytest.mark.parametrize("bad", ["127.0.0.1", "8.8.8.8", "localhost", "::1", "172.32.0.1",
                                "192.168.22.2", "10.0.1.1:443", "10.0.1.1\n*RST", "", None, 1])
def test_endpoint_validation(bad):
    with pytest.raises(ValueError):
        endpoints({**HOSTS, "vna": bad})


@pytest.mark.parametrize("bad", ["NaN", "-inf", "1.#QNB", "9.9e37", "1e309", "", "1_2", "+", "1.0,"])
def test_reject_invalid_numeric_or_overload(bad):
    with pytest.raises(Stop):
        numbers(bad, 1, "dmm", "VDC")


@pytest.mark.parametrize("role,question,value,code", [
    ("vna", "*IDN?", "Keysight Technologies,E5071C,DIFFERENT,A.11.02", "changed_id"),
    ("dmm", "*IDN?", IDN["vna"], "identity"),
    ("vna", "*IDN?", "Agilent Technologies,E5071C,OK,A.09.59", "firmware"),
    ("dmm", ":SENS:FUNC?", '"CURR"', "setup"),
    ("dmm", ":SENS:VOLT:DC:NULL:STAT?", "1", "setup"),
    ("dmm", ":CALC:SCAL:STAT?", "ON", "setup"),
    ("dmm", ":TRIG:SOUR?", "BUS", "setup"),
    ("dmm", ":SAMP:COUN?", "2", "meter_count"),
    ("dmm", ":TRIG:COUN?", "2", "meter_count"),
    ("dmm", ":SYST:ERR?", '-113,"bad command"', "device_error"),
    ("vna", ":CALC1:PAR2:DEF?", "S12", "traces"),
    ("vna", ":CALC1:PAR:COUN?", "3", "trace_count"),
    ("vna", ":SENS1:SWE:POIN?", "401", "points"),
    ("vna", ":SENS1:SWE:TYPE?", "SEGM", "setup"),
    ("vna", ":FORM:DATA?", "REAL", "setup"),
    ("vna", ":SOUR1:POW?", "0", "power_limit"),
    ("vna", ":OUTP?", "0", "output"),
    ("vna", ":SENS1:CORR:STAT?", "0", "calibration"),
    ("vna", ":SOUR1:POW:PORT:COUP?", "0", "setup"),
    ("vna", ":SOUR1:POW:SLOP:STAT?", "1", "setup"),
    ("vna", ":DISP:SPL?", "D1_2", "setup"),
    ("vna", ":TRIG:SCOP?", "ALL", "setup"),
    ("vna", ":TRIG:SOUR?", "INT", "setup"),
    ("vna", ":INIT1:CONT?", "0", "setup"),
    ("vna", ":SENS1:AVER?", "1", "setup"),
    ("vna", ":SENS1:OFFS?", "1", "setup"),
    ("vna", ":SYST:ERR?", '100,"error"', "device_error"),
    ("vna", ":SENS1:FREQ:DATA?", ",".join(["7000000000"]*501), "frequency"),
])
def test_preflight_never_triggers_when_wrong(role, question, value, code, tmp_path):
    pair = DemoPair(P, "normal")
    pair.responses[role][question] = value
    result = run_pair(tmp_path, pair)
    assert result["status"] == "blocked" and pair.triggers == 0
    assert result["findings"][0]["code"] == code
    assert result["trigger"] == "none"


def test_gate_checks_every_reading_before_trigger(tmp_path):
    pair = DemoPair(P, "normal")
    values = iter(["1.000", "1.080", "0.920"])
    result = run_pair(tmp_path, pair, override=lambda role, q: next(values) if q == ":READ?" else None)
    assert len(result["samples"]) == 2
    assert result["status"] == "blocked" and pair.triggers == 0


@pytest.mark.parametrize("delayed", [":READ?", ":SYST:ERR?", ":SENS1:FREQ:DATA?"])
def test_stale_bias_before_single_sweep(tmp_path, monkeypatch, delayed):
    from qltwin.station import runs
    from types import SimpleNamespace
    pair = DemoPair(P, "normal")
    clock = [0.]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def lag(role, q):
        result = pair.exchange(role, q)
        if q == delayed and pair.read_count == 3:
            clock[0] += 3.1
        return result

    r = run_pair(tmp_path, pair, override=lag)
    assert r["status"] == "blocked" and r["findings"][0]["code"] == "stale"
    assert pair.triggers == 0
    checked = replay(tmp_path, r["run_id"], desktop=True)
    assert checked["samples"] == r["samples"] and checked["trigger"] == "none"


def test_critical_setting_changes_mid_run(tmp_path):
    for readings, trigger_count in [(("-40", "-42"), 0), (("-40", "-40", "-42"), 1)]:
        pair = DemoPair(P, "normal")
        values = iter(readings)
        r = run_pair(tmp_path, pair, override=lambda role, q: next(values) if q == ":SOUR1:POW?" else None)
        assert r["status"] == "blocked" and "plot" not in r and pair.triggers == trigger_count


def test_reverse_trace_order_and_cache_cannot_certify(tmp_path):
    pair = DemoPair(P, "normal")
    d = pair.responses["vna"]
    d[":INIT1:CONT?"] = "0"
    for template in (":CALC1:PAR{}:DEF?", ":CALC1:TRAC{}:DATA:SDAT?"):
        one, two = (template.format(i) for i in (1, 2))
        d[one], d[two] = d[two], d[one]
    commands = []
    result = run_pair(tmp_path, pair, "snapshot", lambda role, q: commands.append(q))
    assert not pair.triggers and not pair.read_count
    assert all(q.endswith("?") for q in commands) and ":SYST:ERR?" not in commands
    assert result["status"] == "uncertain" and result["findings"][0]["code"] == "cached"
    assert result["metrics"]["fr_mhz"] == pytest.approx(7000, abs=.01)
    assert history(tmp_path, False) == []
    with pytest.raises(ValueError):
        replay(tmp_path, result["run_id"])
    assert replay(tmp_path, result["run_id"], desktop=True)["trigger"] == "none"


def test_inconsistent_cached_traces(tmp_path):
    pair = DemoPair(P, "normal")
    pair.responses["vna"][":INIT1:CONT?"] = "0"
    responses = iter([pair.responses["vna"][":CALC1:TRAC2:DATA:SDAT?"], ",".join(["1"]*1002)])
    r = run_pair(tmp_path, pair, "snapshot", lambda role, q: next(responses) if "TRAC2" in q else None)
    assert r["findings"][0]["code"] == "unstable"


@pytest.mark.parametrize("name", ["sweep.csv", "report.md", "summary.json", "audit.jsonl"])
def test_modified_or_truncated_record_never_replayed(tmp_path, name):
    result = demo(tmp_path, P, "normal")
    p = tmp_path / result["run_id"] / name
    p.write_bytes(b"\n".join(p.read_bytes().splitlines()[:-1]))
    with pytest.raises(ValueError):
        replay(tmp_path, result["run_id"])


def test_replay_cannot_escape_directory(tmp_path):
    with pytest.raises(ValueError):
        replay(tmp_path, "../outside")


def test_strict_scpi_allowlist_before_any_io():
    with LanPair(HOSTS, "snapshot") as pair:
        for command in ("*RST", ":SOUR1:POW 9", ":TRIG:SING", ":READ?", ":SYST:ERR?", "*IDN?\n*RST"):
            with pytest.raises(ValueError):
                pair.exchange("vna" if command != ":READ?" else "dmm", command)
        assert not pair._sockets


def test_browser_rejects_hardware_actions_without_io(tmp_path, monkeypatch):
    monkeypatch.setattr(LanPair, "__enter__", lambda self: pytest.fail("attempted hardware access"))
    station = Station(tmp_path, None)
    for action in ("identify", "single", "snapshot", "save"):
        with pytest.raises(ValueError):
            station.start(action, {}, approved=True)


def test_cli_rehearsal(tmp_path, capsys):
    from qltwin.cli import main
    assert main(["station", "--demo", "mixed", "--out", str(tmp_path)]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["status"] == "issue"
    assert main(["station", "--replay", r["run_id"], "--out", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["replay"] is True
