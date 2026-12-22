"""仪器高层封装：把 SCPI 字符串收发变成带类型的 Python 方法。

上层工作流只跟 :class:`ReadoutRack` 打交道，不关心背后是 mock、回放还是真机。
"""
from __future__ import annotations

import numpy as np

from . import scpi
from .scpi import SCPI
from .transport import InterlockActive, Transport

__all__ = ["ReadoutRack", "InstrumentError", "InterlockActive"]


class InstrumentError(RuntimeError):
    """仪器返回了非零错误码。"""

    def __init__(self, code: int, message: str, command: str | None = None):
        self.code = int(code)
        self.message = message
        self.command = command
        super().__init__(f"仪器错误 {code}: {message}" + (f"  [指令: {command}]" if command else ""))


class ReadoutRack:
    """读出链路测试台的虚拟前面板：信号源 + VNA + 硬件联锁。

    方法分四组：

    * 激励：:meth:`set_frequency` :meth:`set_power` :meth:`output`
    * 测量：:meth:`read_vswr` :meth:`read_s21_db` :meth:`sweep`
    * 安全：:meth:`trigger_interlock` :meth:`interlock_status` :meth:`reset_interlock`
    * 杂项：:meth:`idn` :meth:`reset` :meth:`close`
    """

    def __init__(self, transport: Transport, check_errors: bool = True):
        self.transport = transport
        self.check_errors = bool(check_errors)

    # ---- 内部 ----------------------------------------------------------- #
    def _write(self, msg: str) -> None:
        self.transport.write(msg)
        if self.check_errors:
            self.check_error()

    def check_error(self) -> None:
        """读 ``SYST:ERR?``；非零错误码 → 抛 :class:`InstrumentError` / :class:`InterlockActive`。

        ``-222`` 是通用"数据超限"错误码：只有仪器**确实处于联锁锁存状态**时才翻译成
        :class:`InterlockActive`（"联锁拒绝改功率"），其它 -222（功率低于下限、扫频范围非法）
        仍然是普通的 :class:`InstrumentError`。
        """
        code, text = scpi.parse_err(self.transport.query(scpi.err_query()))
        if code == 0:
            return
        if code == scpi.ERR_INTERLOCK and self.interlock_status() == scpi.INTERLOCK_STATUS_TRIPPED:
            raise InterlockActive(f"[{code}] {text}")
        raise InstrumentError(code, text)

    # ---- 激励 ----------------------------------------------------------- #
    def reset(self) -> None:
        self.transport.write(SCPI["rst"])

    def idn(self) -> str:
        return self.transport.query(SCPI["idn"])

    def set_frequency(self, hz: float) -> None:
        self._write(SCPI["set_freq"].format(hz=float(hz)))

    def get_frequency(self) -> float:
        return scpi.parse_float(self.transport.query(SCPI["get_freq"]))

    def set_power(self, dbm: float) -> None:
        """设源功率。联锁锁存后这里会抛 :class:`InterlockActive`（仪器拒绝 + 软件拦截两层）。"""
        self._write(SCPI["set_power"].format(dbm=float(dbm)))

    def get_power(self) -> float:
        return scpi.parse_float(self.transport.query(SCPI["get_power"]))

    def output(self, on: bool) -> None:
        self._write(SCPI["set_output"].format(state="ON" if on else "OFF"))

    def get_output(self) -> bool:
        return scpi.parse_float(self.transport.query(SCPI["get_output"])) > 0.5

    # ---- 测量 ----------------------------------------------------------- #
    def read_vswr(self) -> float:
        return scpi.parse_float(self.transport.query(SCPI["read_vswr"]))

    def read_s21_db(self) -> float:
        return scpi.parse_float(self.transport.query(SCPI["read_s21db"]))

    def read_s21_ph_deg(self) -> float:
        return scpi.parse_float(self.transport.query(SCPI["read_s21ph"]))

    def read_s21(self) -> complex:
        db = self.read_s21_db()
        ph = self.read_s21_ph_deg()
        return 10.0 ** (db / 20.0) * np.exp(1j * np.deg2rad(ph))

    def sweep(self, f_start: float, f_stop: float, n_points: int) -> tuple[np.ndarray, np.ndarray]:
        """扫频 → (f_hz, S21 复数)。返回前会检查错误队列。"""
        self._write(SCPI["sweep_start"].format(hz=float(f_start)))
        self._write(SCPI["sweep_stop"].format(hz=float(f_stop)))
        self._write(SCPI["sweep_points"].format(n=int(n_points)))
        resp = self.transport.query(SCPI["sweep_data"])
        self.check_error()
        if not resp.strip():
            raise InstrumentError(-222, "扫频返回为空（可能超出模型带宽）")
        return scpi.parse_sweep(resp)

    # ---- 安全联锁 ------------------------------------------------------- #
    def trigger_interlock(self) -> None:
        """触发硬件联锁（功率归零、关输出、锁存）。不因 -222 抛异常。"""
        self.transport.write(SCPI["interlock_trip"])
        code, text = scpi.parse_err(self.transport.query(scpi.err_query()))
        if code not in (0, scpi.ERR_INTERLOCK):
            raise InstrumentError(code, text, SCPI["interlock_trip"])

    def interlock_status(self) -> str:
        return self.transport.query(SCPI["interlock_status"]).strip().upper()

    def reset_interlock(self) -> None:
        """显式解锁（操作员动作，工作流不会自动调用）。"""
        self.transport.write(SCPI["interlock_reset"])
        if self.check_errors:
            self.check_error()

    def close(self) -> None:
        self.transport.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
