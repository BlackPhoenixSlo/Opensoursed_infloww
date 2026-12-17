import hashlib
import json
import os
import random
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, wait

SMALL_URL = "https://speed.cloudflare.com/__down?bytes=100"
BIG_BYTES = 1_000_000
BIG_URL = f"https://speed.cloudflare.com/__down?bytes={BIG_BYTES}"
SMALL_TIMEOUT_S, BIG_TIMEOUT_S = 15, 20
WORKERS = 8
FREE_SAMPLE, FREE_SEED, FREE_FAST_MIN = 12, 0, 3
CAP_S = 60
WATCH_MBIT, WATCH_MS = 20, 600
ALERT_MBIT, ALERT_MS = 8, 1500
QUALITY_KINDS = ("dead", "rotating", "slow")
SOFT_KINDS = ("rotating", "slow")


class HttpStatus(Exception):
    def __init__(self, msg: str, n: int = 0):
        super().__init__(msg)
        self.bytes = n


def safe_label(label) -> str:
    label = str(label or "")
    if re.fullmatch(r"infloww-[0-9a-f]{8}", label):
        return label
    return "user-" + hashlib.sha256(label.encode()).hexdigest()[:8]


def curl_get(session, url: str, routes: dict, timeout: float) -> tuple[float, int, str | None]:
    t = time.monotonic()
    r = session.get(url, proxies=routes, timeout=timeout)
    body = r.content
    ms = (time.monotonic() - t) * 1000
    try:
        import of_call_counter
        rx, tx = of_call_counter.response_bytes(r)
        of_call_counter.record_bytes(rx, tx, proxied=bool(routes), caller_name="probe:speed")
    except Exception:
        pass
    if r.status_code != 200:
        raise HttpStatus(f"http_{r.status_code}", len(body))
    return ms, len(body), r.headers.get("cf-meta-ip")


def exit_changed(ips: list, verified: object) -> bool:
    seen = {str(ip) for ip in ips if ip}
    if any(len({ip for ip in seen if (":" in ip) == v6}) > 1 for v6 in (False, True)):
        return True
    v = str(verified or "")
    same = [ip for ip in seen if (":" in ip) == (":" in v)]
    return bool(v and same) and all(ip != v for ip in same)


def _exit_id(ip: str) -> str:
    return ("6:" if ":" in ip else "4:") + hashlib.sha256(ip.encode()).hexdigest()[:16]


def probe_one(get, routes: dict, deadline: float, verified: object = None, big: bool = True) -> dict:
    small, ips, got = [], [], 0
    steps = ((SMALL_URL, SMALL_TIMEOUT_S), (SMALL_URL, SMALL_TIMEOUT_S)) + (((BIG_URL, BIG_TIMEOUT_S),) if big else ())
    try:
        for url, cap in steps:
            if time.monotonic() >= deadline:
                return {"error": "cap", "bytes": got}
            ms, n, ip = get(url, routes, min(cap, max(1.0, deadline - time.monotonic())))
            got += n
            ips.append(ip)
            if url == SMALL_URL:
                small.append(ms)
    except Exception as e:
        if isinstance(e, HttpStatus):
            got += e.bytes
        if time.monotonic() >= deadline:
            return {"error": "cap", "bytes": got}
        return {"error": str(e) if isinstance(e, HttpStatus) else type(e).__name__, "bytes": got}
    if time.monotonic() >= deadline:
        return {"error": "cap", "bytes": got}
    out = {"small_ms": round(statistics.median(small)), "bytes": got}
    if big:
        out["mbit"] = round(n * 8 / (ms / 1000) / 1e6, 1)
    else:
        out["small_only"] = True
    if exit_changed(ips, verified):
        out["exit_changed"] = True
    last = next((str(ip) for ip in reversed(ips) if ip), None)
    if last:
        out["exit_id"] = _exit_id(last)
    return out


