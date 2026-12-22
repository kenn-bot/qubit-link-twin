"""测试报告（Markdown）：结论 → 判定 → 诊断 → 联锁 → 审计 → 局限。

报告只读 ``TestResult`` 和落盘的审计日志，不依赖仪器/后端 —— 换任何后端生成的报告格式一致。
"""
from __future__ import annotations

import math
import os
from pathlib import Path

from .safety.audit import read_audit_log

_EVENT_CN = {
    "run_start": "开始运行（记录限值、场景、仪器 IDN）",
    "self_check": "安全自检（最低功率 + 工作频点读 VSWR）",
    "sweep_complete": "扫频完成",
    "fit_result": "谐振腔拟合",
    "judgement": "合格判定",
    "diagnosis": "规则式诊断",
    "ramp_start": "功率爬坡开始",
    "limit_check": "限值检查",
    "interlock_triggered": "联锁触发",
    "interlock_latched": "联锁锁存确认（回读仪器）",
    "interlock_latch_failed": "联锁锁存失败",
    "power_change_refused": "加功率被拒（-222）",
    "interlock_bypass_detected": "联锁绕过告警",
    "ramp_completed_no_trip": "爬坡完成未触发联锁",
    "report_generated": "报告生成",
    "run_end": "运行结束",
    "interlock_reset_by_operator": "操作员复位联锁",
}


def _rel(target: str, report_dir: Path) -> str:
    try:
        return os.path.relpath(target, report_dir).replace("\\", "/")
    except Exception:
        return target


def _event_digest(rec: dict) -> str:
    ev = rec.get("event", "")
    if ev == "limit_check":
        viol = rec.get("violations") or []
        return f"stage={rec.get('stage')} ok={rec.get('ok')}" + (f" 违规={','.join(viol)}" if viol else "")
    if ev == "interlock_triggered":
        return f"{rec.get('reason')}"
    if ev == "interlock_latched":
        return f"status={rec.get('instrument_status')} output={rec.get('output_on')} power={rec.get('power_dbm'):.1f} dBm"
    if ev == "power_change_refused":
        return f"尝试 {rec.get('attempted_power_dbm')} dBm → {rec.get('error')}"
    if ev == "fit_result":
        return f"fr={rec.get('fr_hz', 0)/1e9:.6f} GHz, Ql={rec.get('ql', 0):.0f}, Qi={rec.get('qi', 0):.0f}, Qc={rec.get('qc', 0):.0f}"
    if ev == "judgement":
        bad = [r["criterion"] for r in rec.get("rows", []) if not r.get("ok")]
        return f"overall_pass={rec.get('overall_pass')}" + (f" 不合格: {','.join(bad)}" if bad else "")
    if ev == "self_check":
        return f"ok={rec.get('ok')}, VSWR={rec.get('vswr_source', float('nan')):.3f}, P={rec.get('p_start_dbm')} dBm"
    if ev == "sweep_complete":
        return f"{rec.get('n_points')} 点, S21 ∈ [{rec.get('s21_min_db', 0):.1f}, {rec.get('s21_max_db', 0):.1f}] dB"
    if ev == "diagnosis":
        items = rec.get("items") or []
        return (items[0][:48] + "…") if items and len(items[0]) > 48 else (items[0] if items else "")
    if ev == "report_generated":
        return f"{Path(str(rec.get('report_md', ''))).name}"
    if ev == "run_start":
        return f"instrument={rec.get('instrument')}"
    return ""


def _collapse_ok_checks(records: list[dict], min_run: int = 4) -> list[dict]:
    """把连续的成功 limit_check 压成一行（审计日志本身不压缩，只是报告里好读）。"""
    out: list[dict] = []
    i = 0
    n = len(records)
    while i < n:
        r = records[i]
        if r.get("event") == "limit_check" and r.get("ok"):
            j = i
            while j + 1 < n and records[j + 1].get("event") == "limit_check" and records[j + 1].get("ok"):
                j += 1
            if j - i + 1 >= min_run:
                out.append({"seq_from": r["seq"], "seq_to": records[j]["seq"], "ts": r.get("ts", ""),
                            "stage_from": r.get("stage"), "stage_to": records[j].get("stage"),
                            "count": j - i + 1, "_range": True})
                i = j + 1
                continue
        out.append(r)
        i += 1
    return out


