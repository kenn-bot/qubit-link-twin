"""闭环测试流程：自检 → 扫频 → 拟合 → 判合格 → 诊断 → 功率爬坡 → 联锁 → 报告。

本工作流用于模拟台架及录制回放。物理设备测量由 qltwin.station 独立处理。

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
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .chains import ReadoutCalibration, readout_calibration
from .config import parse_guarded, ramp_setpoints, scenario_config
from .fixed_readout import drive_amplitude_mhz, fixed_readout_states
from .instruments import InterlockActive, ReadoutRack, RecordingTransport, make_mock_transport, scpi
from .plotting import plot_power_ramp, plot_resonator_fit
from .qubit_sim import dispersive_shift_ghz, readout_sim
from .resonator_fit import ResonatorFit, fit_resonator
from .safety import AuditLog, Readings, RuleResult, SafetyInterlock, SafetyLimits, verify_records
from .safety.interlock import evaluate_limits
from .safety.guard import GuardRejected, GuardShutdownError, PowerGuard, PowerPrediction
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
    # R2 集成：预防保护模式、定频/跟踪读出对照（默认模式保持旧语义）
    guarded_mode: bool = False
    guard_rejections: list[dict] = field(default_factory=list)
    guard_stopped_stage: str | None = None
    shutdown_report: dict | None = None
    shutdown_failure: dict | None = None
    readout_compare: dict | None = None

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
            "metrics_pass": all(j.ok for j in self.judgements) if self.judgements else None,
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
            "guarded_mode": self.guarded_mode,
            "guard_rejections": self.guard_rejections,
            "guard_stopped_stage": self.guard_stopped_stage,
            "shutdown_report": self.shutdown_report,
            "shutdown_failure": self.shutdown_failure,
            "readout_compare": self.readout_compare,
        }
        return _json_finite(d)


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
def _has_qubit_readout(cfg: dict) -> bool:
    """统一判断配置是否具备色散读出参数（避免各处守卫不一致导致 KeyError）。"""
    q = cfg.get("qubit")
    return isinstance(q, dict) and isinstance(q.get("readout"), dict) and \
        all(k in q["readout"] for k in ("g_mhz", "nbar_demo")) and \
        all(k in q for k in ("f01_ghz", "alpha_ghz"))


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
    if min_fid is not None and _has_qubit_readout(cfg):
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


# --------------------------------------------------------------------------- #
# R2 集成辅助：原始 OUTP? 回读、拒绝摘要、定频/跟踪读出对照
# --------------------------------------------------------------------------- #
def _raw_output_state(rack):
    """直接读原始 ``OUTP?``：去空白后仅 ``"0"/"1"`` 转严格布尔，其余显式归为 unknown。

    ``" 1 "`` / ``" 0 "`` 经 ``strip()`` 后按 ON/OFF 处理；``""`` / ``None`` 返回
    ``None``；``"1.0"`` / ``"ERR"`` 等原样返回字符串，由 ``shutdown_rack`` 统一记为
    ``UnreliableOutputReadback``，绝不猜成 OFF。
    """
    val = rack.transport.query(scpi.SCPI["get_output"])
    if val is None:
        return None
    raw = str(val).strip()
    if raw == "1":
        return True
    if raw == "0":
        return False
    return raw or None


def _json_finite(obj):
    """把非有限浮点递归换成 None，保证写出的 JSON 是严格合法 JSON（无 NaN/Infinity token）。"""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_finite(v) for v in obj]
    if hasattr(obj, "item") and not isinstance(obj, (str, bytes)):
        try:
            return _json_finite(obj.item())
        except (AttributeError, ValueError):
            return None
    return obj


class _RawOutputProxy:
    """把 ``OUTP?`` 的原始字符串交给 :class:`PowerGuard`，不让上游 ``bool()`` 掩盖无效读数。

    ``ReadoutRack.get_output()`` 用 ``float(...) > 0.5`` 强转成 bool，任何无法解析的
    返回都会被吞成 False。受保护模式直接查原始 SCPI 响应：仅 ``"0"`` / ``"1"``
    转为严格布尔，其余返回原始字符串（或 None），由 ``shutdown_rack`` 判为
    ``UnreliableOutputReadback``。``set_power`` / ``output(False)`` / ``close()``
    仍走 rack（其余方法通过 ``__getattr__`` 透传）。
    """

    def __init__(self, rack):
        self._rack = rack

    def set_power(self, dbm: float) -> None:
        self._rack.set_power(dbm)

    def output(self, on: bool) -> None:
        self._rack.output(on)

    def get_output(self):
        return _raw_output_state(self._rack)

    def close(self) -> None:
        self._rack.close()

    def __getattr__(self, name):
        return getattr(self._rack, name)


def _safe_dict(obj) -> dict | None:
    if obj is None:
        return None
    fn = getattr(obj, "to_dict", None)
    if callable(fn):
        return fn()
    return None


def _guard_rejection_dict(exc: GuardRejected, stage: str) -> dict:
    """把预防拒绝整理成可审计/可报告的结构，显式标注未硬件锁存。"""
    return {
        "stage": stage,
        "phase": exc.stage,
        "power_command": {"preflight": "未下发", "send": "下发状态未知",
                          "readback": "已下发"}.get(exc.stage, "下发状态未知"),
        "reason": exc.reason,
        "message": str(exc),
        "requested_power_dbm": exc.requested_power_dbm,
        "predicted": _safe_dict(exc.predicted),
        "readings": _safe_dict(exc.readings),
        "violations": [r.rule for r in exc.violations],
        "latched": False,
    }


def _guard_callbacks(est, rack, *, stage: str, enable_output: bool = False):
    """为 ``PowerGuard.step`` 生成共用的一对 predict / readback（自检首档与爬坡共用）。

    * ``predict`` 用孪生模型给出样品面前向/反射功率，供 preflight 拒绝；
    * ``readback`` 在输出 ON 且原始 ``OUTP?`` 确认为 ON 后，读仪器 VSWR/S21，
      并附孪生换算的样品面功率，交 ``evaluate_limits`` 复检；
    * ``enable_output=True``（自检首档）：下发功率后再 ``OUTP ON``；
      爬坡档输出已在自检时使能，故只确认不重复下发。
    """
    def predict(p_val, f_val):
        e = est.estimate(p_val, f_val)
        return PowerPrediction(e.p_forward_sample_dbm, e.p_reflected_sample_dbm)

    def readback(p_val, f_val):
        if enable_output:
            rack.output(True)
        outp = _raw_output_state(rack)
        if outp is not True:
            raise RuntimeError(f"{stage}读数前输出未确认 ON（OUTP? = {outp!r}）")
        e = est.estimate(p_val, f_val)
        v = float(rack.read_vswr())
        s21 = float(rack.read_s21_db())
        return Readings(
            freq_hz=float(f_val), p_source_dbm=float(p_val), vswr_source=v, s21_meas_db=s21,
            p_forward_sample_dbm=e.p_forward_sample_dbm, p_reflected_sample_dbm=e.p_reflected_sample_dbm,
            gamma_abs_est=e.gamma_abs, model_residual_db=float(s21 - e.s21_model_db),
        )

    return predict, readback


def compare_readout_distance(
    cfg: dict,
    fit: ResonatorFit | None = None,
    offsets_mhz: tuple[float, ...] = (-12.0, 0.0, 12.0),
) -> dict | None:
    """定频探测 vs 跟踪腔频的读出态间距对照（线性稳态解析模型，非实测保真度）。

    全程固定 χ、κ、共振参考光子数 n̄ 与由它们一次性确定的驱动幅度 ε：

    * **定频**：探测频率固定在 ``target_fr_hz``，腔频偏移 ``offset_mhz``；
    * **跟踪**：探测频率随腔频一起偏移，始终对准腔中心（Δ0 = 0）。

    ``|Δα| = |α_g − α_e|`` 单位是 √光子数，不是实测读出保真度；
    仅当 χ、κ、n̄ 与参考驱动幅度不变时这组对照才成立。
    """
    if not _has_qubit_readout(cfg):
        return None       # 与 judge_resonance 一致：没有比特读出参数时不做对照，不新增硬依赖
    q = cfg["qubit"]
    ro = q["readout"]
    fit_used = fit if fit is not None else design_twin(cfg)
    probe_mhz = float(cfg["resonance_spec"]["target_fr_hz"]) / 1e6
    fr_ghz = float(fit_used.fr_hz) / 1e9
    chi_mhz = dispersive_shift_ghz(
        float(q["f01_ghz"]), fr_ghz, float(q["alpha_ghz"]), float(ro["g_mhz"]) * 1e-3
    ) * 1e3
    kappa_mhz = float(fit_used.kappa_hz) / 1e6
    nbar = float(ro["nbar_demo"])
    drive_mhz = drive_amplitude_mhz(chi_mhz, kappa_mhz, nbar)
    rows: list[dict] = []
    for off in offsets_mhz:
        cav = probe_mhz + float(off)
        fx = fixed_readout_states(probe_mhz, cav, chi_mhz, kappa_mhz, nbar)
        tk = fixed_readout_states(cav, cav, chi_mhz, kappa_mhz, nbar)
        rows.append({
            "offset_mhz": float(off),
            "cavity_mhz": cav,
            "fixed_probe_mhz": fx.probe_mhz,
            "tracked_probe_mhz": tk.probe_mhz,
            "fixed_detuning_mhz": fx.detuning_mhz,
            "fixed_separation": fx.separation,
            "tracked_separation": tk.separation,
            "fixed_drive_mhz": fx.drive_mhz,
            "tracked_drive_mhz": tk.drive_mhz,
        })
    by_off = {r["offset_mhz"]: r for r in rows}
    symmetry_ok = all(
        abs(by_off[-a]["fixed_separation"] - by_off[a]["fixed_separation"]) <= 1e-9
        for a in offsets_mhz if a > 0 and -a in by_off and a in by_off
    )
    return {
        "model": "线性稳态解析模型 fixed_readout_states；固定驱动 ε = √n̄·hypot(κ/2, χ)",
        "probe_mhz": probe_mhz,
        "chi_mhz": chi_mhz,
        "kappa_mhz": kappa_mhz,
        "nbar": nbar,
        "drive_mhz": drive_mhz,
        "symmetry_ok": symmetry_ok,
        "rows": rows,
        "note": "|Δα| 单位是 √光子数，为两态态间距，不是实测读出保真度；"
                " χ、κ、n̄ 与驱动幅度全程固定，仅当这些参数不变时对照成立。",
    }


def run_test(
    cfg: dict,
    scenario: str,
    out_dir: str | Path,
    transport_factory=None,
    clock=None,
    run_id: str | None = None,
    guarded: bool | None = None,
) -> TestResult:
    """跑完整闭环测试并产出报告。

    参数
    ----
    cfg : 基准配置（场景 overrides 在其上应用）
    scenario : ``cfg["scenarios"]`` 里的场景名
    out_dir : 输出根目录（下面建 audit/ traces/ figures/ data/ reports/）
    transport_factory : ``(cfg_scenario) -> Transport``；默认用离线 mock
    clock : 可注入时钟（测试用），返回 datetime 或 ISO 字符串
    guarded : ``None`` 时取 ``cfg["interlock"]["guarded_default"]``（默认 False）；
        True 时启用预防保护（预测超限前拒绝下发；正常/异常退出均关断并回读原始
        ``OUTP?``），并把「预防拒绝」与「硬件联锁锁存」分开记录。
    """
    from .report import write_report  # 延迟导入避免循环

    guarded = parse_guarded(cfg.get("interlock", {}).get("guarded_default", False) if guarded is None else guarded)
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

    setpoints = ramp_setpoints(cfg_sc["ramp"])
    min_power = float(cfg["interlock"]["min_power_dbm"])

    result = TestResult(
        scenario=scenario, description=description, run_id=run_id, started_at=_iso(now), finished_at="",
        instrument_idn="", f_op_hz=f_op, limits=limits.to_dict(), calibration=cal,
        audit_path=str(audit_path), scpi_trace=str(trace_path),
        guarded_mode=guarded, readout_compare=compare_readout_distance(cfg),
    )

    # 完成模型和参数校验后才获取资源。
    audit = AuditLog(audit_path, run_id=run_id, clock=clock)
    try:
        inner = transport_factory(cfg_sc) if transport_factory is not None else make_mock_transport(cfg_sc)
        try:
            if getattr(inner, "is_physical", False):
                raise ValueError("模拟功率爬坡禁止直连物理仪器。请使用独立的联合测控流程。")
            transport = RecordingTransport(inner, trace_path)
        except BaseException:
            inner.close()
            raise
    except BaseException:
        audit.close()
        raise
    rack = ReadoutRack(transport)
    interlock = SafetyInterlock(limits, rack, audit, min_power_dbm=min_power)

    # 受保护模式用 PowerGuard 包住全程；显式 enter/exit 等价于 with，避免重排下游主体。
    guard = None
    if guarded:
        guard = PowerGuard(_RawOutputProxy(rack), limits=limits, audit=audit)
        guard.__enter__()
    guard_exited = False
    body_exc: BaseException | None = None

    def _exit_guard(exc: BaseException | None) -> None:
        """退出保护只执行一次；关断报告须在报告生成前落到 result 上。"""
        nonlocal guard_exited
        if guard is None or guard_exited:
            return
        guard_exited = True
        try:
            guard.__exit__(type(exc) if exc is not None else None, exc, None)
        except GuardShutdownError as sd_err:
            result.shutdown_report = sd_err.report.to_dict()
            result.shutdown_failure = {"stage": "exit", "failures": sd_err.report.failures}
            audit.append("guard_shutdown_failed", **sd_err.report.to_dict())
            if exc is None:
                raise
        if guard.shutdown_report is not None:
            result.shutdown_report = guard.shutdown_report.to_dict()
            # __exit__ 保留原始异常时，关断故障只附在异常对象上。
            if exc is not None and not guard.shutdown_report.ok:
                audit.append("guard_shutdown_failed", **result.shutdown_report)

    try:
        idn = rack.idn()
        result.instrument_idn = idn
        audit.append("run_start", scenario=scenario, description=description, instrument=idn,
                     limits=limits.to_dict(), f_op_hz=f_op, sweep=dict(sweep_cfg),
                     ramp=dict(cfg["ramp"]), resonator_design=dict(cfg["resonator"]),
                     qubit_readout=dict(cfg.get("qubit", {}).get("readout", {})),
                     readout_fidelity_spec=cfg["resonance_spec"].get("min_readout_fidelity"),
                     seed=int(cfg["meta"].get("seed", 0)),
                     **({"guarded": True} if guarded else {}))

        # ---------------- 1. 自检：最低功率 + 工作频点读 VSWR ----------------
        p_start = setpoints[0]
        rack.set_frequency(f_op)
        design_est = TwinEstimator(cal, design)
        readings = None
        rows = []
        if guarded:
            # 预检通过且功率已下发后才 OUTP ON；与经典自检一样，必须在输出 ON
            # 且原始 OUTP? 确认为 ON 的状态下读 VSWR / S21，避免读到无效空载值。
            _design_predict, _design_readback = _guard_callbacks(
                design_est, rack, stage="自检", enable_output=True)
            try:
                gres = guard.step(p_start, predict=_design_predict, readback=_design_readback,
                                  freq_hz=f_op, stage="self_check")
                readings, ok, rows = gres.readings, True, gres.rules
            except GuardRejected as exc:
                ok = False
                if isinstance(exc.readings, Readings):
                    readings = exc.readings
                    if exc.reason == "limit_violation":
                        rows = evaluate_limits(readings, limits)
                result.guard_rejections.append(_guard_rejection_dict(exc, "self_check"))
                result.guard_stopped_stage = "self_check"
                audit.append("preventive_stop", stage="self_check", phase=exc.stage, reason=exc.reason,
                             message=str(exc), latched=False,
                             requested_power_dbm=exc.requested_power_dbm,
                             predicted=_safe_dict(exc.predicted), readings=_safe_dict(exc.readings))
        else:
            rack.set_power(p_start)
            rack.output(True)
            vswr = rack.read_vswr()
            s21_db = rack.read_s21_db()
            est = design_est.estimate(p_start, f_op)
            readings = Readings(freq_hz=f_op, p_source_dbm=p_start, vswr_source=vswr, s21_meas_db=s21_db,
                                p_forward_sample_dbm=est.p_forward_sample_dbm,
                                p_reflected_sample_dbm=est.p_reflected_sample_dbm,
                                gamma_abs_est=est.gamma_abs, model_residual_db=float(s21_db - est.s21_model_db))
            ok, rows = interlock.evaluate(readings, stage="self_check", extra={"p_source_dbm": p_start})
        audit.append("self_check", ok=ok,
                     vswr_source=readings.vswr_source if readings is not None else None,
                     s21_meas_db=readings.s21_meas_db if readings is not None else None,
                     p_start_dbm=p_start, model="design_twin",
                     **({"guarded": True} if guarded else {}))
        result.self_check = {"ok": ok,
                             "readings": readings.to_dict() if readings is not None else {},
                             "rules": [r.to_dict() for r in rows], "p_source_dbm": p_start}

        if not ok:
            if guarded:
                rej = result.guard_rejections[-1]
                result.sweep_executed = False
                result.overall_pass = False
                result.diagnosis = [
                    f"预防保护在自检首档拒绝（{rej['phase']} / {rej['reason']}）：{rej['message']}。",
                    "已停止扫频与功率爬坡；未触发硬件联锁锁存（interlock.trip 未调用），"
                    "退出保护将关断输出并回读原始 OUTP? 确认。",
                    "处理：核对链路失配、估算模型与红线；软件保护不能替代真机独立硬件联锁。",
                ]
            else:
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
            rc = readout_fidelity_check(fit, cfg) if _has_qubit_readout(cfg) else None
            result.judgements = judge_resonance(fit, cfg, rc)
            result.overall_pass = all(j.ok for j in result.judgements)
            audit.append("judgement", overall_pass=result.overall_pass,
                         rows=[j.to_dict() for j in result.judgements])

            # ---------------- 5. 诊断 ----------------
            result.diagnosis = diagnose(fit, result.judgements, cfg, f_op, rc)
            audit.append("diagnosis", items=result.diagnosis)

            # ---------------- 6. 功率爬坡 ----------------
            twin = TwinEstimator(cal, fit)
            result.readout_compare = compare_readout_distance(cfg, fit)
            audit.append("ramp_start", setpoints_dbm=setpoints)
            for i, p in enumerate(setpoints):
                if guarded:
                    _ramp_predict, _ramp_readback = _guard_callbacks(
                        twin, rack, stage="爬坡", enable_output=False)
                    try:
                        gres = guard.step(p, predict=_ramp_predict, readback=_ramp_readback,
                                          freq_hz=f_op, stage=f"ramp[{i}]")
                        rd, ok_i, rows_i = gres.readings, True, gres.rules
                        audit.append("limit_check", stage=f"ramp[{i}]", ok=True, readings=rd.to_dict(),
                                     violations=[], results=[r.to_dict() for r in rows_i],
                                     p_source_dbm=p)
                    except GuardRejected as exc:
                        result.guard_rejections.append(_guard_rejection_dict(exc, f"ramp[{i}]"))
                        result.guard_stopped_stage = f"ramp[{i}]"
                        result.overall_pass = False
                        audit.append("preventive_stop", stage=f"ramp[{i}]", phase=exc.stage,
                                     reason=exc.reason, message=str(exc), latched=False,
                                     requested_power_dbm=exc.requested_power_dbm,
                                     predicted=_safe_dict(exc.predicted), readings=_safe_dict(exc.readings))
                        result.diagnosis = [
                            f"预防保护在 {exc.stage} 阶段拒绝（{exc.reason}）：{exc}。",
                            "已停止功率爬坡；未触发硬件联锁锁存，退出保护将关断输出并回读原始 OUTP? 确认。",
                        ]
                        audit.append("diagnosis", items=result.diagnosis, stage=f"ramp[{i}]")
                        break
                else:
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
                step = RampStep(index=i, p_source_dbm=p, vswr_source=rd.vswr_source, s21_meas_db=rd.s21_meas_db,
                                p_forward_sample_dbm=rd.p_forward_sample_dbm,
                                p_reflected_sample_dbm=rd.p_reflected_sample_dbm,
                                gamma_abs_est=rd.gamma_abs_est,
                                model_residual_db=rd.model_residual_db,
                                ok=ok_i, violations=[r.rule for r in rows_i if not r.ok])
                result.ramp_steps.append(step)
                if not ok_i:
                    attempted = setpoints[i + 1] if i + 1 < len(setpoints) else p + float(cfg_sc["ramp"]["step_db"])
                    result.trip = interlock.trip(rd, rows_i, stage=f"ramp[{i}]", attempted_power_dbm=attempted)
                    result.trip_step_index = i
                    break
            else:
                audit.append("ramp_completed_no_trip", last_step_index=len(setpoints) - 1)

        # 受保护模式先完成关断回读，再生成报告/汇总（确保退出保护证据进入报告与 run_end）
        _exit_guard(None)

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
        shutdown_ok = bool(
            result.shutdown_report
            and result.shutdown_report.get("output_confirmed_off")
            and result.shutdown_report.get("closed")
            and not result.shutdown_report.get("failures")
        )
        audit.append("run_end", state=interlock.state, tripped=bool(result.trip is not None),
                     audit_records_before_run_end=result.audit_verify["n"],
                     **({"guarded": True, "shutdown_ok": shutdown_ok,
                         "guard_rejections": len(result.guard_rejections),
                         "latched": False} if guarded else {}))
        result.audit_verify = verify_records(audit.records)

        write_report(result, out)
        report_json.write_text(json.dumps(result.summary_dict(), ensure_ascii=False, indent=2, allow_nan=False),
                               encoding="utf-8")
        sidecar = {
            "run_id": run_id,
            "report_sha256": _sha256_file(report_md),
            "report_json_sha256": _sha256_file(report_json),
            "audit_path": str(audit_path),
            "audit_verify": result.audit_verify,
        }
        (out / "reports" / f"{run_id}.sha256.json").write_text(
            json.dumps(sidecar, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    except BaseException as exc:
        body_exc = exc
        if guard is not None:
            try:
                audit.append("run_failed", error=type(exc).__name__, message=str(exc))
            except Exception as log_error:
                exc.audit_error = str(log_error)
        raise
    finally:
        try:
            if guard is not None:
                try:
                    _exit_guard(body_exc)
                except Exception as exit_error:
                    if body_exc is None:
                        raise
                    body_exc.exit_error = str(exit_error)
            else:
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
