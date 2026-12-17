import argparse
import http.client
import json
import os
import socket
import ssl
import threading
import time
import uuid

ACCOUNT, FAN = "10000001", "10000002"
SEND = f"/api/of/v2/chats/{FAN}/messages"

a = argparse.ArgumentParser()
a.add_argument("--tls-port", type=int, required=True)
a.add_argument("--host", required=True)
a.add_argument("--ca", required=True)
a.add_argument("--cookie-file", required=True)
a.add_argument("--out", required=True)
a.add_argument("--stop-file", required=True)
a.add_argument("--held-out")
a.add_argument("--relay-port", type=int)
a.add_argument("--alt-port", type=int)
a.add_argument("--stub", type=int)
a.add_argument("--logs")
a.add_argument("--send-every", type=float, default=0.5)
a.add_argument("--send-workers", type=int, default=1)
a.add_argument("--held-plan", choices=("overlap", "classic", "none"), default="overlap")
a.add_argument("--after-every", type=int, default=2, help="every Nth send names an unknown x-after-op (waits 1 s)")
args = a.parse_args()

COOKIE = open(args.cookie_file).read().strip()
CTX = ssl.create_default_context(cafile=args.ca)
_wlock = threading.Lock()
_out = open(args.out, "a")


def record(kind: str, t0: float, status, error=None, body: bytes = b"", anchor=None, via="traefik") -> None:
    rec = {"ts": round(t0, 3), "ms": round((time.time() - t0) * 1000), "kind": kind, "status": status, "via": via}
    if error:
        rec["error"] = error
    if status != 200:
        rec["body"] = body[:300].decode("utf-8", "replace")
    if anchor:
        rec["anchor"] = anchor
    with _wlock:
        _out.write(json.dumps(rec) + "\n")
        _out.flush()


class Tls(http.client.HTTPSConnection):
    def connect(self):
        sock = socket.create_connection(("127.0.0.1", self.port), self.timeout)
        self.sock = CTX.wrap_socket(sock, server_hostname=args.host)


def call(kind: str, method: str, path: str, *, port=None, body=None, headers=None, anchor=None):
    t0 = time.time()
    conn = (http.client.HTTPConnection("127.0.0.1", port, timeout=900) if port
            else Tls(args.host, args.tls_port, timeout=120))
    h = {"cookie": COOKIE, "host": args.host if not port else f"127.0.0.1:{port}", **(headers or {})}
    try:
        raw = json.dumps(body).encode() if body is not None else None
        if raw:
            h["content-type"] = "application/json"
        conn.request(method, path, body=raw, headers=h)
        r = conn.getresponse()
        data = r.read()
        record(kind, t0, r.status, body=data, anchor=anchor, via="direct" if port else "traefik")
        return r.status, data
    except Exception as e:  # noqa: BLE001
        record(kind, t0, None, error=f"{type(e).__name__}: {e}", anchor=anchor, via="direct" if port else "traefik")
        return None, b""
    finally:
        conn.close()


def send(kind: str, text: str, *, port=None, extra=None):
    anchor = f"{kind}-{uuid.uuid4().hex}"
    h = {"x-account-id": ACCOUNT, "x-op-id": anchor, **(extra or {})}
    status, _ = call(kind, "POST", SEND, port=port, body={"text": f"{text} [op:{anchor}]"}, headers=h, anchor=anchor)
    return anchor, status


FAILED: list[str] = []


def loop(kind: str, every: float, fn) -> None:
    try:
        while not os.path.exists(args.stop_file):
            t = time.time()
            fn()
            time.sleep(max(0.0, every - (time.time() - t)))
    except Exception as e:  # noqa: BLE001
        FAILED.append(f"{kind} worker died: {type(e).__name__}: {e}")


def plain(port: int, path: str):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"null")
    except Exception:  # noqa: BLE001
        return None, None


def leader(port: int):
    status, body = plain(port, "/livez")
    return body.get("leader") if status == 200 and isinstance(body, dict) else None


def boot(port: int):
    status, body = plain(port, "/_sp/boot")
    return body.get("boot_id") if status == 200 and isinstance(body, dict) else None


def stub_holds(marker: str) -> bool:
    return marker in ((plain(args.stub, "/")[1] or {}).get("held") or [])


class Fail(Exception):
    pass


def until(fn, timeout: float, what: str, step: float = 0.2) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return
        time.sleep(step)
    raise Fail(f"timed out after {timeout:.0f} s: {what}")


def recovered(b: str) -> bool:
    for f in sorted(os.listdir(args.logs)):
        if not f.endswith(".log"):
            continue
        text = open(os.path.join(args.logs, f), errors="replace").read()
        if "relay_leader acquired " not in text or f"boot_id={b}" not in text:
            continue
        if "SEND LEDGER RECOVERY FAILED" in text or "relay_leader takeover failed" in text:
            raise Fail(f"boot {b[:8]} takeover/recovery failed, see {f}")
        return "open Send claims turned uncertain at boot" in text
    return False


def sigtermed(b: str) -> bool:
    return os.path.exists(os.path.join(args.logs, f"sigterm-{b}"))