def level(r: dict) -> str:
    if "error" in r or r.get("exit_changed"):
        return "alert"
    ms, mbit, small = r.get("small_ms"), r.get("mbit"), r.get("small_only") is True
    if ms is None or (mbit is None and not small):
        return "alert"
    if ms > ALERT_MS or (not small and mbit < ALERT_MBIT):
        return "alert"
    if ms > WATCH_MS or (not small and mbit < WATCH_MBIT):
        return "watch"
    return "ok"


def big_probe(p: dict) -> bool:
    return bool(p.get("pool"))


def quality(result: dict, prev_exit: str | None = None) -> str | None:
    err = result.get("error")
    if err:
        return None if err == "cap" or err.startswith("http_") else "dead"
    exit_id = result.get("exit_id")
    if result.get("exit_changed") or (
            prev_exit and exit_id and prev_exit[:2] == exit_id[:2] and prev_exit != exit_id):
        return "rotating"
    return "slow" if level(result) == "alert" else "clean"


def is_free(p: dict, ids_on) -> bool:
    return bool(p.get("pool")) and not ids_on(p) and not p.get("user_id") and not p.get("assigned_session")


def free_pool(entries: list[dict], ids_on) -> list[dict]:
    free = [p for p in entries if is_free(p, ids_on)]
    return random.Random(FREE_SEED).sample(free, min(FREE_SAMPLE, len(free)))


def pool_counts(entries: list[dict], ids_on) -> dict:
    bound = sum(bool(ids_on(p)) for p in entries)
    free = sum(is_free(p, ids_on) for p in entries)
    return {"total": len(entries), "bound": bound, "free": free, "other": len(entries) - bound - free}


def probe_many(jobs: list, probe, *, workers: int, cap_s: float, clock=time.monotonic) -> list[dict]:
    deadline = clock() + cap_s

    def timed(job):
        res = probe(job, deadline)
        return res if clock() <= deadline else {"error": "cap", "bytes": res.get("bytes", 0)}
    ex = ThreadPoolExecutor(workers)
    futs = [ex.submit(timed, job) for job in jobs]
    wait(futs, timeout=max(0.0, deadline - clock()) + 1)
    ex.shutdown(wait=False, cancel_futures=True)
    return [f.result() if f.done() and not f.cancelled() and f.exception() is None else {"error": "cap", "bytes": 0}
            for f in futs]


def probe_all(entries: list[dict], ids_on, routes_of, session_get, cap_s: float = CAP_S) -> list[dict]:
    bound = [(p, ids_on(p)) for p in entries]
    bound = [(p, ids) for p, ids in bound if ids]
    jobs = bound + [(p, None) for p in free_pool(entries, ids_on)]

    def one(job, deadline):
        return probe_one(session_get(), routes_of(job[0]), deadline, job[0].get("verified_ip"),
                         big=big_probe(job[0]))
    out = []
    for (p, ids), res in zip(jobs, probe_many(jobs, one, workers=WORKERS, cap_s=cap_s)):
        res = {k: v for k, v in res.items() if k not in ("exit_id", "bytes")}
        out.append({"label": safe_label(p.get("label")), **({"ids": ids} if ids else {"free": True}), **res,
                    **({"marked": True} if p.get("quality") in QUALITY_KINDS else {})})
    return out


def main() -> None:
    sys.path.insert(0, os.environ.get("PH_SVC", "/app/service"))
    try:
        import proxies
        from curl_cffi import requests as curl_requests
    except Exception as e:
        print(json.dumps({"error": type(e).__name__}), flush=True)
        os._exit(0)

    def session_get():
        s = curl_requests.Session()
        return lambda url, routes, timeout: curl_get(s, url, routes, timeout)
    try:
        entries = proxies.load().get("proxies") or []
        ids_on = getattr(proxies, "ids_on", None) or proxies._ids_on
        print(json.dumps({"pool": pool_counts(entries, ids_on)}), flush=True)
        rows = probe_all(entries, ids_on, proxies.proxies_dict_for_requests, session_get)
        print(json.dumps(rows), flush=True)
    except Exception as e:
        print(json.dumps({"error": type(e).__name__}), flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
