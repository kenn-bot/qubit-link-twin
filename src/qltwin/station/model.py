"""Profile and evidence types shared by live measurement and offline rehearsal."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from ipaddress import IPv4Address, IPv4Network
import math

PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
ROLES = {"vna": "网络分析仪", "dmm": "万用表"}
MODELS = {"vna": "E5071C", "dmm": "34461A"}
MODES = {"demo": "无硬件演练", "snapshot": "仪器缓存", "single": "联合单次采集"}
STATUS = {"clear": "所检项目正常", "issue": "发现异常", "uncertain": "证据不足", "blocked": "采集已停止"}


def numeric(obj, name, lo, hi):
    v = obj.get(name)
    if type(v) not in (int, float) or not lo <= v <= hi or not math.isfinite(v):
        raise ValueError(f"{name} 须为 {lo} 至 {hi} 之间的有限数值")
    return v


@dataclass(frozen=True)
class Profile:
    """Diagnostic limits in the measurement reference plane, never instrument setpoints."""
    start_mhz: float = 6950
    stop_mhz: float = 7050
    points: int = 501
    target_mhz: float = 7000
    detune_mhz: float = 2
    min_dip_db: float = 3
    vswr_max: float = 1.5
    loss_db: float = 3
    loss_tol_db: float = 2
    bias_v: float = 1
    tolerance_mv: float = 50
    drift_mv: float = 10

    @classmethod
    def parse(cls, obj):
        if not isinstance(obj, dict) or set(obj) != {f.name for f in fields(cls)}:
            raise ValueError("台架配置字段不完整或包含未知字段，请重新加载模板")
        for k in ("start_mhz", "stop_mhz", "target_mhz"):
            numeric(obj, k, 0.3, 20000)
        numeric(obj, "points", 101, 1601)
        if type(obj["points"]) is not int:
            raise ValueError("采样点数必须为整数")
        numeric(obj, "detune_mhz", 0.000001, 10000)
        numeric(obj, "min_dip_db", 0.1, 100)
        numeric(obj, "vswr_max", 1.01, 100)
        numeric(obj, "loss_db", -100, 200)
        numeric(obj, "loss_tol_db", 0.01, 100)
        numeric(obj, "bias_v", -100, 100)
        numeric(obj, "tolerance_mv", 0.001, 100000)
        numeric(obj, "drift_mv", 0.001, 100000)
        p = cls(**obj)
        if not (p.start_mhz < p.target_mhz - p.detune_mhz and
                p.target_mhz + p.detune_mhz < p.stop_mhz):
            raise ValueError("扫频范围必须完整覆盖目标频率及允许偏差，且两端留有余量")
        if p.drift_mv > 2 * p.tolerance_mv:
            raise ValueError("偏置波动上限不应超过整个容差带的宽度")
        return p


def endpoints(obj):
    """No hostnames, URLs, device discovery, commands or user-specified ports."""
    if not isinstance(obj, dict) or set(obj) != set(ROLES):
        raise ValueError("需要网络分析仪和万用表的局域网 IPv4 地址")
    for role, value in obj.items():
        try:
            ip = IPv4Address(value) if isinstance(value, str) else None
        except ValueError:
            ip = None
        if not ip or not any(ip in net for net in PRIVATE) or str(ip) != value:
            raise ValueError(f"{ROLES[role]}仅支持实验室私网 IPv4 地址")
    if obj["vna"] == obj["dmm"]:
        raise ValueError("两台仪器的 IP 地址不能相同")
    return dict(obj)


@dataclass(frozen=True)
class Finding:
    code: str
    area: str
    evidence: str
    action: str
    level: str = "issue"

    def data(self):
        return asdict(self)


class Stop(Exception):
    """A measurement that can't be completed must never become a healthy result."""
    def __init__(self, code, area, evidence, action):
        super().__init__(f"{area} · {evidence}")
        self.finding = Finding(code, area, evidence, action, "blocked")


def check_bias(profile, samples):
    """Gate every reading, including the very first one. Do not average away excursions."""
    last = samples[-1]["volts"]
    delta = abs(last - profile.bias_v) * 1000
    if delta > profile.tolerance_mv + 1e-9:
        raise Stop("bias_range", "直流偏置回路",
                   f"读数 {last:.8g} V，偏离目标 {profile.bias_v:g} V 达 {delta:.5g} mV，"
                   f"超过容差 {profile.tolerance_mv:g} mV",
                   "先核对表笔极性、参考地和偏置源设定，再检查负载端压降。")
    volts = [row["volts"] for row in samples]
    span = (max(volts) - min(volts)) * 1000
    if span > profile.drift_mv + 1e-9:
        raise Stop("bias_drift", "直流偏置稳定性",
                   f"采样峰峰值 {span:.5g} mV，超过 {profile.drift_mv:g} mV",
                   "核对电源稳定性、接触和接地；分开测量电源端与负载端进行定位。")
