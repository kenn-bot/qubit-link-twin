"""Line-oriented SCPI on the two selected instruments' LAN sockets only."""
from __future__ import annotations

from contextlib import ExitStack
import socket
from time import monotonic

from .model import ROLES, Stop, endpoints

MAX_LINE = 192 * 1024
# The only non-query command is a single, supervised trigger. No command templates
# or fragments ever come from an operator-supplied profile or an imported trace.
QUERIES = {
    "vna": frozenset((
        "*IDN?", ":FORM:DATA?", ":DISP:SPL?", ":TRIG:SOUR?", ":TRIG:SCOP?",
        ":INIT1:CONT?", ":SENS1:SWE:TYPE?", ":SENS1:SWE:POIN?", ":SENS1:AVER?", ":SENS1:OFFS?",
        ":SENS1:FREQ:DATA?", ":SENS1:CORR:STAT?", ":CALC1:PAR:COUN?", ":CALC1:PAR1:DEF?",
        ":CALC1:PAR2:DEF?", ":CALC1:TRAC1:DATA:SDAT?", ":CALC1:TRAC2:DATA:SDAT?",
        ":SOUR1:POW:PORT:COUP?", ":SOUR1:POW:SLOP:STAT?", ":SOUR1:POW?", ":OUTP?",
        "*OPC?", ":SYST:ERR?",
    )),
    "dmm": frozenset((
        "*IDN?", ":SENS:FUNC?", ":SENS:VOLT:DC:NULL:STAT?", ":CALC:SCAL:STAT?",
        ":TRIG:SOUR?", ":TRIG:COUN?", ":SAMP:COUN?", ":DATA:POIN?", ":FETC?",
        ":READ?", ":SYST:ERR?",
    )),
}


class LanPair:
    """Two independent sessions, strict deadlines, no reconnect/retry on ambiguous writes."""

    def __init__(self, addresses, mode):
        if mode not in ("identify", "snapshot", "single"):
            raise ValueError("未知仪器操作")
        self.addresses = endpoints(addresses)
        self.mode = mode
        self._sockets = {}
        self._stack = ExitStack()
        self._triggered = False

    def __enter__(self):
        self._deadline = monotonic() + 60
        return self

    def __exit__(self, *exc):
        self._stack.close()

    def _limit(self, until):
        left = until - monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def exchange(self, role, command):
        is_trigger = (role, command) == ("vna", ":TRIG:SING")
        if not is_trigger and command not in QUERIES.get(role, ()):
            raise ValueError("未授权的仪器指令")
        if self.mode == "identify" and command != "*IDN?":
            raise ValueError("身份核验只允许查询 IDN")
        if self.mode != "single" and (is_trigger or command in (":READ?", "*OPC?", ":SYST:ERR?")):
            raise ValueError("缓存模式不允许新采集或清除仪器状态")
        if is_trigger:
            if self._triggered:
                raise ValueError("同一会话禁止重复触发")
            self._triggered = True
        until = min(self._deadline, monotonic() + (20 if command == "*OPC?" else 5))
        area = ROLES[role]
        try:
            if role not in self._sockets:
                sock = self._stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                sock.settimeout(self._limit(until))
                sock.connect((self.addresses[role], 5025))
                self._sockets[role] = sock
            sock = self._sockets[role]
            sock.settimeout(self._limit(until))
            sock.sendall(command.encode("ascii") + b"\n")
            if is_trigger:
                return ""
            buf = bytearray()
            while len(buf) < MAX_LINE:
                sock.settimeout(self._limit(until))
                more = sock.recv(min(16384, MAX_LINE - len(buf)))
                if not more:
                    raise ConnectionError("incomplete SCPI reply")
                buf.extend(more)
                if b"\n" in more:
                    if buf.count(b"\n") != 1 or not buf.endswith(b"\n"):
                        break
                    text = bytes(buf[:-1]).removesuffix(b"\r").decode("ascii")
                    if text.strip() and text.isprintable():
                        return text.strip()
                    break
        except OSError as exc:
            why = "超时" if isinstance(exc, TimeoutError) else "通信中断或连接失败"
            raise Stop("link", area, f"{command} {why}",
                       "核对仪器 IP、网线、5025 端口和面板状态。若已触发，先现场确认状态再决定是否重测。") from exc
        except UnicodeError:
            pass
        raise Stop("frame", area, f"{command} 响应不是完整的单行 ASCII 或长度超限",
                   "检查数据格式、换行终止符和仪器是否正被其他控制器占用。")
