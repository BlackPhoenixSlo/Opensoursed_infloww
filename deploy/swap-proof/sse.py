import argparse
import http.client
import json
import os
import socket
import ssl
import threading
import time

a = argparse.ArgumentParser()
a.add_argument("--host", required=True)
a.add_argument("--ca", required=True)
a.add_argument("--cookie-file", required=True)
a.add_argument("--out-dir", required=True)
a.add_argument("--stop-file", required=True)
args = a.parse_args()

COOKIE = open(args.cookie_file).read().strip()
CTX = ssl.create_default_context(cafile=args.ca)
_lock = threading.Lock()


def stopped() -> bool:
    return os.path.exists(args.stop_file)


def writer(name: str):
    f = open(os.path.join(args.out_dir, name), "a")

    def w(rec: dict) -> None:
        with _lock:
            f.write(json.dumps(rec) + "\n")
            f.flush()
    return w


class Tls(http.client.HTTPSConnection):
    def connect(self):
        self.sock = CTX.wrap_socket(socket.create_connection(("127.0.0.1", 443), self.timeout),
                                    server_hostname=args.host)


def sse() -> None:
    w, n = writer("sse.jsonl"), 0
    while not stopped():
        n += 1
        t0, c = time.time(), None
        try:
            c = Tls(args.host, 443, timeout=60)
            c.request("GET", "/events?scope=all", headers={"cookie": COOKIE, "host": args.host,
                                                            "accept": "text/event-stream", "cache-control": "no-cache"})
            r = c.getresponse()
            w({"t": time.time(), "k": "open", "conn": n, "status": r.status, "ms": round((time.time() - t0) * 1000)})
            if r.status != 200:
                w({"t": time.time(), "k": "body", "conn": n, "v": r.read(300).decode(errors="replace")})
            else:
                ev: dict = {}
                while not stopped():
                    raw = r.readline()
                    if not raw:
                        w({"t": time.time(), "k": "eof", "conn": n})
                        break
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    if line == "":
                        if ev:
                            w({"t": time.time(), "k": "frame", "conn": n, **ev})
                            ev = {}
                        continue
                    if line.startswith(":"):
                        w({"t": time.time(), "k": "comment", "conn": n, "v": line[:80]})
                        continue
                    field, _, val = line.partition(":")
                    val = val[1:] if val.startswith(" ") else val
                    ev[field] = (ev.get(field, "") + val)[:240] if field == "data" else val[:120]
        except Exception as e:  # noqa: BLE001
            w({"t": time.time(), "k": "error", "conn": n, "e": f"{type(e).__name__}: {e}"[:200]})
        finally:
            if c is not None:
                c.close()
        time.sleep(1)


def probe_once(w, path: str) -> None:
    t0, st, err, body = time.time(), 0, "", b""
    try:
        c = Tls(args.host, 443, timeout=30)
        c.request("GET", path, headers={"cookie": COOKIE, "host": args.host})
        r = c.getresponse()
        body, st = r.read(), r.status
        c.close()
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"[:160]
    rec = {"t": t0, "ms": round((time.time() - t0) * 1000), "path": path, "status": st, "error": err}
    if path.startswith("/livez") and st == 200:
        try:
            d = json.loads(body)
            rec.update(leader=d.get("leader"), ready=d.get("ready"))
        except ValueError:
            pass
    elif st != 200:
        rec["body"] = body[:160].decode(errors="replace")
    w(rec)


def probes() -> None:
    w = writer("probe.jsonl")
    while not stopped():
        t = time.time()
        for p in ("/admin/chats/recent", "/livez?cell=s02"):
            threading.Thread(target=probe_once, args=(w, p), daemon=True).start()
        time.sleep(max(0.0, 1.0 - (time.time() - t)))


ts = [threading.Thread(target=sse), threading.Thread(target=probes)]
for t in ts:
    t.start()
for t in ts:
    t.join(timeout=None)
