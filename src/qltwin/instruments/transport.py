"""仪器传输层：离线 mock 后端、录制/回放后端、真机 PyVISA 后端。

所有传输层只做两件事：``write(str)`` 和 ``query(str) -> str``。
模拟台架使用自定义指令，不能直接接到真机。双仪器程序见 qltwin.station。
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from ..chains import build_readout_chain
from ..skrf_link import make_freq
from . import scpi
from .scpi import SCPI


class TransportError(RuntimeError):
    """传输层/仪器返回错误。"""


class InterlockActive(TransportError):
    """联锁已锁存：仪器拒绝改动功率/输出。"""

    def __init__(self, message: str = "interlock latched"):
        super().__init__(message)


class Transport(ABC):
    """最小传输接口。"""

    @abstractmethod
    def write(self, msg: str) -> None: ...

    @abstractmethod
    def query(self, msg: str) -> str: ...

    def close(self) -> None:  # pragma: no cover - 默认无操作
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# --------------------------------------------------------------------------- #
# 被控对象（plant）：用链路模型算"仪器会读到什么"
# --------------------------------------------------------------------------- #
class MockPlant:
    """虚拟被控对象：给定真实配置（可能含故障），返回源端口 VSWR 与整链 S21。

    模型是确定性的（除了传输层加的固定种子噪声）；在 [f_lo, f_hi] 上预先算好
    4001 点的复 S 参数，查询时做线性插值。
    """

    def __init__(self, cfg_true: dict, f_lo: float = 6.5e9, f_hi: float = 7.5e9, n: int = 4001):
        self.freq = make_freq(f_lo, f_hi, n)
        self.chain = build_readout_chain(self.freq, cfg_true)
        wave = self.chain.waves(p_source_dbm=0.0)
        self.grid = self.freq.f.copy()
        self._s11 = wave.s11.copy()
        self._s21 = wave.s21.copy()
        self.f_lo, self.f_hi = float(f_lo), float(f_hi)

    def check_band(self, f: float) -> None:
        if not (self.f_lo <= f <= self.f_hi):
            raise ValueError(f"频率 {f:.6e} Hz 超出 mock 模型带宽 [{self.f_lo:.3e}, {self.f_hi:.3e}]")

    def _interp(self, arr: np.ndarray, f: float) -> complex:
        return complex(np.interp(f, self.grid, arr.real) + 1j * np.interp(f, self.grid, arr.imag))

    def s11_at(self, f: float) -> complex:
        self.check_band(f)
        return self._interp(self._s11, f)

    def s21_at(self, f: float) -> complex:
        self.check_band(f)
        return self._interp(self._s21, f)

    def vswr_at(self, f: float) -> float:
        g = abs(self.s11_at(f))
        return (1.0 + g) / (1.0 - g)

    def sweep(self, f0: float, f1: float, n: int) -> tuple[np.ndarray, np.ndarray]:
        self.check_band(f0)
        self.check_band(f1)
        if f1 <= f0 or n < 2:
            raise ValueError("非法扫频范围")
        ff = np.linspace(f0, f1, n)
        s21 = np.interp(ff, self.grid, self._s21.real) + 1j * np.interp(ff, self.grid, self._s21.imag)
        return ff, s21


# --------------------------------------------------------------------------- #
# 离线 mock 后端：一个会讲 SCPI 的虚拟 VNA
# --------------------------------------------------------------------------- #
class MockTransport(Transport):
    """离线 mock 仪器：解析 :data:`~qltwin.instruments.scpi.SCPI` 指令，状态机真实可查。

    行为要点（与安全联锁直接相关）：

    * ``SOUR:POW`` 在联锁锁存后 **拒绝执行**，并在错误队列里压 ``-222``；
    * ``OUTP:INT:TRIP`` 把功率打到最小值、关输出、锁存；
    * ``OUTP:INT:RESET`` 是唯一解锁途径，必须显式调用；
    * 噪声由固定种子生成 → 同样的指令序列得到逐位相同的读数（可复现）。
    """

    _IDN = "QLTWIN,MOCK-VNA-1,00000001,0.1.0"

    def __init__(self, plant: MockPlant, seed: int = 20261220, min_power_dbm: float = -60.0,
                 noise_vswr: float = 0.004, noise_s21_db: float = 0.02, noise_phase_deg: float = 0.25):
        self.plant = plant
        self.rng = np.random.default_rng(int(seed))
        self.min_power_dbm = float(min_power_dbm)
        self.noise_vswr = noise_vswr
        self.noise_s21_db = noise_s21_db
        self.noise_phase_deg = noise_phase_deg
        self.history: list[tuple[str, str, str]] = []
        self._reset_state()

    def _reset_state(self) -> None:
        self.freq_hz = 7.0e9
        self.power_dbm = self.min_power_dbm
        self.output_on = False
        self.latched = False
        self._errors: list[tuple[int, str]] = []
        self._sweep = [6.6e9, 7.4e9, 101]

    # ---- 错误队列 ------------------------------------------------------- #
    def _push_error(self, code: int, msg: str) -> None:
        self._errors.append((code, msg))

    def _pop_error(self) -> tuple[int, str]:
        if self._errors:
            return self._errors.pop(0)
        return 0, "No error"

    # ---- 读数（带固定种子噪声） ------------------------------------------ #
    def _read_vswr(self) -> float:
        # VSWR 物理上 ≥ 1；无源/匹配口上叠噪声后若低于 1 就截到 1.0
        v = self.plant.vswr_at(self.freq_hz)
        return max(1.0, v + self.noise_vswr * float(self.rng.standard_normal()))

    def _read_s21(self) -> complex:
        s = self.plant.s21_at(self.freq_hz)
        db = 20.0 * np.log10(max(abs(s), 1e-15)) + self.noise_s21_db * float(self.rng.standard_normal())
        ph = np.rad2deg(np.angle(s)) + self.noise_phase_deg * float(self.rng.standard_normal())
        return 10.0 ** (db / 20.0) * np.exp(1j * np.deg2rad(ph))

    # ---- SCPI ------------------------------------------------------------ #
    def write(self, msg: str) -> None:
        self.history.append(("W", msg, ""))
        self._dispatch(msg.strip())

    def query(self, msg: str) -> str:
        resp = self._dispatch_query(msg.strip())
        self.history.append(("Q", msg, resp))
        return resp

    def _dispatch(self, msg: str) -> None:
        head, _, arg = msg.partition(" ")
        head_u = head.upper()
        if head_u == "*RST":
            self._reset_state()
            return
        if head_u == "SOUR:FREQ":
            f = float(arg)
            self.plant.check_band(f)
            self.freq_hz = f
            return
        if head_u == "SOUR:POW":
            if self.latched:
                self._push_error(scpi.ERR_INTERLOCK, "Interlock latched: power change refused")
                return
            p = float(arg)
            if p < self.min_power_dbm:
                self._push_error(-222, "Power below minimum")
                return
            self.power_dbm = p
            return
        if head_u == "OUTP":
            state = arg.strip().upper()
            if self.latched and state in ("ON", "1"):
                self._push_error(scpi.ERR_INTERLOCK, "Interlock latched: output ON refused")
                return
            if state in ("ON", "1"):
                self.output_on = True
            elif state in ("OFF", "0"):
                self.output_on = False
            else:
                self._push_error(-224, "Illegal parameter value")
            return
        if head_u == "OUTP:INT:TRIP":
            self.trip_interlock()
            return
        if head_u == "OUTP:INT:RESET":
            self.latched = False
            return
        if head_u == "CALC:SWE:STAR":
            self._sweep[0] = float(arg)
            return
        if head_u == "CALC:SWE:STOP":
            self._sweep[1] = float(arg)
            return
        if head_u == "CALC:SWE:NPTS":
            self._sweep[2] = int(float(arg))
            return
        self._push_error(-113, f"Undefined header: {head}")

    def trip_interlock(self) -> None:
        """硬件联锁动作：功率归零、关输出、锁存。幂等。"""
        self.latched = True
        self.power_dbm = self.min_power_dbm
        self.output_on = False

    def _dispatch_query(self, msg: str) -> str:
        u = msg.upper()
        if u == "*IDN?":
            return self._IDN
        if u == "*OPC?":
            return "1"
        if u == "SYST:ERR?":
            code, text = self._pop_error()
            return f'{code},"{text}"'
        if u == "SOUR:FREQ?":
            return f"{self.freq_hz:.6e}"
        if u == "SOUR:POW?":
            return f"{self.power_dbm:.3f}"
        if u == "OUTP?":
            return "1" if self.output_on else "0"
        if u == "OUTP:INT:STAT?":
            return scpi.INTERLOCK_STATUS_TRIPPED if self.latched else scpi.INTERLOCK_STATUS_NORMAL
        if u == "CALC:MEAS:DATA? VSWR":
            return f"{self._read_vswr():.5f}"
        if u == "CALC:MEAS:DATA? S21DB":
            s = self._read_s21()
            return f"{20.0 * np.log10(max(abs(s), 1e-15)):.4f}"
        if u == "CALC:MEAS:DATA? S21PH":
            s = self._read_s21()
            return f"{np.rad2deg(np.angle(s)):.4f}"
        if u == "CALC:SWE:DATA?":
            try:
                ff, s21 = self.plant.sweep(self._sweep[0], self._sweep[1], int(self._sweep[2]))
            except ValueError as exc:
                self._push_error(-222, str(exc))
                return ""
            db = 20.0 * np.log10(np.maximum(np.abs(s21), 1e-15)) + self.noise_s21_db * self.rng.standard_normal(len(ff))
            ph = np.rad2deg(np.angle(s21)) + self.noise_phase_deg * self.rng.standard_normal(len(ff))
            s_noisy = 10.0 ** (db / 20.0) * np.exp(1j * np.deg2rad(ph))
            return scpi.format_sweep(ff, s_noisy)
        self._push_error(-113, f"Undefined header: {msg}")
        return ""


# --------------------------------------------------------------------------- #
# 录制 / 回放
# --------------------------------------------------------------------------- #
class RecordingTransport(Transport):
    """包住任意后端，把每次 write/query 记成 JSONL（真机跑一遍 → 以后离线回放）。"""

    def __init__(self, inner: Transport, path: str | Path):
        self.inner = inner
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "w", encoding="utf-8")

    @property
    def is_physical(self):
        return getattr(self.inner, "is_physical", False)

    def write(self, msg: str) -> None:
        self.inner.write(msg)
        self._fh.write(json.dumps({"dir": "W", "msg": msg}) + "\n")
        self._fh.flush()

    def query(self, msg: str) -> str:
        resp = self.inner.query(msg)
        self._fh.write(json.dumps({"dir": "Q", "msg": msg, "resp": resp}) + "\n")
        self._fh.flush()
        return resp

    def close(self) -> None:
        try:
            self._fh.close()
        finally:
            self.inner.close()


class ReplayTransport(Transport):
    """按录制文件逐条回放；指令对不上就报错（防止"回放"其实在自由发挥）。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._records = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self._i = 0

    def _next(self, direction: str, msg: str) -> dict:
        if self._i >= len(self._records):
            raise TransportError(f"回放记录已用完（共 {len(self._records)} 条），收到: {msg}")
        rec = self._records[self._i]
        if rec.get("dir") != direction or rec.get("msg") != msg:
            raise TransportError(f"回放不匹配：第 {self._i} 条记录是 {rec.get('dir')} {rec.get('msg')!r}，收到 {direction} {msg!r}")
        self._i += 1
        return rec

    def write(self, msg: str) -> None:
        self._next("W", msg)

    def query(self, msg: str) -> str:
        return str(self._next("Q", msg).get("resp", ""))

    @property
    def remaining(self) -> int:
        return len(self._records) - self._i

    @property
    def history(self) -> list[tuple[str, str, str]]:
        """已回放的指令（与 mock 的 ``history`` 同构，供上层统计交互条数）。"""
        return [(r.get("dir", ""), r.get("msg", ""), r.get("resp", "")) for r in self._records[: self._i]]


