"""R2 终审反例：只使用本地 mock 和临时目录。"""
import json
import threading
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from qltwin.cli import main
from qltwin.config import load_config, ramp_setpoints
from qltwin.instruments.transport import make_mock_transport
from qltwin.safety import verify_audit_log
from qltwin.webui import AppState, build_workflow_request, make_server, slim_run
from qltwin.workflow import run_test


def test_power_commands_respect_range_and_precision(tmp_path):
    cfg = load_config()
    cfg["ramp"].update(start_dbm=-30, stop_dbm=-19, step_db=4)
    r = run_test(cfg, "nominal", tmp_path, guarded=True)
    cmds = [json.loads(line)["msg"] for line in Path(r.scpi_trace).read_text().splitlines()]
    assert [float(x.split()[1]) for x in cmds if x.startswith("SOUR:POW ")] == [-30, -30, -26, -22]
    assert ramp_setpoints(dict(start_dbm=-0.3, stop_dbm=0, step_db=0.1)) == [-0.3, -0.2, -0.1, 0]
    cfg["ramp"].update(start_dbm=-30.0004, stop_dbm=-29, step_db=1)
    cfg["limits"]["p_reflected_sample_max_dbm"] = -92.14707731110889
    factory = Mock()
    with pytest.raises(ValueError, match="0.001"):
        run_test(cfg, "nominal", tmp_path, guarded=True, transport_factory=factory)
    factory.assert_not_called()


def test_guarded_invalid_http_does_not_downgrade(tmp_path):
    state = AppState(tmp_path)
    state.bench["workflow"]["guarded"] = True
    server = make_server(state, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        for flag in [1, None, "tru", 0, [], {}]:
            req = Request(f"http://127.0.0.1:{server.server_port}/api/workflow",
                          json.dumps({"guarded": flag}).encode(), {"Content-Type": "application/json"})
            with pytest.raises(HTTPError) as err:
                urlopen(req, timeout=5)
            assert err.value.code == 400 and b"guarded" in err.value.read()
            assert not state._jobs
            assert build_workflow_request(state.cfg, {}, state.bench)[-1]["guarded"] is True
        assert build_workflow_request(state.cfg, {"guarded": False}, state.bench)[-1]["guarded"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("sc", ["nominal", "detuned", "connector_fault"])
def test_guarded_report_follows_trace(sc, tmp_path):
    r = run_test(load_config(), sc, tmp_path, guarded=True)
    md = Path(r.report_path).read_text(encoding="utf8")
    ui = slim_run(json.loads(Path(r.report_json_path).read_text(encoding="utf8")))
    assert "爬坡到最高档" not in md and "所有档位均在限值内" not in md
    assert "不合格（）" not in md and "保护提前停止" in md
    if sc == "connector_fault":
        assert ui["self_check"]["readings"]["vswr_source"] > 1.5
        assert ui["self_check"]["rules"][0]["ok"] is False
        assert "功率已下发" in md and "未下发" not in md
        assert ui["metrics_pass"] is None
    else:
        assert "功率未下发" in md
        assert ui["metrics_pass"] is (sc == "nominal")
        assert ("指标判定：**全部合格" in md) is (sc == "nominal")


def test_invalid_model_before_open(tmp_path):
    cfg = load_config()
    cfg["qubit"]["readout"]["nbar_demo"] = -1
    factory = Mock()
    with pytest.raises(ValueError, match="nbar"):
        run_test(cfg, "nominal", tmp_path, guarded=True, transport_factory=factory)
    factory.assert_not_called()


def test_sweep_and_shutdown_faults_survive(tmp_path):
    cfg = load_config()
    t = make_mock_transport(cfg)
    query = t.query
    t.close = Mock()

    def inject(msg):
        if msg == "CALC:SWE:DATA?":
            raise OSError("lost sweep")
        if msg == "OUTP?" and not t.output_on:
            return "ERR"
        return query(msg)

    t.query = inject
    with pytest.raises(OSError, match="lost sweep") as err:
        run_test(cfg, "nominal", tmp_path, guarded=True, transport_factory=lambda _: t)
    assert not err.value.shutdown_report.output_confirmed_off
    t.close.assert_called_once()
    path = next((tmp_path / "audit").glob("*.jsonl"))
    records = [json.loads(x) for x in path.read_text(encoding="utf8").splitlines()]
    assert records[-2]["event"] == "run_failed" and records[-2]["message"] == "lost sweep"
    assert records[-1]["event"] == "guard_shutdown_failed"
    assert records[-1]["raw_output_readback"] == "ERR"
    assert verify_audit_log(path)["ok"]


@pytest.mark.parametrize("at,value", [(1, "nan"), (2, "inf")])
def test_nonfinite_guarded_audit(at, value, tmp_path):
    cfg = load_config()
    t = make_mock_transport(cfg)
    query = t.query
    calls = 0

    def inject(msg):
        nonlocal calls
        if msg.endswith(" VSWR"):
            calls += 1
            if calls == at:
                return value
        return query(msg)

    t.query = inject
    r = run_test(cfg, "nominal", tmp_path, guarded=True, transport_factory=lambda _: t)
    assert r.guard_rejections[-1]["reason"] == "non_finite_reading"
    for path in tmp_path.rglob("*.jsonl"):
        for line in path.read_text(encoding="utf8").splitlines():
            json.loads(line, parse_constant=pytest.fail)
    assert verify_audit_log(r.audit_path)["ok"]


def test_flat_cli_rejected(tmp_path, capsys):
    path = tmp_path / "flat.s2p"
    path.write_text("# MHz S RI R 50\n" + "".join(
        f"{6950+i/5} 0 0 1 0 0.01 0 0 0\n" for i in range(501)))
    assert main(["analyze", str(path), "--out", str(tmp_path)]) == 2
    assert "无法辨识" in capsys.readouterr().err
    assert not list(tmp_path.rglob("analyze-*.json"))


def test_web_does_not_raise_stop_or_round_request():
    cfg = load_config()
    params = {"guarded": True, "ramp": {"start_dbm": -30, "stop_dbm": -29, "step_db": 4}}
    effective = build_workflow_request(cfg, params)[-1]
    assert effective["ramp"]["stop_dbm"] == -29
    assert ramp_setpoints(effective["ramp"]) == [-30]
    params["ramp"]["start_dbm"] = -30.0004
    with pytest.raises(ValueError, match="0.001"):
        build_workflow_request(cfg, params)


def test_failed_send_not_described_as_preflight(tmp_path):
    cfg = load_config()
    t = make_mock_transport(cfg)
    write = t.write

    def fail(msg):
        if msg.startswith("SOUR:POW "):
            raise OSError("timeout")
        write(msg)

    t.write = fail
    r = run_test(cfg, "nominal", tmp_path, guarded=True, transport_factory=lambda _: t)
    md = Path(r.report_path).read_text(encoding="utf8")
    assert r.guard_rejections[0]["phase"] == "send"
    assert "下发状态未知" in md and "未下发" not in md
    assert "联锁在扫频之前触发" not in md and "自检联锁" not in md
