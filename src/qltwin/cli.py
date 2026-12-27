"""命令行入口：``qltwin link|qubit|workflow|analyze|station|replay|verify-audit|all|ui``。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .workflow import _json_finite, run_test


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
        if bad:
            verdict = "不合格 → " + "、".join(bad)
        elif res.guarded_mode and res.guard_rejections:
            verdict = "预防保护提前停止（判定项均合格，未走到最高档）"
        else:
            verdict = "全部合格"
        print(f"[workflow] 判定：{verdict}")
    else:
        print("[workflow] 自检保护停止，未扫频" if res.guarded_mode else "[workflow] 自检联锁：未扫频")
    print(f"[workflow] 诊断：{res.diagnosis[0]}")
    if res.trip:
        t = res.trip
        print(f"[workflow] 联锁：触发于 {t['stage']}（{t['reason']}）；仪器回读 status={t['instrument_status']} "
              f"output={t['output_on']} power={t['power_dbm']:.1f} dBm；加功率被拒={bool(t.get('refusal'))}")
    elif res.guarded_mode:
        print("[workflow] 联锁：硬件联锁未触发（预防保护模式，拒绝不锁存）")
    else:
        print("[workflow] 联锁：爬坡全程未触发")
    print(f"[workflow] 爬坡档位：{len(res.ramp_steps)}；审计：{res.audit_verify.get('n')} 条，链校验 ok={res.audit_verify.get('ok')}")
    if res.guarded_mode:
        print(f"[workflow] 保护模式：受保护（--guarded）；预防拒绝 {len(res.guard_rejections)} 条，"
              f"硬件联锁锁存={'有' if res.trip else '无'}；退出关断确认="
              f"{'OK' if (res.shutdown_report or {}).get('output_confirmed_off') else '未确认/失败'}")
        for rej in res.guard_rejections:
            print(f"[workflow] 预防拒绝：{rej['stage']} / {rej['phase']} / {rej['power_command']} / {rej['reason']} → {rej['message']}")
    else:
        print("[workflow] 保护模式：经典联锁（默认；预防保护未启用）")
    if res.readout_compare:
        rc = res.readout_compare
        off = {r["offset_mhz"]: r for r in rc["rows"]}
        c0 = off.get(0.0, {})
        c12 = off.get(12.0, {})
        print(f"[workflow] 读出对照（固定驱动 ε={rc['drive_mhz']:.4f} MHz，非实测保真度）："
              f"定频 |Δα| 0 MHz={c0.get('fixed_separation', float('nan')):.4f} → +12 MHz="
              f"{c12.get('fixed_separation', float('nan')):.4f}；跟踪 +12 MHz="
              f"{c12.get('tracked_separation', float('nan')):.4f}（√光子数）")
    print(f"[workflow] 报告：{res.report_path}")
    for name, p in res.figures.items():
        print(f"[workflow] 图[{name}]：{p}")


def _cmd_workflow(args) -> int:
    cfg = load_config(args.config)
    scenarios = list(cfg["scenarios"]) if args.scenario == "all" else [args.scenario]
    for sc in scenarios:
        res = run_test(cfg, sc, args.out, guarded=args.guarded)
        _print_run(res)
    return 0


def _cmd_analyze(args) -> int:
    """本地 .s2p 文件分析：读 S21 + 调用现有 fit_resonator（离线，不接仪器，无内置实测）。"""
    from .touchstone import TouchstoneError, analyze_touchstone, read_touchstone

    try:
        data = read_touchstone(args.file)
        fit = analyze_touchstone(args.file, f_center_guess=args.f_center_guess)
    except TouchstoneError as exc:
        print(f"[analyze] 拒绝：{exc}", file=sys.stderr)
        return 2

    # 落在 <out>/tmp/analyze/（.gitignore 已忽略），避免污染已跟踪的 outputs/reports/
    out = Path(args.out) / "tmp" / "analyze"
    out.mkdir(parents=True, exist_ok=True)
    payload = _json_finite({
        "source": str(Path(args.file).resolve()),
        "data_source": "本地 .s2p 文件（合成夹具或用户提供；本命令不下载、不内置实测数据）",
        "scope": "仅支持单行九列 .s2p / S 参数 / MA、RI、DB 子集",
        "n_points": len(data),
        "frequency_unit": data.frequency_unit,
        "data_format": data.data_format,
        "freq_start_hz": float(data.freq_hz[0]),
        "freq_stop_hz": float(data.freq_hz[-1]),
        "z0_port1_ohm": data.z0_ohm,
        "z0_note": "z0_ohm 为第一端口参考阻抗；不同端口阻抗未分别展示",
        "s21_direction": "S21 = 端口1入射→端口2输出（network.s[:,1,0]），未与 S12 转置",
        "s21_first": [float(data.s21[0].real), float(data.s21[0].imag)],
        "s12_first": [float(data.s12[0].real), float(data.s12[0].imag)],
        "fit": fit.to_dict(),
        "hardware_verified": False,
    })
    path = out / f"analyze-{Path(args.file).stem}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(f"[analyze] 文件：{args.file}｜{len(data)} 点｜频率 {data.freq_hz[0]/1e9:.6f}–{data.freq_hz[-1]/1e9:.6f} GHz"
          f"｜{data.frequency_unit.upper()} {data.data_format.upper()}｜Z0(端口1) = {data.z0_ohm:g} Ω")
    print(f"[analyze] 方向：S21 = 端口1入射→端口2输出（未与 S12 转置）；"
          f"首点 S21 = {data.s21[0]:.5g}，S12 = {data.s12[0]:.5g}")
    print(f"[analyze] 拟合：fr = {fit.fr_hz/1e9:.6f} GHz, Ql = {fit.ql:.1f}, Qi = {fit.qi:.0f}, Qc = {fit.qc:.0f}, "
          f"κ/2π = {fit.kappa_hz/1e6:.3f} MHz, 陷波 {fit.notch_depth_db:.2f} dB, 残差 {fit.fit_rms_db:.4f} dB")
    print(f"[analyze] 结果：{path}（离线解析/拟合，非实测验证）")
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
    (out / "summary.json").write_text(
        json.dumps(_json_finite(summary), ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(f"[all] 审计日志 {len(verify)} 个，全部校验通过 = {ok}")
    print(f"[all] 汇总：{out / 'summary.json'}")
    return 0 if ok else 1


def _cmd_station(args) -> int:
    """CLI entry for offline scenarios and verified trace replay only."""
    from .station.model import Profile
    from .station.runs import demo, replay

    root = Path(args.out) / "station"
    try:
        if args.replay:
            if args.profile:
                raise ValueError("回放使用原始参数，不接受新配置")
            result = replay(root, args.replay, desktop=True)
        else:
            profile = (Profile.parse(json.loads(Path(args.profile).read_text(encoding="utf-8-sig")))
                       if args.profile else Profile())
            result = demo(root, profile, args.demo or "normal")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[station] {exc}", file=sys.stderr)
        return 2
    print(json.dumps({k: result[k] for k in ("run_id", "mode", "case", "replay", "status", "trigger",
                                              "metrics", "findings", "audit_hash")},
                     ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _cmd_ui(args) -> int:
    """本地可视化操作台（浏览器里的参数面板 + 实时闭环测试台 + 审计/报告查看）。"""
    from .webui import serve
    serve(out_dir=args.out, config_path=args.config, host=args.host, port=args.port,
          open_browser=not args.no_open)
    return 0


def build_parser() -> argparse.ArgumentParser:
    from .station.demo import CASES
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
    sp.add_argument("--guarded", action="store_true", default=None,
                    help="启用受保护预防模式（预测超限前拒绝下发；退出关断并回读原始 OUTP?）；不传则取配置 interlock.guarded_default")
    sp.set_defaults(func=_cmd_workflow)

    sp = sub.add_parser("analyze", help="读取本地 .s2p 文件并拟合谐振腔（离线，不接仪器）")
    common(sp)
    sp.add_argument("file", help="本地 2 端口 .s2p 文件路径")
    sp.add_argument("--f-center-guess", type=float, default=None, help="拟合中心频率初值（Hz，可选）")
    sp.set_defaults(func=_cmd_analyze)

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

    sp = sub.add_parser("station", help="双仪器离线演练或记录回放，不连接仪器")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("--demo", choices=list(CASES), help="合成场景，默认 normal")
    group.add_argument("--replay", metavar="RUN_ID", help="校验后按原始指令离线回放")
    sp.add_argument("--profile", help="演练参数 JSON 文件")
    sp.add_argument("--out", default="outputs", help="结果根目录，记录放在 station 子目录内")
    sp.set_defaults(func=_cmd_station)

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