# --------------------------------------------------------------------------- #
# 真机后端（PyVISA）
# --------------------------------------------------------------------------- #
class PyVisaTransport(Transport):
    """真机后端：``pyvisa`` 打开资源，原样收发 SCPI 字符串。

    只做三件事：延迟导入 pyvisa（没装也能 import 本模块）、打开资源、收发。
    此底层工具没有仪器保护逻辑。不可与仿真台架的指令模板混用。
    """

    is_physical = True

    def __init__(self, resource: str, timeout_ms: int = 10000, read_termination: str = "\n",
                 write_termination: str = "\n"):
        try:
            import pyvisa  # type: ignore
        except ImportError as exc:  # pragma: no cover - 取决于环境
            raise TransportError("未安装 pyvisa：pip install pyvisa pyvisa-py（或装厂商 VISA 库）") from exc
        if type(timeout_ms) is not int or timeout_ms <= 0:
            raise ValueError("timeout_ms 必须是正整数")
        self._rm = pyvisa.ResourceManager()
        self._res = self._rm.open_resource(resource, open_timeout=timeout_ms)
        try:
            self._res.timeout = timeout_ms
            self._res.write_termination = write_termination
            self._res.read_termination = read_termination
        except BaseException:
            self._res.close()
            raise
        self.resource = resource

    def write(self, msg: str) -> None:
        self._res.write(msg)

    def query(self, msg: str) -> str:
        return str(self._res.query(msg)).strip()

    def close(self) -> None:
        # The PyVISA manager is shared. Closing it disconnects other devices too.
        self._res.close()


def make_mock_transport(cfg_true: dict, seed: int | None = None, min_power_dbm: float | None = None) -> MockTransport:
    """按配置造一个离线 mock 仪器（被控对象用 ``cfg_true`` 建链）。"""
    seed_v = int(cfg_true["meta"].get("seed", 0)) if seed is None else int(seed)
    mp = cfg_true.get("interlock", {}).get("min_power_dbm", -60.0) if min_power_dbm is None else min_power_dbm
    return MockTransport(MockPlant(cfg_true), seed=seed_v, min_power_dbm=float(mp))
