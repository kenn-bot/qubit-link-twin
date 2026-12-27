"""Two real loopback TCP servers, no LAN access and no production test hooks."""
from dataclasses import asdict
from pathlib import Path
import socket
import socketserver
import threading
import time
from types import SimpleNamespace

import pytest

from qltwin.station import lan
from qltwin.station.demo import DemoPair
from qltwin.station.model import Profile
from qltwin.station.runs import replay
from qltwin.webui import AppState

HOSTS = {"vna": "10.0.0.10", "dmm": "10.0.0.11"}
CONFIG = dict(profile=asdict(Profile()), hosts=HOSTS, power_limit_dbm=-30)


@pytest.fixture
def equipment(monkeypatch):
    fixture = DemoPair(Profile(), "mixed")
    fixture.requests = []
    fixture.connections = []
    fixture.disconnect = None

    class Peer(socketserver.StreamRequestHandler):
        def handle(self):
            role = self.server.role
            fixture.connections.append(role)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.connection.settimeout(10)
            while (line := self.rfile.readline()):
                command = line.decode("ascii").strip()
                fixture.requests.append((role, command))
                if fixture.disconnect == command:
                    self.wfile.write(b"+1")
                    return
                result = fixture.exchange(role, command)
                if result:
                    # Fragment frequency and complex data, use CRLF termination.
                    data = (result + "\r\n").encode("ascii")
                    for i in range(0, len(data), 1379):
                        self.wfile.write(data[i:i+1379])

    servers = {}
    threads = []
    for role, host in HOSTS.items():
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Peer)
        srv.role = role
        servers[host] = srv
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        threads.append(thread)

    class LocalSocket(socket.socket):
        def connect(self, address):
            host, port = address
            assert host in servers and port == 5025
            return super().connect(servers[host].server_address)

    monkeypatch.setattr(lan, "socket", SimpleNamespace(socket=LocalSocket, AF_INET=socket.AF_INET,
                                                       SOCK_STREAM=socket.SOCK_STREAM))
    try:
        yield fixture
    finally:
        for srv in servers.values():
            srv.shutdown()
            srv.server_close()
        for t in threads:
            t.join(1)


def execute(state, action, args):
    jid = state.station.start(action, args, approved=True)["job_id"]
    for _ in range(500):
        job = state.job_payload(jid)
        if job["state"] == "done":
            return job["result"]
        assert job["state"] != "error", job["error"]
        time.sleep(.01)
    pytest.fail("timeout")


def arm(state, mode="single"):
    ids = execute(state, "identify", dict(CONFIG, mode=mode))
    assert ids["devices"]["vna"]["model"] == "E5071C"
    return dict(CONFIG, ticket=ids["ticket"], acknowledged=True)


def test_two_sockets_one_trigger_and_no_replay_io(equipment, tmp_path):
    state = AppState(tmp_path, desktop=True)
    args = arm(state)
    assert equipment.requests == [("vna", "*IDN?"), ("dmm", "*IDN?")]
    r = execute(state, "single", args)
    assert r["mode"] == "single" and r["status"] == "issue"
    assert len(r["samples"]) == 6
    assert [f["code"] for f in r["findings"]] == ["reflection", "detuning"]
    assert [q for q in equipment.requests if not q[1].endswith("?")] == [("vna", ":TRIG:SING")]
    assert len(equipment.connections) == 4
    with pytest.raises(ValueError):
        state.station.start("single", args, approved=True)
    before = len(equipment.requests)
    assert replay(tmp_path / "station", r["run_id"], desktop=True)["replay"]
    assert len(equipment.requests) == before


@pytest.mark.parametrize("mutation", ["wrong_mode", "expired", "limit", "profile", "ack", "hosts", "stopped"])
def test_ticket_bound_to_config_and_expiry(equipment, tmp_path, mutation):
    state = AppState(tmp_path, desktop=True)
    args = arm(state)
    mode = "single"
    if mutation == "expired":
        key, _, *tail = state.station.ticket
        state.station.ticket = key, 0, *tail
    elif mutation == "limit":
        args["power_limit_dbm"] = -20
    elif mutation == "profile":
        args["profile"] = dict(CONFIG["profile"], bias_v=0.98)
    elif mutation == "hosts":
        args["hosts"] = dict(HOSTS, vna="192.168.1.2")
    elif mutation == "ack":
        args["acknowledged"] = "true"
    elif mutation == "stopped":
        state.station.stopped.set()
    else:
        mode = "snapshot"
    with pytest.raises(ValueError):
        state.station.start(mode, args, approved=True)
    assert len(equipment.requests) == 2


def test_stale_instrument_serial(equipment, tmp_path):
    state = AppState(tmp_path, desktop=True)
    args = arm(state)
    equipment.responses["vna"]["*IDN?"] = "Keysight Technologies,E5071C,OTHER,A.10.00"
    result = execute(state, "single", args)
    assert result["findings"][0]["code"] == "changed_id"
    assert not equipment.triggers and not equipment.read_count


def test_no_retry_after_lost_completion(equipment, tmp_path):
    state = AppState(tmp_path, desktop=True)
    equipment.disconnect = "*OPC?"
    r = execute(state, "single", arm(state))
    assert r["status"] == "blocked" and r["trigger"] == "unknown"
    assert equipment.triggers == 1 and equipment.read_count == 3
    assert replay(tmp_path / "station", r["run_id"], True)["trigger"] == "unknown"


def test_snapshot_only_queries(equipment, tmp_path):
    equipment.responses["vna"][":INIT1:CONT?"] = "0"
    state = AppState(tmp_path, desktop=True)
    r = execute(state, "snapshot", arm(state, "snapshot"))
    assert r["mode"] == "snapshot" and r["trigger"] == "none" and len(r["samples"]) == 1
    assert all(q.endswith("?") and q not in (":READ?", ":SYST:ERR?") for _,q in equipment.requests)


def test_lock_and_explicit_profile_save(tmp_path):
    state = AppState(tmp_path/"out", desktop=True)
    with state.station.lock, pytest.raises(ValueError):
        state.station.start("demo", {"case": "normal", "profile": asdict(Profile())})
    with pytest.raises(ValueError):
        state.station.start("save", CONFIG)
    assert state.station.start("save", CONFIG, approved=True)["saved"]
    after_restart = AppState(tmp_path/"out", desktop=True).station
    assert after_restart.overview()["saved"] == CONFIG and not after_restart.ticket
    assert AppState(tmp_path/"out").station.overview()["saved"] is None
    after_restart.profile_file.write_text("{}", encoding="utf-8")
    assert after_restart.overview()["warning"]
