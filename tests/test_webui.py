"""可视化操作台（``qltwin ui``）测试：参数构建直觉 + HTTP API 端到端。

不起浏览器：直接起一个监听随机端口的 ``make_server``，用 urllib 走一遍
  /  → /api/overview → /api/link → /api/workflow（后台任务）→ /api/jobs/<id>
  → /api/audit*（含篡改演示）→ /api/reports → /api/report → /files/<path>
并检查越界路径被拒绝。比特仿真的 HTTP 路径（约 10 s）不在单测里跑，由手工验收覆盖。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pytest

from qltwin.config import load_config
from qltwin.webui import (
    AppState, build_link_request, build_qubit_request, build_workflow_request, default_bench,
    make_server, slim_run, workflow_conditions,
)


def _get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read()


def _get_json(base: str, path: str):
    st, ct, data = _get(base, path)
    assert st == 200
    return json.loads(data)


def _post_json(base: str, path: str, body: dict | None = None):
    req = urllib.request.Request(
        base + path, data=json.dumps(body or {}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


# --------------------------------------------------------------------------- #
# 纯函数：界面参数 → 配置
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def cfg():
    return load_config()


def test_link_request_clamps_and_builds_xy_cases(cfg):
    cfg2, xy, eff = build_link_request(cfg, {
        "fr_ghz": 99, "ro_connector_vswr": 9, "xy_connector_vswr": 0.2, "xy_adapter_pf": 0.01, "xy_bond_nh": 99,
    })
    assert eff == {"readout": {"fr_ghz": 7.05, "connector_vswr": 3.0},
                   "xy": {"connector_vswr": 1.0, "adapter_pf": 0.05, "bond_nh": 5.0}}
    assert cfg2["resonator"]["fr_hz"] == pytest.approx(7.05e9)
    # 读出链源端口连接器（room_port_connector）被改，原配置不动
    assert cfg2["chains"]["readout"]["input"][1]["name"] == "room_port_connector"
    assert cfg2["chains"]["readout"]["input"][1]["vswr"] == 3.0
    assert list(xy)[0] == "nominal" and len(xy) == 4
    assert xy["connector VSWR 1.00"]["xy"]["input.1"]["vswr"] == 1.0
    assert xy["adapter 0.05 pF shunt"]["xy"]["input.1"]["capacitance_ff"] == pytest.approx(50.0)
    assert xy["5.00 nH bond wire"]["xy"]["input.10"]["inductance_nh"] == 5.0
    assert cfg["resonator"]["fr_hz"] == 7.0e9 and cfg["chains"]["readout"]["input"][1]["vswr"] == 1.0
    # 台架红线（lab 里改的 vswr_source_max）传进来 → 链路图 VSWR 红线跟着走
    cfg3, _, _ = build_link_request(cfg, {"fr_ghz": 7.0}, limits={"vswr_source_max": 1.2})
    assert cfg3["limits"]["vswr_source_max"] == 1.2 and cfg["limits"]["vswr_source_max"] == 1.5
    # 下限：fr 不能低于 6.95 GHz（与测试台 −50 MHz 的失谐范围一一对应）
    _, _, eff4 = build_link_request(cfg, {"fr_ghz": 1.0, "ro_connector_vswr": 0.1})
    assert eff4["readout"] == {"fr_ghz": 6.95, "connector_vswr": 1.0}


def test_qubit_request_clamps_and_rabi_window(cfg):
    cfg2, eff, notes = build_qubit_request(cfg, {
        "rabi_drive_mhz": 8, "ramsey_detuning_mhz": 100, "t1_us": 5, "t2star_us": 3.0,
        "nbar_demo": 999, "g_mhz": 5,
    })
    assert eff["rabi_drive_mhz"] == 8.0
    assert eff["ramsey_detuning_mhz"] == 10.0
    assert eff["t1_us"] == 30.0 and eff["t2star_us"] == 3.0
    assert eff["nbar_demo"] == 20.0 and eff["g_mhz"] == 10.0
    assert cfg2["qubit"]["rabi"]["t_max_ns"] == pytest.approx(312.5)   # 2.5 个周期 @ 8 MHz
    assert any("Rabi" in n for n in notes)
    # 默认参数不触发窗口调整、不产生提示
    cfg3, eff3, notes3 = build_qubit_request(cfg, {})
    assert cfg3["qubit"]["rabi"]["t_max_ns"] == cfg["qubit"]["rabi"]["t_max_ns"] and notes3 == []
    assert eff3["rabi_drive_mhz"] == 16.0 and eff3["t1_us"] == 60.0 and eff3["t2star_us"] == 1.2
    # 乱填 / 缺省 → 回落默认
    cfg4, eff4, _ = build_qubit_request(cfg, {"rabi_drive_mhz": "abc", "t1_us": None, "nbar_demo": float("nan")})
    assert eff4["rabi_drive_mhz"] == 16.0 and eff4["t1_us"] == 60.0 and eff4["nbar_demo"] == 8.0
    # 越过物理约束 T2* ≤ 2·T1 时被夹住并给出说明（API 直传才可能触发；滑块范围本身不会）
    cfg5, eff5, notes5 = build_qubit_request(cfg, {"t1_us": 30.0, "t2star_us": 3.0})
    assert eff5["t2star_us"] <= 1.98 * eff5["t1_us"] + 1e-9 and notes5 == []
    # 色散位移用台架状态里的读出腔频率（而不是配置默认的 7.0 GHz），原配置不动
    cfg6, eff6, _ = build_qubit_request(cfg, {}, readout_fr_hz=7.02e9)
    assert cfg6["resonator"]["fr_hz"] == pytest.approx(7.02e9)
    assert eff6["readout_fr_hz"] == pytest.approx(7.02e9) and eff6["g_mhz"] == 100.0 and eff6["nbar_demo"] == 8.0
    assert cfg["resonator"]["fr_hz"] == 7.0e9


def _bench(fr_ghz: float = 7.0, conn: float = 1.0, g: float = 100.0, nbar: float = 8.0,
           limits: dict | None = None, ramp: dict | None = None) -> dict:
    b = default_bench(load_config())
    b["readout"] = {"fr_hz": fr_ghz * 1e9, "connector_vswr": conn}
    b["qubit_readout"] = {"g_mhz": g, "nbar_demo": nbar}
    if limits:
        b["workflow"]["limits"].update(limits)
    if ramp:
        b["workflow"]["ramp"].update(ramp)
    return b


def test_workflow_conditions_derive_from_bench(cfg):
    assert workflow_conditions(cfg, _bench())["scenario"] == "nominal"
    c = workflow_conditions(cfg, _bench(fr_ghz=7.012))
    assert c["scenario"] == "detuned" and c["detune_mhz"] == pytest.approx(12.0) and c["scenario_cn"] == "谐振腔失谐"
    c = workflow_conditions(cfg, _bench(conn=2.0))
    assert c["scenario"] == "connector_fault" and c["connector_vswr"] == 2.0 and c["detune_mhz"] == 0.0
    c = workflow_conditions(cfg, _bench(fr_ghz=6.9925, conn=1.8))
    assert c["scenario"] == "mixed_fault" and c["detune_mhz"] == pytest.approx(-7.5) and c["scenario_cn"] == "组合故障"
    # 频率差小于 0.5 Hz（数值抖动）不算失谐；连接器 1.0005 以内算正常
    c = workflow_conditions(cfg, {"readout": {"fr_hz": 7.0e9 + 0.1, "connector_vswr": 1.0004}})
    assert c["scenario"] == "nominal"


def test_workflow_request_from_bench_naming_and_overrides(cfg):
    now = datetime(2026, 12, 21, 6, 0, 0, tzinfo=timezone.utc)

    c, sc, desc, rid, eff = build_workflow_request(cfg, {}, _bench(), now=now)
    assert sc == "nominal" and rid.startswith("nominal-20261221T060000Z-")
    assert c["scenarios"]["nominal"]["overrides"] == {}
    assert "继承自台架状态" in desc
    assert c["limits"]["vswr_source_max"] == 1.5 and c["ramp"] == {"start_dbm": -30.0, "stop_dbm": 18.0, "step_db": 1.0}
    assert eff["detune_mhz"] == 0.0 and eff["connector_vswr"] == 1.0 and eff["f_target_hz"] == 7.0e9

    # 链路仿真把读出腔调到 7.012 GHz → 测试台失谐 +12 MHz
    c, sc, desc, rid, eff = build_workflow_request(cfg, {}, _bench(fr_ghz=7.012), now=now)
    assert sc == "detuned" and "12.0 MHz" in desc
    assert c["scenarios"]["detuned"]["overrides"]["resonator"]["fr_hz"] == pytest.approx(7.012e9)
    assert "readout" not in c["scenarios"]["detuned"]["overrides"]
    assert eff["detune_mhz"] == pytest.approx(12.0)

    # 链路仿真把读出链连接器弄坏（VSWR 2.0）→ 测试台连接器故障
    c, sc, desc, rid, eff = build_workflow_request(cfg, {}, _bench(conn=2.0), now=now)
    assert sc == "connector_fault" and "VSWR 2.00" in desc
    assert c["scenarios"]["connector_fault"]["overrides"]["readout"]["input.1"]["vswr"] == 2.0
    assert eff["connector_vswr"] == 2.0

    # 台架里读出腔与连接器同时异常 → 组合故障；测试台旋钮（红线 / 爬坡）叠加上去
    c, sc, desc, rid, eff = build_workflow_request(cfg, {
        "limits": {"vswr_source_max": 1.2}, "ramp": {"start_dbm": -20, "stop_dbm": 10, "step_db": 2},
    }, _bench(fr_ghz=6.9925, conn=1.8), now=now)
    assert sc == "mixed_fault" and "组合故障" in desc and "红线" in desc and "爬坡" in desc
    assert c["limits"]["vswr_source_max"] == 1.2
    assert c["ramp"] == {"start_dbm": -20.0, "stop_dbm": 10.0, "step_db": 2.0}
    ov = c["scenarios"]["mixed_fault"]["overrides"]
    assert ov["resonator"]["fr_hz"] == pytest.approx(6.9925e9) and ov["readout"]["input.1"]["vswr"] == 1.8
    assert cfg["scenarios"]["nominal"]["overrides"] == {}       # 原配置未被污染

    # 不传 params 时，测试台红线 / 爬坡取台架状态里上次的设置
    c, sc, desc, _, eff = build_workflow_request(cfg, {}, _bench(limits={"vswr_source_max": 1.3},
                                                                  ramp={"start_dbm": -25, "stop_dbm": 9, "step_db": 3}), now=now)
    assert c["limits"]["vswr_source_max"] == 1.3 and c["ramp"] == {"start_dbm": -25.0, "stop_dbm": 9.0, "step_db": 3.0}

    # 比特仿真的读出旋钮（g / n̄）进测试台配置 → 读出快检跟着变
    c, _, _, _, _ = build_workflow_request(cfg, {}, _bench(g=40.0, nbar=12.0), now=now)
    assert c["qubit"]["readout"]["g_mhz"] == 40.0 and c["qubit"]["readout"]["nbar_demo"] == 12.0

    # 档位过多时自动加大步长（最多约 120 档）
    c, sc, desc, rid, eff = build_workflow_request(cfg, {}, _bench(ramp={"start_dbm": -45, "stop_dbm": 30, "step_db": 0.5}), now=now)
    n = (c["ramp"]["stop_dbm"] - c["ramp"]["start_dbm"]) / c["ramp"]["step_db"]
    assert c["ramp"]["step_db"] > 0.5 and n <= 121.5


def test_slim_run_keeps_what_ui_needs():
    sd = {
        "scenario": "nominal", "description": "d", "run_id": "r1", "started_at": "t0", "finished_at": "t1",
        "overall_pass": True, "sweep_executed": True,
        "fit": {"fr_hz": 7e9, "qi": 5e4, "qc": 2500.0, "ql": 2380.0, "kappa_hz": 2.9e6,
                "notch_depth_db": 26.6, "fit_rms_db": 0.05, "fit_max_db": 0.1, "nfev": 100,
                "converged": True, "success": True, "gain": 1.0, "beyond": [1, 2, 3]},
        "judgements": [{"criterion": "x", "ok": True}],
        "diagnosis": ["ok"], "trip": {"stage": "ramp[38]", "reason": "r"}, "trip_step_index": 38,
        "self_check": {"ok": True}, "audit_verify": {"ok": True, "n": 52, "last_hash": "h"},
        "scpi_commands": 120,
        "ramp_steps": [{"index": 0, "p_source_dbm": -30.0, "p_forward_sample_dbm": -90.0,
                        "p_reflected_sample_dbm": -110.0, "vswr_source": 1.0},
                       {"index": 1, "p_source_dbm": 8.0, "p_forward_sample_dbm": -52.0,
                        "p_reflected_sample_dbm": -54.1, "vswr_source": 1.0}],
    }
    s = slim_run(sd)
    assert "ramp_steps" not in s and "beyond" not in s["fit"]
    assert s["scenario_cn"] == "正常链路" and s["fit"]["fr_hz"] == 7e9
    assert s["ramp"]["n"] == 2 and s["ramp"]["first_p_dbm"] == -30.0 and s["ramp"]["last_ref_dbm"] == -54.1
    assert s["trip"]["stage"] == "ramp[38]" and s["audit_verify"]["ok"] is True


# --------------------------------------------------------------------------- #
# HTTP：起一个真服务（随机端口），走完整条链路
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def live(tmp_path_factory):
    out = tmp_path_factory.mktemp("ui_out")
    state = AppState(out_dir=out)
    srv = make_server(state, "127.0.0.1", 0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        yield {"base": f"http://127.0.0.1:{port}", "state": state}
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_static_and_overview(live):
    base = live["base"]
    st, ct, html = _get(base, "/")
    assert st == 200 and "text/html" in ct and b"QLTwin" in html and "闭环测试台".encode() in html
    assert b"chain-strip" in html and b"lab-cond" in html and b"lk-roconn" in html and b"qb-nbar" in html and b"lk-vswr-note" in html
    assert b"page-sub" not in html and b"qb-effect" not in html and b"lk-effect" not in html
    assert b'data-lang="zh-CN"' in html and b'data-lang="en"' in html
    for script in ("language.js", "shell-en.js", "console-en.js", "station-en.js"):
        assert f'src="/{script}"'.encode() in html
        code, mime, data = _get(base, "/" + script)
        assert code == 200 and "javascript" in mime and b"QLLanguage" in data
    st, ct, js = _get(base, "/app.js")
    assert "javascript" in ct and b"startLab" in js and b"setBench" in js
    st, ct, css = _get(base, "/style.css")
    assert "text/css" in ct and b".stage" in css and b".chain-strip" in css
    b = _get_json(base, "/api/bench")
    pv = b["preview"]
    assert b["bench"]["readout"] == {"fr_hz": 7.0e9, "connector_vswr": 1.0}
    assert b["conditions"]["scenario"] == "nominal" and b["conditions"]["detune_mhz"] == 0.0
    assert pv["design"] is True and pv["ok"] is True and pv["min_fidelity"] == 0.85
    assert pv["kappa_mhz"] == pytest.approx(2.94, abs=0.01) and 0.85 <= pv["fidelity"] <= 1.0
    assert pv["chi_mhz"] < 0 and pv["g_mhz"] == 100.0 and pv["nbar"] == 8.0
    ov = _get_json(base, "/api/overview")
    d = ov["defaults"]
    assert d["workflow"]["limits"]["vswr_source_max"] == 1.5
    assert d["workflow"]["ramp"]["stop_dbm"] == 18.0
    assert ov["bench"]["readout"] == {"fr_hz": 7.0e9, "connector_vswr": 1.0}
    assert ov["bench"]["xy_demo"] == {"connector_vswr": 2.2, "adapter_pf": 0.5, "bond_nh": 4.0}
    assert ov["bench"]["qubit_readout"] == {"g_mhz": 100.0, "nbar_demo": 8.0}
    assert ov["bench"]["workflow"]["limits"]["vswr_source_max"] == 1.5
    assert ov["conditions"]["scenario"] == "nominal" and ov["conditions"]["detune_mhz"] == 0.0
    assert {"nominal", "detuned", "connector_fault"}.issubset(ov["scenarios"])
    assert ov["version"] and ov["seed"] == 20261220


def test_link_endpoint(live):
    base = live["base"]
    d = _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 1.0,
                                       "xy_connector_vswr": 2.2, "xy_adapter_pf": 0.5, "xy_bond_nh": 4.0})
    f = d["readout"]["fit"]
    assert f["fr_hz"] == pytest.approx(7.0e9, abs=2e4)
    assert d["readout"]["fit_error"]["fr_hz"] == pytest.approx(f["fr_hz"] - 7.0e9, abs=1e-3)
    assert d["params"] == {"readout": {"fr_ghz": 7.0, "connector_vswr": 1.0},
                           "xy": {"connector_vswr": 2.2, "adapter_pf": 0.5, "bond_nh": 4.0}}
    assert d["bench"]["readout"] == {"fr_hz": 7.0e9, "connector_vswr": 1.0}
    assert d["conditions"]["scenario"] == "nominal"
    labels = d["xy"]["labels"]
    assert len(labels) == 4 and "connector VSWR 2.20" in labels and "4.00 nH bond wire" in labels
    cases = d["xy"]["cases"]
    assert cases["nominal"]["vswr_at_f_op"] == pytest.approx(1.0, abs=1e-3)
    assert cases["connector VSWR 2.20"]["vswr_at_f_op"] > 1.5
    assert cases["connector VSWR 2.20"]["p_back_at_source_dbm"] > -40.0
    # 冷端纯电抗失配：源端口看不见
    assert cases["4.00 nH bond wire"]["vswr_at_f_op"] == pytest.approx(1.0, abs=1e-3)
    assert d["elapsed_sec"] >= 0
    st, ct, png = _get(base, d["figures"]["s21"])
    assert st == 200 and png[:4] == b"\x89PNG"

    # 改谐振腔真值 → 拟合应找回新的 fr；台架状态与测试台条件（失谐）跟着变
    d2 = _post_json(base, "/api/link", {"fr_ghz": 7.012})
    assert d2["readout"]["fit"]["fr_hz"] == pytest.approx(7.012e9, abs=5e4)
    assert d2["params"]["readout"]["connector_vswr"] == 1.0              # 没传的参数沿用手上台架状态
    assert d2["params"]["xy"] == d["params"]["xy"]
    assert d2["conditions"]["scenario"] == "detuned"
    assert d2["conditions"]["detune_mhz"] == pytest.approx(12.0)
    ov = _get_json(base, "/api/overview")
    assert ov["bench"]["readout"] == {"fr_hz": 7.012e9, "connector_vswr": 1.0}

    # 读出链源端连接器 VSWR 2.0 → 读出链带内 VSWR 抬升、测试台条件变连接器故障
    d3 = _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 2.0})
    assert d3["readout"]["vswr_source_max_over_band"] > 1.6
    assert d3["conditions"]["scenario"] == "connector_fault"
    assert d3["conditions"]["connector_vswr"] == 2.0

    # 收尾：台架复位成正常链路
    d4 = _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 1.0})
    assert d4["conditions"]["scenario"] == "nominal"


def _wait(base: str, job_id: str, timeout: float = 90.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = _get_json(base, "/api/jobs/" + job_id)
        if j["state"] == "error":
            raise AssertionError(j["error"])
        if j["state"] == "done":
            return j
        time.sleep(0.1)
    raise AssertionError("后台任务超时")


def test_workflow_audit_report_flow(live):
    base = live["base"]
    start = _post_json(base, "/api/workflow", {})
    assert start["scenario"] == "nominal" and start["run_id"].startswith("nominal-")
    assert start["conditions"]["scenario"] == "nominal" and start["bench"]["readout"]["connector_vswr"] == 1.0
    job = _wait(base, start["job_id"])
    r = job["result"]
    assert r["overall_pass"] is True and r["sweep_executed"] is True
    crit = [j["criterion"] for j in r["judgements"]]
    assert len(crit) == 6 and crit[-1].startswith("读出保真度")
    fid_row = r["judgements"][-1]
    assert fid_row["ok"] is True and 0.85 <= fid_row["value"] <= 1.0
    assert "κ/2π" in fid_row["message"] and "n̄ = 8" in fid_row["message"]
    assert r["trip"] and r["trip"]["stage"].startswith("ramp[")
    assert r["audit_verify"]["ok"] is True and r["audit_verify"]["n"] >= 30

    events = job["events"]
    evs = [e["event"] for e in events]
    assert evs[0] == "run_start" and evs[-1] == "run_end"
    for need in ("self_check", "sweep_complete", "fit_result", "judgement", "diagnosis",
                 "ramp_start", "interlock_triggered", "interlock_latched",
                 "power_change_refused", "report_generated"):
        assert need in evs
    assert all(e["cn"] for e in events)
    lc = [e for e in events if e["event"] == "limit_check" and str(e.get("stage", "")).startswith("ramp[")]
    assert lc and "readings" in lc[0] and "p_forward_sample_dbm" in lc[0]["readings"]
    assert "p_reflected_sample_dbm" in lc[0]["readings"]
    assert any(e["ok"] is False for e in lc)

    figs = r["figures"]
    assert "power_ramp" in figs and "s21_fit" in figs
    st, ct, png = _get(base, figs["power_ramp"])
    assert st == 200 and png[:4] == b"\x89PNG"
    st, ct, png = _get(base, figs["s21_fit"])
    assert st == 200 and png[:4] == b"\x89PNG"

    # 报告渲染成 HTML，图片地址被改写到 /files/
    rep = _get_json(base, "/api/report?path=" + urllib.parse.quote(r["report_rel"]))
    assert "<table>" in rep["html"] and "安全联锁" in rep["html"] and "合格判定" in rep["html"]
    assert "读出保真度" in rep["html"] and "色散读出快检" in rep["html"]
    assert "<img" in rep["html"] and "/files/ui/workflow/figures/" in rep["html"]

    # 审计清单 + 记录
    files = _get_json(base, "/api/audit/list")["files"]
    mine = [f for f in files if f["name"] == start["run_id"] + ".jsonl"]
    assert mine and mine[0]["ok"] is True and mine[0]["n"] == len(events) and mine[0]["kind"] == "操作台"
    a = _get_json(base, "/api/audit?path=" + urllib.parse.quote(r["audit_rel"]))
    assert a["verify"]["ok"] is True and len(a["records"]) == a["verify"]["n"]
    assert a["records"][0]["event"] == "run_start" and all("hash" in x and "prev_hash" in x for x in a["records"])

    # 篡改演示：改第 10 条 → 链在 seq=10 断开；原文件仍通过
    t = _post_json(base, "/api/audit/tamper", {"path": r["audit_rel"], "seq": 10})
    assert t["seq"] == 10 and t["original"]["ok"] is True
    assert t["tampered"]["ok"] is False and t["tampered"]["first_bad_seq"] == 10
    assert "hash" in t["tampered"]["reason"]
    b = _get_json(base, "/api/audit?path=" + urllib.parse.quote(t["tampered_rel"]))
    assert b["verify"]["ok"] is False and b["verify"]["first_bad_seq"] == 10

    # 清单：报告、运行摘要里都能看到这次运行
    rep_list = _get_json(base, "/api/reports")["reports"]
    assert any(x["run_id"] == start["run_id"] for x in rep_list)
    ov = _get_json(base, "/api/overview")
    run = next(x for x in ov["runs"] if x["run_id"] == start["run_id"])
    assert run["scope"] == "ui" and run["overall_pass"] is True and run["audit_rel"] == r["audit_rel"]


def test_coupling_link_qubit_to_workflow(live):
    """紧扣：改链路仿真/比特仿真的台架参数 → 闭环测试台的条件与判定自动跟着变。"""
    base = live["base"]
    state: AppState = live["state"]

    def run(params: dict | None = None) -> dict:
        return _wait(base, _post_json(base, "/api/workflow", params or {})["job_id"])

    # ① 链路仿真：读出腔调到 7.012 GHz → 测试台不另填条件，自动按失谐 +12 MHz 测
    _post_json(base, "/api/link", {"fr_ghz": 7.012, "ro_connector_vswr": 1.0})
    start = _post_json(base, "/api/workflow", {})
    assert start["scenario"] == "detuned" and start["effective"]["detune_mhz"] == pytest.approx(12.0)
    assert start["conditions"]["scenario"] == "detuned"
    r1 = _wait(base, start["job_id"])["result"]
    assert r1["scenario"] == "detuned" and r1["overall_pass"] is False and r1["sweep_executed"] is True
    assert r1["fit"]["fr_hz"] == pytest.approx(7.012e9, abs=5e4)
    bad = [j["criterion"] for j in r1["judgements"] if not j["ok"]]
    assert bad and all("谐振中心频率" in b for b in bad)             # 失谐只挂频率这一条；读出快检仍合格
    assert any(j["criterion"].startswith("读出保真度") and j["ok"] for j in r1["judgements"])
    assert r1["trip"] and r1["trip"]["stage"].startswith("ramp[")

    # ② 链路仿真：读出链连接器 VSWR 2.0 → 测试台自检直接联锁，不扫频
    _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 2.0})
    start2 = _post_json(base, "/api/workflow", {})
    assert start2["scenario"] == "connector_fault"
    j2 = _wait(base, start2["job_id"])
    r2 = j2["result"]
    assert r2["scenario"] == "connector_fault" and r2["sweep_executed"] is False
    assert r2["trip"] and r2["trip"]["stage"] == "self_check"
    evs2 = [e["event"] for e in j2["events"]]
    assert "sweep_complete" not in evs2 and "power_change_refused" in evs2

    # ③ 比特仿真：读出耦合 g/2π 降到 40 MHz（改台架状态，等价于比特页拉滑块）→ 谐振腔合格但读出保真度不合格
    _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 1.0})
    state._update_bench("qubit_readout", {"g_mhz": 40.0, "nbar_demo": 8.0})
    j3 = run()
    r3 = j3["result"]
    assert r3["scenario"] == "nominal" and r3["sweep_executed"] is True
    bad3 = [j["criterion"] for j in r3["judgements"] if not j["ok"]]
    assert bad3 == ["读出保真度（色散读出快检）"] and r3["overall_pass"] is False
    fid3 = r3["judgements"][-1]
    assert fid3["value"] < 0.85 and "g/2π = 40 MHz" in fid3["message"]
    assert any("读出保真度不足" in d for d in r3["diagnosis"])
    assert any(e["event"] == "judgement" and not e["ok"] and "读出保真度" in e["digest"] for e in j3["events"])
    assert r3["fit"]["fr_hz"] == pytest.approx(7.0e9, abs=2e4)      # 谐振腔本身（fr/Qi/残差）是通过的
    state._update_bench("qubit_readout", {"g_mhz": 100.0, "nbar_demo": 8.0})

    # ④ 测试台把红线收紧到 VSWR≤1.2 → 写回台架状态；链路仿真不传红线也继承它
    _post_json(base, "/api/link", {"fr_ghz": 7.0, "ro_connector_vswr": 1.3})
    start4 = _post_json(base, "/api/workflow", {"limits": {"vswr_source_max": 1.2}})
    assert start4["bench"]["workflow"]["limits"]["vswr_source_max"] == 1.2
    r4 = _wait(base, start4["job_id"])["result"]
    assert r4["scenario"] == "connector_fault" and r4["trip"]["stage"] == "self_check"   # 1.3 > 1.2 红线
    link5 = _post_json(base, "/api/link", {})                         # 空参数：全部沿用台架状态
    assert link5["limits"]["vswr_source_max"] == 1.2 and link5["params"]["readout"]["connector_vswr"] == pytest.approx(1.3)

    # 收尾：台架与测试台红线复位
    _post_json(base, "/api/link", {"ro_connector_vswr": 1.0})
    j6 = run({"limits": {"vswr_source_max": 1.5}})
    assert j6["result"]["scenario"] == "nominal" and j6["result"]["overall_pass"] is True


def test_path_traversal_blocked(live):
    base = live["base"]
    with pytest.raises(urllib.error.HTTPError) as ei:
        _get(base, "/files/../../pyproject.toml")
    assert ei.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as ei2:
        _get(base, "/api/report?path=../../pyproject.toml")
    assert ei2.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as ei3:
        _get(base, "/api/audit?path=../../pyproject.toml")
    assert ei3.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as ei4:
        _get(base, "/api/jobs/deadbeef")
    assert ei4.value.code == 404
