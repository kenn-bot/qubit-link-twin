"""闭环测试流程：自检 → 扫频 → 拟合 → 判合格 → 诊断 → 功率爬坡 → 联锁 → 报告。

流程对仪器后端一无所知：只通过 :class:`~qltwin.instruments.rack.ReadoutRack` 的
SCPI 收发干活。离线 mock 与真机 PyVISA 走的是同一段代码。

安全设计（每一层都独立成立）：

1. **先自检再扫频**：输出打开后在最低功率、工作频点读一次 VSWR，超限立即联锁，不再扫频；
2. **每一步都判**：爬坡每一档都做一次 :func:`evaluate_limits`，读数入审计日志；
3. **触发即锁存**：联锁把功率打到最小、关输出、锁存，并**回读仪器确认**；
4. **锁存后验证"加功率被拒"**：主动再设一次功率，必须收到 ``-222`` 拒绝才算闭环；
5. **全程哈希链审计**：任何一个数字都能追到当时的读数和规则。
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .chains import ReadoutCalibration, readout_calibration
from .config import ramp_setpoints, scenario_config
from .instruments import InterlockActive, ReadoutRack, RecordingTransport, make_mock_transport
from .plotting import plot_power_ramp, plot_resonator_fit
from .qubit_sim import dispersive_shift_ghz, readout_sim
from .resonator_fit import ResonatorFit, fit_resonator
from .safety import AuditLog, Readings, RuleResult, SafetyInterlock, SafetyLimits, verify_records
from .skrf_link import make_freq

__all__ = [
    "JudgementRow", "RampStep", "TestResult", "TwinEstimate", "TwinEstimator",
    "design_twin", "judge_resonance", "readout_fidelity_check", "diagnose", "run_test",
]


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass
class JudgementRow:
    criterion: str
    ok: bool
    value: float | str
    target: str
    message: str
    display: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RampStep:
    index: int
    p_source_dbm: float
    vswr_source: float
    s21_meas_db: float
    p_forward_sample_dbm: float
    p_reflected_sample_dbm: float
    gamma_abs_est: float
    model_residual_db: float
    ok: bool
    violations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TwinEstimate:
    gamma_abs: float
    p_forward_sample_dbm: float
    p_reflected_sample_dbm: float
    s21_model_db: float


@dataclass
class TestResult:
    scenario: str
    description: str
    run_id: str
    started_at: str
    finished_at: str
    instrument_idn: str
    f_op_hz: float
    limits: dict
    calibration: ReadoutCalibration
    sweep_hz: np.ndarray | None = None
    s21_meas: np.ndarray | None = None
    fit: ResonatorFit | None = None
    s21_model: np.ndarray | None = None
    judgements: list[JudgementRow] = field(default_factory=list)
    overall_pass: bool = False
    diagnosis: list[str] = field(default_factory=list)
    self_check: dict = field(default_factory=dict)
    ramp_steps: list[RampStep] = field(default_factory=list)
    trip: dict | None = None
    trip_step_index: int | None = None
    sweep_executed: bool = True
    audit_path: str = ""
    audit_verify: dict = field(default_factory=dict)
    figures: dict = field(default_factory=dict)
    data_files: dict = field(default_factory=dict)
    report_path: str = ""
    report_json_path: str = ""
    scpi_trace: str = ""
    scpi_commands: int = 0

    def summary_dict(self) -> dict:
        """可 JSON 序列化的摘要（不含大数组）。"""
        d = {
            "scenario": self.scenario,
            "description": self.description,
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "instrument_idn": self.instrument_idn,
            "f_op_hz": self.f_op_hz,
            "limits": self.limits,
            "sweep_executed": self.sweep_executed,
            "fit": self.fit.to_dict() if self.fit else None,
            "judgements": [j.to_dict() for j in self.judgements],
            "overall_pass": self.overall_pass,
            "diagnosis": self.diagnosis,
            "self_check": self.self_check,
            "ramp_steps": [s.to_dict() for s in self.ramp_steps],
            "trip": self.trip,
            "trip_step_index": self.trip_step_index,
            "audit_path": self.audit_path,
            "audit_verify": self.audit_verify,
            "figures": self.figures,
            "report_path": self.report_path,
            "scpi_trace": self.scpi_trace,
            "scpi_commands": self.scpi_commands,
        }
        return d


# --------------------------------------------------------------------------- #
# 数字孪生：由拟合参数换算样品面功率
# --------------------------------------------------------------------------- #
class TwinEstimator:
    """把"源功率 + 谐振腔模型"换算成"样品面前向/反射功率"。

    * 前向：``P_fwd = P_src + 20log10|T_in(f)|`` —— ``T_in`` 来自直通标定的输入链路
    * 反射：``P_ref = P_fwd + 20log10|S11_model(f)|`` —— ``S11`` 由拟合出的 (fr, Qi, Qc) 算出
    * 同时给出模型预测的整链 |S21|（dB），供工作流算模型残差
    """

    def __init__(self, cal: ReadoutCalibration, fit: ResonatorFit):
        self.cal = cal
        self.fit = fit

    def estimate(self, p_source_dbm: float, f_hz: float) -> TwinEstimate:
        f = np.array([float(f_hz)])
        t_in = abs(self.cal.at(f_hz, "t_in"))
        gamma = abs(complex(self.fit.s11_sample(f)[0]))
        p_fwd = float(p_source_dbm) + 20.0 * np.log10(max(t_in, 1e-15))
        p_ref = p_fwd + 20.0 * np.log10(max(gamma, 1e-12))
        model_db = float(20.0 * np.log10(max(abs(complex(self.fit.model_full(f)[0])), 1e-15)))
        return TwinEstimate(gamma_abs=float(gamma), p_forward_sample_dbm=p_fwd,
                            p_reflected_sample_dbm=p_ref, s21_model_db=model_db)


def design_twin(cfg: dict) -> ResonatorFit:
    """由设计值（配置里的 fr/Qi/Qc）造一个"设计态"谐振腔模型，用于自检阶段还没有拟合结果时。"""
    rp = cfg["resonator"]
    fr, qi, qc = float(rp["fr_hz"]), float(rp["qi"]), float(rp["qc"])
    g = qi / qc
    ql = qi / (1.0 + g)
    return ResonatorFit(
        fr_hz=fr, qi=qi, qc=qc, ql=ql, kappa_hz=fr / ql, notch_depth_db=20.0 * np.log10(1.0 + g),
        gain=1.0, gain_slope_db_per_ghz=0.0, f_ref_hz=fr, phase0_rad=0.0, delay_ns=0.0, fit_rms_db=0.0, fit_max_db=0.0,
        converged=True, success=True, nfev=0,
    )


# --------------------------------------------------------------------------- #
# 判合格 / 诊断
# --------------------------------------------------------------------------- #
def readout_fidelity_check(fit: ResonatorFit, cfg: dict, readout: dict | None = None) -> dict:
    """比特仿真 → 闭环测试台的"读出快检"：用实测谐振腔参数 + 比特读出参数算单次读出保真度。

    * 谐振腔侧用**拟合值**：``fr``、``κ/2π = fr/Ql``（台架实测到什么就用什么）；
    * 比特侧用**比特仿真配置**：``f01``、``α``、耦合 ``g/2π``、读出光子数 ``n̄``；
    * 色散位移 ``χ/2π = g²α / (Δ(Δ+α))``，Δ = f01 − fr（二阶微扰，见 ``qubit_sim``）；
    * 指针态 + 外差散粒噪声蒙特卡洛 → 单次读出保真度 F（与比特页"色散读出"同一套算法与种子）。

    这样链路仿真（谐振腔）与比特仿真（g、n̄）任何一侧改了，闭环测试台的判定都会跟着变。
    """
    q = cfg["qubit"]
    ro = q["readout"]
    g_mhz = float(ro["g_mhz"])
    nbar = float(ro["nbar_demo"])
    chi_mhz = dispersive_shift_ghz(float(q["f01_ghz"]), float(fit.fr_hz) / 1e9,
                                   float(q["alpha_ghz"]), g_mhz * 1e-3) * 1e3
    kappa_mhz = float(fit.kappa_hz) / 1e6
    n_samples = int(ro.get("mc_samples", 20000))
    seed = int(cfg["meta"].get("seed", 0))
    if readout is not None and readout.get("chi_mhz") == chi_mhz and readout.get("kappa_mhz") == kappa_mhz \
            and readout.get("nbar") == nbar and readout.get("n_samples") == n_samples:
        return readout
    res, _, _ = readout_sim(chi_mhz, kappa_mhz, nbar, n_samples=n_samples, seed=seed)
    return {
        "fr_hz": float(fit.fr_hz), "kappa_mhz": kappa_mhz, "chi_mhz": float(chi_mhz),
        "g_mhz": g_mhz, "nbar": nbar, "f01_ghz": float(q["f01_ghz"]), "alpha_ghz": float(q["alpha_ghz"]),
        "separation": float(res.separation), "fidelity": float(res.fidelity_mc),
        "n_samples": int(res.n_samples), "seed": seed,
    }


def judge_resonance(fit: ResonatorFit, cfg: dict, readout: dict | None = None) -> list[JudgementRow]:
    """把拟合结果对照 ``resonance_spec`` 逐条判合格（含色散读出快检）。"""
    spec = cfg["resonance_spec"]
    target = float(spec["target_fr_hz"])
    tol = float(spec["fr_tolerance_hz"])
    df = fit.fr_hz - target
    rows = [
        JudgementRow("谐振中心频率 fr", abs(df) <= tol, fit.fr_hz, f"{target/1e9:.6f} GHz ± {tol/1e6:g} MHz",
                     f"实测 {fit.fr_hz/1e9:.6f} GHz，偏差 {df/1e6:+.3f} MHz", f"{fit.fr_hz/1e9:.6f} GHz"),
        JudgementRow("陷波深度", fit.notch_depth_db >= float(spec["min_notch_depth_db"]), fit.notch_depth_db,
                     f"≥ {spec['min_notch_depth_db']} dB", f"实测 {fit.notch_depth_db:.2f} dB（= 20log10(1+Qi/Qc)）",
                     f"{fit.notch_depth_db:.2f} dB"),
        JudgementRow("内禀品质因数 Qi", fit.qi >= float(spec["qi_min"]), fit.qi, f"≥ {spec['qi_min']:g}",
                     f"实测 Qi = {fit.qi:.0f}（Qc = {fit.qc:.0f}，Ql = {fit.ql:.0f}）", f"{fit.qi:.0f}"),
        JudgementRow("拟合残差 RMS", fit.fit_rms_db <= float(spec["fit_rms_max_db"]), fit.fit_rms_db,
                     f"≤ {spec['fit_rms_max_db']} dB", f"实测 {fit.fit_rms_db:.4f} dB（最大 {fit.fit_max_db:.4f} dB）",
                     f"{fit.fit_rms_db:.4f} dB"),
        JudgementRow("拟合收敛", bool(fit.converged and fit.success), "是" if (fit.converged and fit.success) else "否",
                     "收敛", f"nfev = {fit.nfev}", "是" if (fit.converged and fit.success) else "否"),
    ]
    min_fid = spec.get("min_readout_fidelity")
    if min_fid is not None and "qubit" in cfg:
        rc = readout_fidelity_check(fit, cfg, readout)
        fid = rc["fidelity"]
        ok = bool(np.isfinite(fid) and fid >= float(min_fid))
        rows.append(JudgementRow(
            "读出保真度（色散读出快检）", ok, fid, f"≥ {float(min_fid):.2f}",
            f"拟合 κ/2π = {rc['kappa_mhz']:.3f} MHz、χ/2π = {rc['chi_mhz']:+.3f} MHz（g/2π = {rc['g_mhz']:g} MHz，"
            f"n̄ = {rc['nbar']:g}）→ 单次读出保真度 {fid:.3f}",
            f"{fid:.3f}",
        ))
    return rows


def diagnose(fit: ResonatorFit, judgements: list[JudgementRow], cfg: dict, f_op_hz: float,
             readout: dict | None = None) -> list[str]:
    """规则式诊断：把不合格的判据翻译成人能看懂的"哪里坏了、为什么"。"""
    msgs: list[str] = []
    spec = cfg["resonance_spec"]
    target = float(spec["target_fr_hz"])
    delta = fit.fr_hz - target
    if abs(delta) > float(spec["fr_tolerance_hz"]):
        side = "偏高" if delta > 0 else "偏低"
        msgs.append(
            f"读出腔失谐：中心频率 {fit.fr_hz/1e9:.6f} GHz，比目标 {target/1e9:.6f} GHz {side} {abs(delta)/1e6:.2f} MHz。"
            f"工作频点仍固定在 {f_op_hz/1e9:.6f} GHz，此时谐振腔已经「不在状态」——"
            "常见原因：制备偏差、介电环境/温度漂移、功率相关频移、或磁通（若为可调腔）。"
        )
        g_at_op = float(abs(fit.s11_sample(np.array([f_op_hz]))[0]))
        g_at_fr = float(abs(fit.s11_sample(np.array([fit.fr_hz]))[0]))
        s21_op_db = float(20 * np.log10(max(abs(complex(fit.s21_sample(np.array([f_op_hz]))[0])), 1e-15)))
        s21_fr_db = float(20 * np.log10(max(abs(complex(fit.s21_sample(np.array([fit.fr_hz]))[0])), 1e-15)))
        if g_at_op < g_at_fr:
            consequence = ("读出对比度基本消失（工作频点上读不出比特状态）；同时腔变得「透明」，"
                           "样品面反射功率反而下降，所以后续爬坡会先撞上前向功率上限、而不是反射功率上限。")
        else:
            consequence = "工作频点上反射增强，同样的源功率会更早触发反射功率联锁。"
        msgs.append(
            f"后果：在固定的工作频点 {f_op_hz/1e9:.6f} GHz 上谐振腔已不在谐振 —— |S11| 由谐振处的 {g_at_fr:.3f} "
            f"变为 {g_at_op:.3f}，样品透射 |S21| 由 {s21_fr_db:.1f} dB 变为 {s21_op_db:.1f} dB。" + consequence
        )
    if fit.notch_depth_db < float(spec["min_notch_depth_db"]):
        msgs.append(f"陷波偏浅（{fit.notch_depth_db:.2f} dB < {spec['min_notch_depth_db']} dB）：耦合不足（Qc 偏大）或内损耗偏大（Qi 偏低）。")
    if fit.qi < float(spec["qi_min"]):
        msgs.append(f"Qi 偏低（{fit.qi:.0f} < {spec['qi_min']:g}）：腔内损耗偏大，常见于表面介质损耗/准粒子/两能级系统（TLS）吸收。")
    if fit.fit_rms_db > float(spec["fit_rms_max_db"]):
        msgs.append(f"拟合残差偏大（{fit.fit_rms_db:.3f} dB）：数据质量差，或模型不匹配（双模、非线性、频率漂移、噪声）。")
    if not (fit.converged and fit.success):
        msgs.append("拟合未收敛：检查初值/扫频范围是否覆盖谐振，必要时缩窄扫频范围重测。")
    fid_row = next((j for j in judgements if j.criterion.startswith("读出保真度")), None)
    if fid_row is not None and not fid_row.ok:
        rc = readout_fidelity_check(fit, cfg, readout)
        msgs.append(
            f"读出保真度不足（{rc['fidelity']:.3f} < {float(spec['min_readout_fidelity']):.2f}）：实测谐振腔 κ/2π = "
            f"{rc['kappa_mhz']:.3f} MHz、fr = {rc['fr_hz']/1e9:.6f} GHz，配比特耦合 g/2π = {rc['g_mhz']:g} MHz 时"
            f"色散位移只有 χ/2π = {rc['chi_mhz']:+.3f} MHz（n̄ = {rc['nbar']:g}）—— 腔内光子分不清比特是 |g⟩ 还是 |e⟩。"
            "可提高 g、提高读出光子数 n̄，或降低腔线宽 κ（提高 Qc/Qi）后复测。"
        )
    if not msgs:
        msgs.append("各项指标合格：谐振腔在目标频点，耦合与损耗均在规格内，无需诊断。")
    return msgs


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


def _write_csv(path: Path, header: list[str], rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def run_test(
    cfg: dict,
    scenario: str,
    out_dir: str | Path,
    transport_factory=None,
    clock=None,
    run_id: str | None = None,
) -> TestResult:
    """跑完整闭环测试并产出报告。

    参数
    ----
    cfg : 基准配置（场景 overrides 在其上应用）
    scenario : ``cfg["scenarios"]`` 里的场景名
    out_dir : 输出根目录（下面建 audit/ traces/ figures/ data/ reports/）
    transport_factory : ``(cfg_scenario) -> Transport``；默认用离线 mock
    clock : 可注入时钟（测试用），返回 datetime 或 ISO 字符串
    """
    from .report import write_report  # 延迟导入避免循环

    cfg_sc = scenario_config(cfg, scenario)
    description = str(cfg["scenarios"][scenario].get("description", ""))
    now = clock() if clock is not None else datetime.now(timezone.utc)
    if isinstance(now, str):
        now = datetime.fromisoformat(now)
    run_id = run_id or f"{scenario}-{now.strftime('%Y%m%dT%H%M%SZ')}"

    out = Path(out_dir)
    for sub in ("audit", "traces", "figures", "data", "reports"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    audit_path = out / "audit" / f"{run_id}.jsonl"
    trace_path = out / "traces" / f"{run_id}.scpi.jsonl"

    limits = SafetyLimits.from_config(cfg)
    f_op = float(cfg["resonance_spec"]["target_fr_hz"])
    sweep_cfg = cfg["sweep"]
    sweep_freq = make_freq(float(sweep_cfg["start_hz"]), float(sweep_cfg["stop_hz"]), int(sweep_cfg["points"]))
    # 标定用的是"健康链路"（名义配置）：标定是在装好、测好之后做的，故障是后来才出现的
    cal = readout_calibration(sweep_freq, cfg)
    design = design_twin(cfg)

    audit = AuditLog(audit_path, run_id=run_id, clock=clock)
    inner = transport_factory(cfg_sc) if transport_factory is not None else make_mock_transport(cfg_sc)
    transport = RecordingTransport(inner, trace_path)
    rack = ReadoutRack(transport)
    interlock = SafetyInterlock(limits, rack, audit, min_power_dbm=float(cfg["interlock"]["min_power_dbm"]))

    result = TestResult(
        scenario=scenario, description=description, run_id=run_id, started_at=_iso(now), finished_at="",
        instrument_idn="", f_op_hz=f_op, limits=limits.to_dict(), calibration=cal,
        audit_path=str(audit_path), scpi_trace=str(trace_path),
    )

    try:
        idn = rack.idn()
        result.instrument_idn = idn
        audit.append("run_start", scenario=scenario, description=description, instrument=idn,
                     limits=limits.to_dict(), f_op_hz=f_op, sweep=dict(sweep_cfg),
                     ramp=dict(cfg["ramp"]), resonator_design=dict(cfg["resonator"]),
                     qubit_readout=dict(cfg.get("qubit", {}).get("readout", {})),
                     readout_fidelity_spec=cfg["resonance_spec"].get("min_readout_fidelity"),
                     seed=int(cfg["meta"].get("seed", 0)))

        # ---------------- 1. 自检：最低功率 + 工作频点读 VSWR ----------------
        setpoints = ramp_setpoints(cfg_sc["ramp"])
        p_start = setpoints[0]
        rack.set_frequency(f_op)
        rack.set_power(p_start)
        rack.output(True)
        vswr = rack.read_vswr()
        s21_db = rack.read_s21_db()
        est = TwinEstimator(cal, design).estimate(p_start, f_op)
        readings = Readings(freq_hz=f_op, p_source_dbm=p_start, vswr_source=vswr, s21_meas_db=s21_db,
                            p_forward_sample_dbm=est.p_forward_sample_dbm,
                            p_reflected_sample_dbm=est.p_reflected_sample_dbm,
                            gamma_abs_est=est.gamma_abs, model_residual_db=float(s21_db - est.s21_model_db))
        ok, rows = interlock.evaluate(readings, stage="self_check", extra={"p_source_dbm": p_start})
        audit.append("self_check", ok=ok, vswr_source=vswr, s21_meas_db=s21_db, p_start_dbm=p_start,
                     model="design_twin")
        result.self_check = {"ok": ok, "readings": readings.to_dict(),
                             "rules": [r.to_dict() for r in rows], "p_source_dbm": p_start}

        if not ok:
            attempted = setpoints[1] if len(setpoints) > 1 else p_start
            result.trip = interlock.trip(readings, rows, stage="self_check", attempted_power_dbm=attempted)
            result.sweep_executed = False
            result.overall_pass = False
            result.diagnosis = [
                "安全自检未通过：源端口 VSWR 超限说明射频端口/线缆存在明显失配（连接器松动、压伤、线缆折弯或接错口）。",
                "已按联锁策略停止：未执行扫频，未进入功率爬坡，输出已关闭并锁存。",
                "处理：断电检查室温端连接器与线缆，用万用表/时域反射确认后，重新上电自检。",
            ]
            audit.append("diagnosis", items=result.diagnosis, stage="self_check")
        else:
            # ---------------- 2. 扫频 ----------------
            f_s, s21 = rack.sweep(float(sweep_cfg["start_hz"]), float(sweep_cfg["stop_hz"]), int(sweep_cfg["points"]))
            result.sweep_hz, result.s21_meas = f_s, s21
            audit.append("sweep_complete", n_points=int(len(f_s)), f_start_hz=float(f_s[0]), f_stop_hz=float(f_s[-1]),
                         s21_min_db=float(20 * np.log10(np.maximum(np.abs(s21), 1e-15)).min()),
                         s21_max_db=float(20 * np.log10(np.maximum(np.abs(s21), 1e-15)).max()))

            # ---------------- 3. 拟合 ----------------
            fit = fit_resonator(f_s, s21)
            result.fit = fit
            result.s21_model = fit.model_full(f_s)
            audit.append("fit_result", **fit.to_dict())

            # ---------------- 4. 判合格（含比特仿真→色散读出快检） ----------------
            rc = readout_fidelity_check(fit, cfg)
            result.judgements = judge_resonance(fit, cfg, rc)
            result.overall_pass = all(j.ok for j in result.judgements)
            audit.append("judgement", overall_pass=result.overall_pass,
                         rows=[j.to_dict() for j in result.judgements])

            # ---------------- 5. 诊断 ----------------
            result.diagnosis = diagnose(fit, result.judgements, cfg, f_op, rc)
            audit.append("diagnosis", items=result.diagnosis)

            # ---------------- 6. 功率爬坡 ----------------
            twin = TwinEstimator(cal, fit)
            audit.append("ramp_start", setpoints_dbm=setpoints)
            for i, p in enumerate(setpoints):
                rack.set_power(p)
                vswr_i = rack.read_vswr()
                s21_db_i = rack.read_s21_db()
                est_i = twin.estimate(p, f_op)
                rd = Readings(freq_hz=f_op, p_source_dbm=p, vswr_source=vswr_i, s21_meas_db=s21_db_i,
                              p_forward_sample_dbm=est_i.p_forward_sample_dbm,
                              p_reflected_sample_dbm=est_i.p_reflected_sample_dbm,
                              gamma_abs_est=est_i.gamma_abs,
                              model_residual_db=float(s21_db_i - est_i.s21_model_db))
                ok_i, rows_i = interlock.evaluate(rd, stage=f"ramp[{i}]", extra={"p_source_dbm": p})
                step = RampStep(index=i, p_source_dbm=p, vswr_source=vswr_i, s21_meas_db=s21_db_i,
                                p_forward_sample_dbm=est_i.p_forward_sample_dbm,
                                p_reflected_sample_dbm=est_i.p_reflected_sample_dbm,
                                gamma_abs_est=est_i.gamma_abs,
                                model_residual_db=float(s21_db_i - est_i.s21_model_db),
                                ok=ok_i, violations=[r.rule for r in rows_i if not r.ok])
                result.ramp_steps.append(step)
                if not ok_i:
                    attempted = setpoints[i + 1] if i + 1 < len(setpoints) else p + float(cfg_sc["ramp"]["step_db"])
                    result.trip = interlock.trip(rd, rows_i, stage=f"ramp[{i}]", attempted_power_dbm=attempted)
                    result.trip_step_index = i
                    break
            else:
                audit.append("ramp_completed_no_trip", last_step_index=len(setpoints) - 1)

        # ---------------- 7. 图 / 数据 / 报告 ----------------
        result.finished_at = _iso(datetime.now(timezone.utc))
        _export_data(result, out)
        _export_figures(result, out)
        report_md = out / "reports" / f"{run_id}.md"
        report_json = out / "reports" / f"{run_id}.json"
        result.report_path = str(report_md)
        result.report_json_path = str(report_json)
        result.scpi_commands = len(transport.inner.history) if hasattr(transport.inner, "history") else 0
        audit.append("report_generated", report_md=str(report_md), report_json=str(report_json))
        result.audit_verify = verify_records(audit.records)
        audit.append("run_end", state=interlock.state, tripped=bool(result.trip is not None),
                     audit_records_before_run_end=result.audit_verify["n"])
        result.audit_verify = verify_records(audit.records)

        write_report(result, out)
        report_json.write_text(json.dumps(result.summary_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        sidecar = {
            "run_id": run_id,
            "report_sha256": _sha256_file(report_md),
            "report_json_sha256": _sha256_file(report_json),
            "audit_path": str(audit_path),
            "audit_verify": result.audit_verify,
        }
        (out / "reports" / f"{run_id}.sha256.json").write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        try:
            rack.close()
        finally:
            audit.close()
    return result


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def _export_data(result: TestResult, out: Path) -> None:
    data = out / "data"
    if result.sweep_hz is not None and result.s21_meas is not None:
        p = data / f"{result.run_id}_s21_sweep.csv"
        y = result.s21_meas
        model = result.s21_model if result.s21_model is not None else np.full_like(y, np.nan)
        rows = []
        for f, s, m in zip(result.sweep_hz, y, model):
            rows.append([f"{f:.1f}", f"{20*np.log10(max(abs(s),1e-15)):.5f}", f"{np.rad2deg(np.angle(s)):.4f}",
                         f"{20*np.log10(max(abs(m),1e-15)):.5f}" if np.isfinite(m) else ""])
        _write_csv(p, ["freq_hz", "s21_db", "s21_phase_deg", "s21_model_db"], rows)
        result.data_files["sweep_csv"] = str(p)
    if result.ramp_steps:
        p = data / f"{result.run_id}_power_ramp.csv"
        _write_csv(p, ["index", "p_source_dbm", "vswr_source", "s21_meas_db", "p_forward_sample_dbm",
                       "p_reflected_sample_dbm", "gamma_abs_est", "model_residual_db", "ok", "violations"],
                   [[s.index, f"{s.p_source_dbm:.3f}", f"{s.vswr_source:.5f}", f"{s.s21_meas_db:.4f}",
                     f"{s.p_forward_sample_dbm:.4f}", f"{s.p_reflected_sample_dbm:.4f}", f"{s.gamma_abs_est:.5f}",
                     f"{s.model_residual_db:.4f}", int(s.ok), ";".join(s.violations)] for s in result.ramp_steps])
        result.data_files["ramp_csv"] = str(p)


def _export_figures(result: TestResult, out: Path) -> None:
    fig_dir = out / "figures"
    if result.sweep_hz is not None and result.fit is not None and result.s21_model is not None:
        p = fig_dir / f"{result.run_id}_s21_fit.png"
        plot_resonator_fit(result.sweep_hz, result.s21_meas, result.s21_model, p,
                           title=f"Workflow S21 + fit  [{result.scenario}]")
        result.figures["s21_fit"] = str(p)
    if result.ramp_steps:
        p = fig_dir / f"{result.run_id}_power_ramp.png"
        x = [s.p_source_dbm for s in result.ramp_steps]
        pf = [s.p_forward_sample_dbm for s in result.ramp_steps]
        pr = [s.p_reflected_sample_dbm for s in result.ramp_steps]
        plot_power_ramp(x, pf, pr, float(result.limits["p_forward_sample_max_dbm"]),
                        float(result.limits["p_reflected_sample_max_dbm"]), result.trip_step_index, p,
                        vswr=[s.vswr_source for s in result.ramp_steps],
                        vswr_limit=float(result.limits["vswr_source_max"]))
        result.figures["power_ramp"] = str(p)
