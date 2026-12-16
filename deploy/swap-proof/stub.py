import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

_lock = threading.Lock()
_held: dict[str, threading.Event] = {}
_seen = {"sends": 0}
_ops: dict[str, int] = {}
_OP_RE = re.compile(r"\[op:([^\]]+)\]")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        with _lock:
            self._reply({"held": sorted(m for m, e in _held.items() if not e.is_set()), **_seen, "ops": dict(_ops)})

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path == "/release":
            with _lock:
                ev = _held.setdefault(parse_qs(url.query)["m"][0], threading.Event())
            ev.set()
            return self._reply({"ok": True})
        content = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}").get("content", "")
        op_m = _OP_RE.search(content)
        with _lock:
            _seen["sends"] += 1
            if op_m:
                _ops[op_m.group(1)] = _ops.get(op_m.group(1), 0) + 1
        if m := re.search(r"HOLD-[a-z]+\d+", content):
            with _lock:
                ev = _held.setdefault(m.group(0), threading.Event())
            ev.wait(600)
        self._reply({"ok": True})


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
