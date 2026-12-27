"""Loopback transport private to the Windows desktop process."""
import secrets
import sys
import threading

from .webui import AppState, _Handler, _Server


class DesktopHandler(_Handler):
    def station_approved(self, path):
        return (self.path == path
                and self.headers.get("Origin") == f"http://127.0.0.1:{self.server.server_port}"
                and self.headers.get("X-QLTwin-Operation") == self.server.session)

    def parse_request(self):
        if not super().parse_request():
            return False
        expected = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != expected or
                self.headers.get("X-QLTwin-Session") != self.server.session):
            self.send_error(403)
            return False
        return True


def wait_for_close():
    if sys.platform != "win32":
        sys.stdin.readline()
        return
    # Keep the main thread responsive during native library initialization.
    import _winapi
    import msvcrt
    import time

    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    try:
        while not _winapi.PeekNamedPipe(handle, 0)[0]:
            time.sleep(0.25)
    except BrokenPipeError:
        pass


def main():
    state = AppState(sys.argv[1], desktop=True)
    # Load the native numerical stack on the main thread before declaring readiness.
    state.bench_payload()
    with _Server(("127.0.0.1", 0), DesktopHandler) as server:
        server.state = state
        server.session = secrets.token_hex(32)
        worker = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        worker.start()
        print(server.server_port, server.session, flush=True)
        # EOF also shuts us down when the owning GUI exits unexpectedly.
        wait_for_close()
        state.station.stopped.set()
        server.shutdown()
        worker.join()


if __name__ == "__main__":
    main()
