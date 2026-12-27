"""The desktop engine must reject other clients and exit when its parent disconnects."""
import http.client
import json
import subprocess
import sys

import pytest


def test_private_desktop_session(tmp_path):
    with subprocess.Popen([sys.executable, "-m", "qltwin.desktop_server", str(tmp_path)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        try:
            port, token = child.stdout.readline().split()
            assert len(token) == 64

            def request(headers, method="GET"):
                conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=30)
                try:
                    conn.request(method, "/api/overview", headers=headers)
                    res = conn.getresponse()
                    return res.status, res.read()
                finally:
                    conn.close()

            auth = {"X-QLTwin-Session": token}
            assert request({})[0] == 403
            assert request({"X-QLTwin-Session": "invalid"}, "POST")[0] == 403
            assert request(dict(auth, Host="test.invalid"))[0] == 403
            status, body = request(auth)
            assert status == 200
            assert json.loads(body)["out_dir"] == str(tmp_path.resolve())
            child.stdin.close()
            assert child.wait(timeout=10) == 0
            with pytest.raises(OSError):
                request(auth)
        finally:
            if child.poll() is None:
                child.kill()
