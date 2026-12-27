"""Per-window coordination. Browser sessions can only rehearse and replay demo runs."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import secrets
import threading
import time
import traceback

from .demo import CASES
from .lan import LanPair
from .model import Profile, Stop, endpoints, numeric
from .protocol import identify
from .runs import demo, history, record, replay


def _fields(obj, names):
    if not isinstance(obj, dict) or set(obj) != set(names.split()):
        raise ValueError("请求字段不符合当前操作，请重新确认台架参数")


def _settings(body, mode):
    profile = Profile.parse(body.get("profile"))
    hosts = endpoints(body.get("hosts"))
    # The operator must supply an independent ceiling. This is a software scope
    # limit on the VNA's setting, not a guarantee of power at the sample.
    limit = (numeric(body, "power_limit_dbm", -150, 0)
             if mode == "single" or body.get("power_limit_dbm") is not None else None)
    return profile, hosts, limit


class Station:
    def __init__(self, out, new_job, *, desktop=False):
        self.desktop = desktop
        self.root = Path(out) / "station"
        self.profile_file = Path(out).parent / "station-profile.json" if desktop else None
        self.new_job = new_job
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.ticket = None

    def overview(self):
        saved, warning = None, None
        if self.profile_file and self.profile_file.is_file():
            try:
                if self.profile_file.stat().st_size > 8192:
                    raise ValueError
                obj = json.loads(self.profile_file.read_text(encoding="utf-8"))
                _fields(obj, "profile hosts power_limit_dbm")
                _settings(obj, "snapshot")
                saved = obj
            except (OSError, ValueError):
                warning = "保存的台架配置无效，已恢复演练模板。"
        return {"desktop": self.desktop, "profile": asdict(Profile()), "cases": CASES,
                "saved": saved, "warning": warning, "history": history(self.root, self.desktop)}

    def _save(self, body):
        _fields(body, "profile hosts power_limit_dbm")
        _settings(body, "snapshot")
        tmp = self.profile_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(self.profile_file)
        return {"saved": True}

    def _plan(self, action, body):
        if action == "demo":
            _fields(body, "profile case")
            p = Profile.parse(body["profile"])
            case = body["case"]
            if not isinstance(case, str) or case not in CASES:
                raise ValueError("请选择演练场景")
            return lambda progress: demo(self.root, p, case, progress)
        if action == "replay":
            _fields(body, "id")
            return lambda progress: replay(self.root, body["id"], self.desktop)
        if action == "identify":
            _fields(body, "mode profile hosts power_limit_dbm")
            mode = body["mode"]
            if mode not in ("single", "snapshot"):
                raise ValueError("未知仪器操作")
            settings = _settings(body, mode)

            def probe(progress):
                progress("只查询仪器身份，不触发采集")
                with LanPair(settings[1], "identify") as pair:
                    ids = identify(pair.exchange)
                token = secrets.token_hex(24)
                self.ticket = (token, time.monotonic()+120, mode, settings, ids)
                return {"devices": ids, "ticket": token}
            return probe

        _fields(body, "ticket acknowledged profile hosts power_limit_dbm")
        ticket, self.ticket = self.ticket, None
        p, hosts, limit = _settings(body, action)
        if (not ticket or ticket[0] != body["ticket"] or time.monotonic() >= ticket[1]
                or action != ticket[2] or (p, hosts, limit) != ticket[3] or body["acknowledged"] is not True):
            raise ValueError("核验已失效或参数变更，请重新核验两台仪器并确认操作")

        def live(progress):
            with LanPair(hosts, action) as pair:
                def exchange(role, command):
                    if self.stopped.is_set():
                        raise Stop("closed", "桌面连接", "窗口已关闭，取消后续操作", "请现场核实仪器状态。")
                    return pair.exchange(role, command)
                return record(self.root, p, action, ticket[4], limit, exchange, progress)
        return live

    def start(self, action, body, *, approved=False):
        if action not in ("demo", "replay", "save", "identify", "snapshot", "single"):
            raise ValueError("未知台架操作")
        if action not in ("demo", "replay") and (not self.desktop or not approved):
            raise ValueError("仪器操作只在授权的本机桌面窗口中可用")
        if self.stopped.is_set() or not self.lock.acquire(blocking=False):
            raise ValueError("联合测控正在运行或窗口已关闭，拒绝重复请求")
        started = False
        try:
            if action != "snapshot" and action != "single":
                self.ticket = None
            if action == "save":
                return self._save(body)
            plan = self._plan(action, body)
            job = self.new_job("station")

            def work():
                try:
                    job["result"] = plan(lambda msg: job.update(message=msg))
                    job["message"] = "完成"
                    state = "done"
                except (Stop, ValueError) as exc:
                    job["error"] = str(exc)
                    state = "error"
                except Exception:
                    traceback.print_exc()
                    job["error"] = "操作未完成。若已连接仪器，请先现场核对输出与数据目录，再决定是否重测。"
                    state = "error"
                finally:
                    job["finished"] = time.time()
                    job["state"] = state
                    self.lock.release()

            threading.Thread(target=work, daemon=True, name="qltwin-station").start()
            started = True
            return {"job_id": job["id"]}
        finally:
            if not started:
                self.lock.release()
