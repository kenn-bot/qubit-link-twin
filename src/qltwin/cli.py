"""命令行入口：``qltwin link|qubit|workflow|replay|verify-audit|all|ui``。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .workflow import run_test


def _cmd_link(args) -> int:
    from .link_study import run_link_study
    cfg = load_config(args.config)
    s = run_link_study(cfg, args.out)
    ro, xy = s["readout"], s["xy"]
    f = ro["fit"]
    print(f"[link] 读出链整链 S21：带外 {ro['s21_db_off_resonance']:+.2f} dB，谐振处 {ro['s21_db_min']:+.2f} dB")
    print(f"[link] 拟合：fr = {f['fr_hz']/1e9:.6f} GHz, Ql = {f['ql']:.1f}, Qi = {f['qi']:.0f}, Qc = {f['qc']:.0f}, "
          f"κ/2π = {f['kappa_hz']/1e6:.3f} MHz, 陷波 {f['notch_depth_db']:.2f} dB, 残差 {f['fit_rms_db']:.4f} dB")
    print(f"[link] 拟合误差：Δfr = {ro['fit_error']['fr_hz']:+.1f} Hz, ΔQi/Qi = {ro['fit_error']['qi_rel']*100:+.3f}%, "
          f"ΔQc/Qc = {ro['fit_error']['qc_rel']*100:+.3f}%")
    for label, c in xy["cases"].items():
        print(f"[link] XY 链 [{label}]：VSWR@7GHz = {c['vswr_at_f_op']:.3f}，源端口反射功率(0 dBm 源) = "
              f"{c['p_back_at_source_dbm']:+.2f} dBm，到比特面损耗 {c['path_loss_source_to_qubit_db']:.2f} dB")
    print(f"[link] 图：{args.out}/figures/s21_resonance.png, vswr_mismatch.png, s11_xy.png, stage_power_profile.png")
    return 0


def _cmd_qubit(args) -> int:
    from .qubit_study import run_qubit_study
    cfg = load_config(args.config)
    s = run_qubit_study(cfg, args.out)
    print(f"[qubit] Rabi：f_R = {s['rabi']['fit']['freq_mhz']:.4f} MHz（输入 {s['rabi']['truth_mhz']} MHz），"
          f"t_π = {s['rabi']['t_pi_ns']:.2f} ns，R² = {s['rabi']['fit']['r2']:.6f}，|2⟩ 泄漏峰值 {s['rabi']['max_leakage_to_level2']:.2e}")
    print(f"[qubit] Ramsey(QuTiP)：失谐 {s['ramsey']['fit']['freq_mhz']:.4f} MHz（输入 {s['ramsey']['truth_detuning_mhz']}），"
          f"T2* = {s['ramsey']['t2star_fit_us']:.4f} µs（输入 {s['ramsey']['t2star_input_us']}），R² = {s['ramsey']['fit']['r2']:.5f}")
    print(f"[qubit] T1：{s['t1']['fit']['t1_us']:.3f} µs（输入 {s['t1']['truth_us']}），R² = {s['t1']['fit']['r2']:.6f}")
    print(f"[qubit] Ramsey(Qiskit)：失谐 {s['qiskit_ramsey']['fit']['freq_mhz']:.4f} MHz（输入 {s['qiskit_ramsey']['truth_detuning_mhz']}），"
          f"误差 {s['qiskit_ramsey']['detuning_error_khz']:+.1f} kHz，shots = {s['qiskit_ramsey']['shots']}")
    r = s["readout"]
    print(f"[qubit] 色散读出：χ/2π = {r['chi_mhz']:.3f} MHz，κ/2π = {r['kappa_mhz']:.2f} MHz，χ/κ = {r['chi_over_kappa']:.3f}，"
          f"n̄ = {r['nbar_demo']:g} 时 |Δα| = {r['separation']:.3f}，保真度 {r['fidelity_demo']:.4f}")
    print(f"[qubit] 图：{args.out}/figures/rabi_fit.png, ramsey_fit.png, t1_decay.png, qiskit_ramsey_fit.png, readout_iq.png, readout_fidelity.png")
    return 0


def _print_run(res) -> None:
    print(f"[workflow] === {res.scenario} ({res.run_id}) ===")
    print(f"[workflow] 仪器：{res.instrument_idn}；SCPI 交互 {res.scpi_commands} 条 → {res.scpi_trace}")
    if res.fit is not None:
        f = res.fit
        print(f"[workflow] 拟合：fr = {f.fr_hz/1e9:.6f} GHz, Ql = {f.ql:.1f}, Qi = {f.qi:.0f}, Qc = {f.qc:.0f}, "
              f"陷波 {f.notch_depth_db:.2f} dB, 残差 {f.fit_rms_db:.4f} dB")
        bad = [j.criterion for j in res.judgements if not j.ok]
        print(f"[workflow] 判定：{'全部合格' if res.overall_pass else '不合格 → ' + '、'.join(bad)}")
    else:
        print("[workflow] 自检联锁：未扫频")
    print(f"[workflow] 诊断：{res.diagnosis[0]}")
    if res.trip:
        t = res.trip
        print(f"[workflow] 联锁：触发于 {t['stage']}（{t['reason']}）；仪器回读 status={t['instrument_status']} "
              f"output={t['output_on']} power={t['power_dbm']:.1f} dBm；加功率被拒={bool(t.get('refusal'))}")
    else:
        print("[workflow] 联锁：爬坡全程未触发")
    print(f"[workflow] 爬坡档位：{len(res.ramp_steps)}；审计：{res.audit_verify.get('n')} 条，链校验 ok={res.audit_verify.get('ok')}")
    print(f"[workflow] 报告：{res.report_path}")
    for name, p in res.figures.items():
        print(f"[workflow] 图[{name}]：{p}")


def _cmd_workflow(args) -> int:
    cfg = load_config(args.config)
    scenarios = list(cfg["scenarios"]) if args.scenario == "all" else [args.scenario]
    for sc in scenarios:
        res = run_test(cfg, sc, args.out)
        _print_run(res)
    return 0


def _cmd_replay(args) -> int:
    """用录制的 SCPI 轨迹离线回放重跑同一个场景（不连 mock 的"物理"，只放录音）。"""
    from .instruments.transport import ReplayTransport
    cfg = load_config(args.config)
    trace = str(Path(args.trace).resolve())
    res = run_test(cfg, args.scenario, args.out, transport_factory=lambda cfg_sc: ReplayTransport(trace))
    _print_run(res)
    print(f"[replay] 回放轨迹：{trace}（{res.scpi_commands} 条指令全部匹配）")
    return 0


def _cmd_verify(args) -> int:
    from .safety.audit import verify_audit_log
    p = Path(args.path)
    files = sorted(p.glob("*.jsonl")) if p.is_dir() else [p]
    if not files:
        print(f"[verify-audit] 没找到 .jsonl：{p}")
        return 2
    rc = 0
    for f in files:
        v = verify_audit_log(f)
        print(f"[verify-audit] {f.name}: ok={v['ok']} n={v['n']} reason={v['reason']} last_hash={str(v['last_hash'])[:16]}…")
        rc = rc or (0 if v["ok"] else 1)
    return rc


def _cmd_all(args) -> int:
    from .link_study import run_link_study
    from .qubit_study import run_qubit_study
    from .safety.audit import verify_audit_log

    cfg = load_config(args.config)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    link = run_link_study(cfg, out)
    qubit = run_qubit_study(cfg, out)
    runs = {}
    for sc in cfg["scenarios"]:
        res = run_test(cfg, sc, out)
        _print_run(res)
        runs[sc] = res.summary_dict()

    verify = {p.name: verify_audit_log(p) for p in sorted((out / "audit").glob("*.jsonl"))}
    ok = all(v["ok"] for v in verify.values())
    summary = {
        "link": {k: v for k, v in link.items() if k != "readout"},
        "qubit": qubit,
        "runs": runs,
        "audit_verify": verify,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"[all] 审计日志 {len(verify)} 个，全部校验通过 = {ok}")
    print(f"[all] 汇总：{out / 'summary.json'}")
    return 0 if ok else 1


def _cmd_ui(args) -> int:
    """本地可视化操作台（浏览器里的参数面板 + 实时闭环测试台 + 审计/报告查看）。"""
    from .webui import serve
    serve(out_dir=args.out, config_path=args.config, host=args.host, port=args.port,
          open_browser=not args.no_open)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qltwin", description="量子比特测控链路数字孪生与自动化表征原型")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--out", default="outputs", help="输出目录（默认 outputs）")
        sp.add_argument("--config", default=None, help="配置文件路径（默认用包内 default_config.json）")

    sp = sub.add_parser("link", help="纯仿真：链路 S 参数 / VSWR / 反射功率")
    common(sp)
    sp.set_defaults(func=_cmd_link)

    sp = sub.add_parser("qubit", help="纯仿真：Rabi / Ramsey / T1 / 色散读出 + 拟合")
    common(sp)
    sp.set_defaults(func=_cmd_qubit)

    sp = sub.add_parser("workflow", help="闭环：自检→扫频→拟合→判定→诊断→爬坡→联锁→报告")
    common(sp)
    sp.add_argument("--scenario", default="all", help="场景名或 all")
    sp.set_defaults(func=_cmd_workflow)

    sp = sub.add_parser("replay", help="用录制的 SCPI 轨迹离线回放重跑")
    common(sp)
    sp.add_argument("--trace", required=True, help="traces/*.scpi.jsonl 文件")
    sp.add_argument("--scenario", default="nominal")
    sp.set_defaults(func=_cmd_replay)

    sp = sub.add_parser("verify-audit", help="校验审计日志哈希链")
    sp.add_argument("path", help=".jsonl 文件或 audit 目录")
    sp.set_defaults(func=_cmd_verify)

    sp = sub.add_parser("all", help="一键跑全部并出汇总")
    common(sp)
    sp.set_defaults(func=_cmd_all)

    sp = sub.add_parser("ui", help="本地可视化操作台（浏览器界面，仅监听本机）")
    common(sp)
    sp.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    sp.add_argument("--port", type=int, default=8765, help="端口（默认 8765，被占用自动往后找）")
    sp.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    sp.set_defaults(func=_cmd_ui)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
