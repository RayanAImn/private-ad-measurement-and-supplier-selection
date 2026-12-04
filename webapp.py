"""Role-based demo page (SRS FR-10), Python standard library only.

    python3 webapp.py                       # http://127.0.0.1:8000
    python3 webapp.py --host 0.0.0.0        # inside Docker, with -p 8000:8000

API (JSON):
    GET  /api/presets                       demo scenarios
    GET  /api/runs                          public run status for every run
    POST /api/run      {"preset": NAME}     approve and execute in the background
    GET  /api/view?run=ID&role=ROLE         that role's authorized view only

Choosing a role on the page is a demo convenience, not authentication: every role
view is served by the same local process. The server still returns one role's
file per request and never combines views.
"""
import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import demo_presets
from gateway import Gateway
from registry import RegistryError

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "web" / "index.html"


class App:
    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()          # one MPC job at a time on this machine
        self.active = None
        self.refused = None                   # last refusal: {"run_id", "error"} (safe codes only)

    def start(self, preset):
        if preset not in demo_presets.PRESETS:
            raise RegistryError("UNKNOWN_PRESET")
        if not self.lock.acquire(blocking=False):
            raise RegistryError("RUN_IN_PROGRESS")
        try:
            fixtures = demo_presets.build(preset, self.gateway.store)
        except Exception:
            self.lock.release()
            raise
        self.active = demo_presets.PRESETS[preset][0]
        self.refused = None

        def work():
            try:
                self.gateway.execute(fixtures)
            except RegistryError as e:
                self.refused = {"run_id": self.active, "error": e.code}
            finally:
                self.active = None
                self.lock.release()

        threading.Thread(target=work, daemon=True).start()
        return {"run_id": self.active}

    def runs(self):
        out = self.gateway.registry.runs()
        for r in out:
            # A queued job is shown as RUNNING as soon as the click is accepted.
            if r["run_id"] == self.active and r["state"] == "APPROVED":
                r["state"] = "RUNNING"
        return {"runs": out, "active": self.active, "refused": self.refused}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):      # metadata only: method and path, no bodies
            pass

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if url.path == "/api/presets":
                    return self._send(200, {"presets": demo_presets.listing()})
                if url.path == "/api/runs":
                    return self._send(200, app.runs())
                if url.path == "/api/view":
                    return self._send(200, {"view": app.gateway.view(q.get("run", ""), q.get("role", ""))})
                return self._send(404, {"error": "NOT_FOUND"})
            except RegistryError as e:
                return self._send(403 if e.code == "UNAUTHORIZED_ROLE" else 404, {"error": e.code})

        def do_POST(self):
            if urlparse(self.path).path != "/api/run":
                return self._send(404, {"error": "NOT_FOUND"})
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 4096)
                body = json.loads(self.rfile.read(length) or b"{}")
                return self._send(202, app.start(str(body.get("preset", ""))))
            except RegistryError as e:
                return self._send(409, {"error": e.code})
            except ValueError:
                return self._send(400, {"error": "BAD_REQUEST"})

    return Handler


def serve(host, port, gateway=None):
    server = ThreadingHTTPServer((host, port), make_handler(App(gateway or Gateway())))
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = serve(args.host, args.port)
    print("Demo page on http://%s:%d (fictional data only)" % ("localhost" if args.host == "0.0.0.0" else args.host,
                                                               args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