def render_markdown(result, out_dir: str | Path) -> str:
    out = Path(out_dir)
    report_dir = out / "reports"
    L: list[str] = []
    A = L.append

    # ---------------- 头部 ----------------
    A(f"# 读出链路自动化测试报告 · `{result.scenario}`")
    A("")
    A(f"> {result.description}")
    A("")
    A("| 项目 | 值 |")
    A("|---|---|")
    A(f"| run_id | `{result.run_id}` |")
    A(f"| 开始 / 结束 (UTC) | {result.started_at} / {result.finished_at} |")
    A(f"| 仪器 | `{result.instrument_idn}` |")
    A(f"| 工作频点 f_op | {result.f_op_hz/1e9:.6f} GHz |")
    A(f"| 扫频 | {result.calibration.freq_hz[0]/1e9:.3f} – {result.calibration.freq_hz[-1]/1e9:.3f} GHz，{len(result.calibration.freq_hz)} 点 |")
    A(f"| SCPI 交互条数 | {result.scpi_commands}（录制于 `{Path(result.scpi_trace).name}`，可离线回放） |")
    A("")

    # ---------------- 1. 结论 ----------------
    A("## 1. 结论")
    A("")
    if result.fit is None:
        A(f"- **未执行扫频与拟合**：安全自检阶段即触发联锁（{result.trip['reason'] if result.trip else '—'}）。")
    else:
        f = result.fit
        A(f"- 谐振腔拟合：**fr = {f.fr_hz/1e9:.6f} GHz**，有载 Ql = {f.ql:.0f}（κ/2π = {f.kappa_hz/1e6:.3f} MHz），"
          f"Qi = {f.qi:.0f}，Qc = {f.qc:.0f}，陷波 {f.notch_depth_db:.2f} dB，拟合残差 {f.fit_rms_db:.4f} dB。")
        bad = [j.criterion for j in result.judgements if not j.ok]
        A(f"- 指标判定：**{'全部合格' if result.overall_pass else '不合格（' + '、'.join(bad) + '）'}**。")
    if result.trip:
        t = result.trip
        A(f"- 安全联锁：**已触发并锁存** —— 阶段 `{t['stage']}`，原因：{t['reason']}。"
          f"仪器回读：状态 `{t['instrument_status']}`、输出 `{'ON' if t['output_on'] else 'OFF'}`、功率 `{t['power_dbm']:.1f} dBm`；"
          f"随后尝试加功率被拒（`{t['refusal']['error'] if t.get('refusal') else '—'}`）。")
    else:
        A("- 安全联锁：爬坡全程未触发（所有档位均在限值内）。")
    A(f"- 审计日志：`{Path(result.audit_path).name}`，{result.audit_verify.get('n', '?')} 条记录，"
      f"哈希链校验 **{'通过' if result.audit_verify.get('ok') else '失败'}**。")
    A("")

    # ---------------- 2. 扫频与拟合 ----------------
    A("## 2. 扫频与谐振腔拟合")
    A("")
    if result.fit is None:
        A("联锁在扫频之前触发，本阶段未执行（联锁后不再施加射频激励）。")
        A("")
    else:
        f = result.fit
        A("整链 S21 的复模型：`S21(f) = A·10^(s(f−f_ref)/1e9/20)·exp(j(φ0 − 2πfτ))·[1 − a/(1 + 2j·Ql·(f−fr)/fr)]`，"
          "其中 `a = Ql/Qc`，`Ql = Qi/(1+g)`，`g = Qi/Qc`；谐振处 `|S21| = 1/(1+g)`、`|S11| = g/(1+g)`。")
        A("")
        A("| 参数 | 拟合值 | 说明 |")
        A("|---|---|---|")
        A(f"| fr | {f.fr_hz/1e9:.6f} GHz | 谐振中心频率 |")
        A(f"| Ql | {f.ql:.1f} | 有载品质因数 = Qi/(1+g) |")
        A(f"| Qi | {f.qi:.1f} | 内禀（损耗）品质因数 |")
        A(f"| Qc | {f.qc:.1f} | 耦合品质因数 |")
        A(f"| κ/2π | {f.kappa_hz/1e6:.4f} MHz | 线宽（FWHM）= fr/Ql |")
        A(f"| 陷波深度 | {f.notch_depth_db:.3f} dB | 谐振处相对带外的跌幅 = 20log10(1+g) |")
        A(f"| 谐振处 \\|S11\\| | {f.s11_at_resonance:.4f} | g/(1+g)；谐振时 **{100*f.s11_at_resonance**2:.1f}% 的入射功率被反射**（过耦合 hanger 的常态） |")
        A(f"| 链路增益 A | {f.gain:.4f}（{20*math.log10(max(f.gain,1e-15)):+.2f} dB） | 含输入链、输出链与放大器 |")
        A(f"| 增益斜率 s | {f.gain_slope_db_per_ghz:+.3f} dB/GHz | 吸收线缆损耗随频率的倾斜（参考 {f.f_ref_hz/1e9:.3f} GHz） |")
        A(f"| 固定相移 φ0 | {f.phase0_rad % (2*math.pi):+.4f} rad（mod 2π） | 展开相位 {f.phase0_rad:+.2f} rad |")
        A(f"| 线缆时延 τ | {f.delay_ns:.3f} ns | 由带外相位斜率拟合 |")
        A(f"| 拟合残差 | RMS {f.fit_rms_db:.4f} dB / 最大 {f.fit_max_db:.4f} dB | \\|S21\\| 的 dB 域残差 |")
        A(f"| 迭代次数 | {f.nfev} | converged={f.converged} |")
        A("")
        if "s21_fit" in result.figures:
            A(f"![S21 与拟合]({_rel(result.figures['s21_fit'], report_dir)})")
            A("")
        if "sweep_csv" in result.data_files:
            A(f"数据：`{_rel(result.data_files['sweep_csv'], report_dir)}`（f, S21 dB, S21 相位, 模型 dB）")
            A("")

    # ---------------- 3. 合格判定 ----------------
    A("## 3. 合格判定")
    A("")
    if result.judgements:
        A("| 判据 | 实测 | 规格 | 结果 | 备注 |")
        A("|---|---|---|---|---|")
        for j in result.judgements:
            val = j.display or (j.value if isinstance(j.value, str) else f"{j.value:.4g}")
            A(f"| {j.criterion} | {val} | {j.target} | {'✅ 合格' if j.ok else '❌ 不合格'} | {j.message} |")
    else:
        A("未进入判定阶段（自检联锁）。")
    A("")

    # ---------------- 4. 诊断 ----------------
    A("## 4. 诊断")
    A("")
    for m in result.diagnosis or ["（无）"]:
        A(f"- {m}")
    A("")

    # ---------------- 5. 安全联锁 ----------------
    A("## 5. 安全联锁")
    A("")
    lim = result.limits
    A("| 规则 | 被测量 | 阈值 |")
    A("|---|---|---|")
    A(f"| VSWR_SOURCE | 源端口 VSWR | ≤ {lim['vswr_source_max']} |")
    A(f"| P_FORWARD_SAMPLE | 样品面前向功率 | ≤ {lim['p_forward_sample_max_dbm']} dBm |")
    A(f"| P_REFLECTED_SAMPLE | 样品面反射功率 | ≤ {lim['p_reflected_sample_max_dbm']} dBm |")
    A("")
    if result.self_check:
        A("**自检（最低功率、工作频点）**  ")
        sc = result.self_check
        A(f"P_src = {sc['p_source_dbm']} dBm，VSWR = {sc['readings']['vswr_source']:.4f}，"
          f"P_fwd@sample = {sc['readings']['p_forward_sample_dbm']:.2f} dBm，"
          f"P_ref@sample = {sc['readings']['p_reflected_sample_dbm']:.2f} dBm → "
          f"**{'通过' if sc['ok'] else '未通过'}**")
        A("")
    if result.ramp_steps:
        A("**功率爬坡**（每档：设功率 → 读 VSWR/S21 → 孪生换算样品面功率 → 判限值）")
        A("")
        A("| # | P_src (dBm) | VSWR | S21 实测 (dB) | P_fwd@样品 (dBm) | P_ref@样品 (dBm) | \\|Γ\\| 估计 | 模型残差 (dB) | 结果 |")
        A("|---|---|---|---|---|---|---|---|---|")
        for s in result.ramp_steps:
            mark = "✅" if s.ok else f"❌ 触发联锁（{','.join(s.violations)}）"
            A(f"| {s.index} | {s.p_source_dbm:g} | {s.vswr_source:.4f} | {s.s21_meas_db:.3f} | {s.p_forward_sample_dbm:.2f} | "
              f"{s.p_reflected_sample_dbm:.2f} | {s.gamma_abs_est:.4f} | {s.model_residual_db:+.3f} | {mark} |")
        A("")
        if "power_ramp" in result.figures:
            A(f"![功率爬坡与联锁]({_rel(result.figures['power_ramp'], report_dir)})")
            A("")
    if result.trip:
        t = result.trip
        A("**联锁动作与回读**")
        A("")
        A(f"1. 触发阶段：`{t['stage']}`；违规规则：" + "；".join(f"`{v['rule']}` 实测 {v['value']:.4g} > 阈值 {v['limit']:.4g}" for v in t["violations"]))
        A(f"2. 下发 `OUTP:INT:TRIP` → 仪器回读：状态 `{t['instrument_status']}`，输出 `{'ON' if t['output_on'] else 'OFF'}`，功率 `{t['power_dbm']:.1f} dBm`（最小档）")
        if t.get("refusal"):
            A(f"3. 尝试继续加功率到 {t['refusal']['attempted_power_dbm']:g} dBm → 被拒：`{t['refusal']['error']}`（错误类型 {t['refusal']['error_type']}）")
        A(f"4. 当前状态：`{t['state']}`（锁存，不自动恢复；需操作员显式 `OUTP:INT:RESET`）")
        A("")
    elif result.ramp_steps:
        A("爬坡到最高档仍未触发联锁。")
        A("")

    # ---------------- 6. 审计日志 ----------------
    A("## 6. 审计日志")
    A("")
    av = result.audit_verify
    A(f"- 文件：`{Path(result.audit_path).name}`（相对 `outputs/audit/`）")
    A(f"- 记录数：{av.get('n')}，哈希链校验：**{'通过' if av.get('ok') else '失败'}**（{av.get('reason')}）")
    A(f"- 链尾哈希：`{av.get('last_hash')}`")
    A("- 每条记录含 `seq / ts / run_id / event / … / prev_hash / hash`；`hash = SHA256(规范化JSON(去掉 hash 的整条记录))`。改任何一条，后续链全断。")
    A("")
    try:
        records = read_audit_log(result.audit_path)
    except Exception:
        records = []
    if records:
        A("| seq | 时间 (UTC) | 事件 | 摘要 |")
        A("|---|---|---|---|")
        rows = _collapse_ok_checks(records)
        for r in rows:
            if r.get("_range"):
                A(f"| {r['seq_from']}–{r['seq_to']} | {r.get('ts', '')[11:23]} | `limit_check`（限值检查） | "
                  f"{r['count']} 档连续检查全部通过（stage={r['stage_from']} … {r['stage_to']}） |")
            else:
                A(f"| {r.get('seq')} | {r.get('ts', '')[11:23]} | `{r.get('event')}` ({_EVENT_CN.get(r.get('event'), '')}) | {_event_digest(r)} |")
        A("")

    # ---------------- 7. 说明与局限 ----------------
    A("## 7. 说明与局限")
    A("")
    A("- 仪器为**离线 mock**：读数 = 链路模型（含故障场景）+ 固定种子噪声；不是实测数据。换真机只需替换 transport（见 `docs/真实台架接入.md`）。")
    A("- 样品面功率是**孪生换算值**：`P_fwd = P_src + 20log10|T_in(f)|`（`T_in` 来自健康链路的直通标定），`P_ref = P_fwd·|S11_model(f)|²`（`S11` 来自拟合参数）。台架上并不存在直接测样品面功率的表。")
    A("- 阈值是**工程政策值**（`limits` 配置项），依据见 `docs/安全阈值依据.md`；不是器件绝对极限，真实台架应按器件规格标定。")
    A("- 模型简化清单见 `docs/仿真与简化清单.md`。")
    A("")
    return "\n".join(L) + "\n"


def write_report(result, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    path = out / "reports" / f"{result.run_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(result, out), encoding="utf-8")
    return path