def release(marker: str) -> None:
    c = http.client.HTTPConnection("127.0.0.1", args.stub, timeout=5)
    c.request("POST", f"/release?m={marker}")
    c.getresponse().read()


def hold(kind: str, port: int, marker: str):
    box: dict = {}
    t = threading.Thread(target=lambda: box.update(r=send(kind, f"{marker} across handover", port=port)))
    t.start()
    until(lambda: stub_holds(marker), 60, f"{kind}: send on :{port} reached the stub")
    return t, box


def finish(kind: str, t, box, marker: str) -> str:
    release(marker)
    t.join(120)
    if t.is_alive():
        raise Fail(f"{kind}: no answer 120 s after release")
    op, status = box["r"]
    if status != 200:
        raise Fail(f"{kind}: send answered {status}")
    return op


def outgoing(n: int, port: int, log, not_boot=None) -> str:
    kind, marker = f"out{n}", f"HOLD-out{n}"
    until(lambda: leader(port) is True, 900, f"{kind}: :{port} leads")
    b = boot(port)
    if not b or b == not_boot:
        raise Fail(f"{kind}: :{port} boot {b} is not a new leader")
    until(lambda: recovered(b), 120, f"{kind}: boot {b[:8]} finished takeover recovery")
    t, box = hold(kind, port, marker)
    if leader(port) is not True:
        raise Fail(f"{kind}: :{port} lost the lead before the held send was on the wire")
    log(f"{kind}: on the wire at leader :{port} boot {b[:8]} at {time.time():.3f}")
    until(lambda: sigtermed(b), 900, f"{kind}: SIGTERM reached boot {b[:8]}")
    if not stub_holds(marker) or not t.is_alive():
        raise Fail(f"{kind}: claim was not open when SIGTERM landed")
    time.sleep(2)
    if not t.is_alive():
        raise Fail(f"{kind}: request ended before release")
    log(f"{kind}: SIGTERM seen, claim still open 2 s later at {time.time():.3f}, releasing")
    op = finish(kind, t, box, marker)
    log(f"{kind}: released, 200 anchor={op}")
    return op


def incoming(n: int, port: int, log, not_boot=None) -> str:
    kind, marker = f"held{n}", f"HOLD-in{n}"
    until(lambda: leader(port) is False, 900, f"{kind}: :{port} up as a follower")
    b = boot(port)
    if not b or b == not_boot:
        raise Fail(f"{kind}: :{port} boot {b} is not a new process")
    t, box = hold(kind, port, marker)
    if leader(port) is not False:
        raise Fail(f"{kind}: :{port} took the lead before the held send was on the wire")
    log(f"{kind}: on the wire at follower :{port} boot {b[:8]} at {time.time():.3f}")
    until(lambda: leader(port) is True, 900, f"{kind}: :{port} takes the lead")
    until(lambda: recovered(b), 120, f"{kind}: boot {b[:8]} finished takeover recovery")
    if not stub_holds(marker):
        raise Fail(f"{kind}: claim not open across the takeover")
    log(f"{kind}: :{port} leads + recovered with the claim open at {time.time():.3f}")
    time.sleep(1)
    op = finish(kind, t, box, marker)
    log(f"{kind}: released, 200 anchor={op}")
    return op


def held_all() -> None:
    ops: dict[str, str] = {}

    def log(s):
        print(s, flush=True)

    first = boot(args.relay_port)

    def run(name, fn, *a, **kw):
        try:
            ops[name] = fn(*a, log, **kw)
        except Fail as e:
            FAILED.append(str(e))
            log(f"FAIL {e}")

    def outs():
        run("out1", outgoing, 1, args.relay_port)
        if "out1" in ops and args.held_plan == "overlap":
            run("out2", outgoing, 2, args.alt_port)

    def ins():
        run("held1", incoming, 1, args.alt_port)
        if "held1" in ops:
            run("held2", incoming, 2, args.relay_port, not_boot=first)
    ts = [] if args.held_plan == "none" else [threading.Thread(target=outs)] + ([threading.Thread(target=ins)] if args.held_plan == "overlap" else [])
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    with open(args.held_out, "w") as f:
        f.write(",".join(ops.get(k, "missing") for k in ("out1", "held1", "out2", "held2")))


_sent = [0]
_sent_lock = threading.Lock()


def steady() -> None:
    with _sent_lock:
        _sent[0] += 1
        after = args.after_every and _sent[0] % args.after_every == 0
    send("send", "steady load send", extra={"x-after-op": uuid.uuid4().hex} if after else None)


workers = [threading.Thread(target=loop, args=("inbox", 0.25, lambda: call("inbox", "GET", "/admin/chats/recent")))
           for _ in range(3)]
workers += [threading.Thread(target=loop, args=("page", 0.5, lambda: call("page", "GET", "/login"))) for _ in range(2)]
workers += [threading.Thread(target=loop, args=("send", args.send_every, steady)) for _ in range(args.send_workers)]
if args.held_out:
    workers.append(threading.Thread(target=held_all))
for w in workers:
    w.start()
for w in workers:
    w.join()
for f in FAILED:
    print(f"load FAILED: {f}", flush=True)
raise SystemExit(1 if FAILED else 0)
