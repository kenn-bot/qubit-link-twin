"""Regressions found while separating the physical station from the offline workflow."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from qltwin.config import load_config
from qltwin.instruments import PyVisaTransport, RecordingTransport
from qltwin.resonator_fit import fit_resonator
from qltwin.safety.audit import verify_audit_log, verify_records
from qltwin.workflow import run_test


class Resource:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True

    def query(self, message):
        return "OK"


class Manager:
    def __init__(self, fail=False):
        self.sessions = []
        self.fail = fail

    def open_resource(self, address, open_timeout):
        class Broken(Resource):
            @property
            def timeout(self):
                return 0
        r = Broken() if self.fail else Resource()
        self.sessions.append(r)
        return r

    def close(self):
        for resource in self.sessions:
            resource.close()


def fake_visa(monkeypatch, fail=False):
    manager = Manager(fail)
    monkeypatch.setitem(sys.modules, "pyvisa", SimpleNamespace(ResourceManager=lambda: manager))
    return manager


def test_visa_resources_have_independent_lifetimes(monkeypatch):
    manager = fake_visa(monkeypatch)
    a, b = PyVisaTransport("A"), PyVisaTransport("B")
    a.close()
    assert manager.sessions[0].closed and not manager.sessions[1].closed
    assert b.query("*IDN?") == "OK"
    b.close()


def test_visa_init_failure_releases_its_handle(monkeypatch):
    manager = fake_visa(monkeypatch, True)
    with pytest.raises(AttributeError):
        PyVisaTransport("A")
    assert manager.sessions[0].closed


@pytest.mark.parametrize("wrapped", [False, True])
def test_old_simulation_must_not_send_commands_to_visa(monkeypatch, tmp_path, wrapped):
    manager = fake_visa(monkeypatch)
    transport = PyVisaTransport("A")
    if wrapped:
        transport = RecordingTransport(transport, tmp_path/"inner.jsonl")
    with pytest.raises(ValueError, match="物理仪器"):
        run_test(load_config(), "nominal", tmp_path, transport_factory=lambda _: transport)
    assert manager.sessions[0].closed


@pytest.mark.parametrize("record", ["", "null\n", "[]\n", "true\n", "1\n"])
def test_malformed_audit_not_a_success(tmp_path, record):
    path = tmp_path / "audit.jsonl"
    path.write_text(record, encoding="utf-8")
    assert not verify_audit_log(path)["ok"]


def test_partial_log_does_not_break_audit_list(tmp_path):
    from qltwin.webui import AppState
    (tmp_path/"audit").mkdir()
    (tmp_path/"audit/bad.jsonl").write_text('{"unfinished":', encoding="utf-8")
    rows = AppState(tmp_path).audit_files()
    assert len(rows) == 1 and not rows[0]["ok"] and rows[0]["scenario"] == ""


def test_station_files_private_to_dedicated_view(tmp_path):
    from qltwin.webui import AppState
    state = AppState(tmp_path)
    state.station.root.mkdir(parents=True, exist_ok=True)
    for name in ("report.md", "audit.jsonl", "summary.json", "sweep.csv"):
        (state.station.root/name).write_text("private", encoding="utf-8")
        assert state.resolve("station/" + name) is None
    with pytest.raises(ValueError):
        state.report_html("station/report.md")
    with pytest.raises(ValueError):
        state.audit_records("station/audit.jsonl")
    with pytest.raises(ValueError):
        state.tamper({"path":"station/audit.jsonl"})


def test_report_allows_only_formatting_and_local_figures(tmp_path):
    from qltwin.webui import AppState
    state = AppState(tmp_path)
    (tmp_path/"safe.png").touch()
    (tmp_path/"report.md").write_text(
        '# Results\n\n![plot](safe.png)\n\n![external](https://example.org/image.png)\n\n'
        '<button id="st-run">Text</button><div style="position:fixed">text</div>\n'
        '<img src="safe.png" onerror="handler()">', encoding="utf-8")
    html = state.report_html("report.md")["html"]
    assert "<h1>Results</h1>" in html and "/files/safe.png" in html
    assert all(token not in html for token in ("external", "<button", "onerror", "id=", "style=", "https:"))


def test_reproduce_preserves_unrelated_files(tmp_path, monkeypatch):
    from scripts import reproduce_all
    sentinel = tmp_path / "tmp/analyze/existing.json"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("user data", encoding="utf-8")
    for name in ("traces/nominal-test.scpi.jsonl", "reports/nominal-test.md"):
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).touch()
    monkeypatch.setattr(reproduce_all, "_run", lambda cmd, env: None)
    assert reproduce_all.main(["--skip-tests", "--out", str(tmp_path)]) == 0
    assert sentinel.read_text() == "user data"


@pytest.mark.parametrize("bad", ["descending", "duplicate", "negative", "nan", "zero", "ref"])
def test_fit_rejects_invalid_observations(bad):
    f = np.linspace(6e9, 8e9, 21)
    y = np.ones(21)
    if bad == "descending":
        f = f[::-1]
    if bad == "duplicate":
        f[1] = f[0]
    if bad == "negative":
        f[0] = -1
    if bad == "nan":
        y[0] = np.nan
    if bad == "zero":
        y[:] = 0
    with pytest.raises(ValueError):
        fit_resonator(f, y, f_center_guess=np.inf if bad == "ref" else None)
