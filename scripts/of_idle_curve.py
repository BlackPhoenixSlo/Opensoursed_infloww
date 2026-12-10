from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))
os.environ["OF_CALL_STATS_PATH"] = ""
os.environ.pop("OF_API_ORIGIN", None)

from curl_cffi.const import CurlOpt  # noqa: E402

from of_origin import IMPERSONATE  # noqa: E402
from of_managed_session import ManagedSession  # noqa: E402
from of_session_registry import Registry  # noqa: E402

URL = "https://onlyfans.com/robots.txt"
IDLES = (5, 15, 30, 60, 120, 300)
UPKEEP_TICK_S = 20
LIBCURL_MAXAGE_S = 118
OFF = 10**6
KEEPALIVE = {CurlOpt.TCP_KEEPALIVE: 1, CurlOpt.TCP_KEEPIDLE: 15, CurlOpt.TCP_KEEPINTVL: 15}
MODES = {
    "prod": dict(sweeper=None, maxage=None),
    "default": dict(sweeper=OFF, maxage=LIBCURL_MAXAGE_S),
    "maxage": dict(sweeper=OFF, maxage=3600),
    "keepalive": dict(sweeper=OFF, maxage=3600, opts=KEEPALIVE),
    "upkeep": dict(sweeper=OFF, maxage=3600),
}


class Probe(ManagedSession):
    def _validate(self, kw):
        saved = self.curl_options
        self.curl_options = {k: v for k, v in saved.items() if k not in EXTRA}
        try:
            super()._validate(kw)
        finally:
            self.curl_options = saved

    def ping(self):
        with self._lease() as (_, c):
            c.setopt(CurlOpt.UPKEEP_INTERVAL_MS, 1000)
            return c.upkeep()


EXTRA = {CurlOpt.MAXAGE_CONN, *KEEPALIVE}


def proxy_url(spec):
    host, port, user, password = spec.split(":", 3)
    return f"http://{user}:{password}@{host}:{port}"


def error_fields(e):
    code = getattr(e, "code", None)
    return dict(error=type(e).__name__, code=int(code) if isinstance(code, int) else None)


def last_seq(registry):
    return registry.timings[-1]["seq"] if registry.timings else 0


def fetch(session, registry, label):
    before = last_seq(registry)
    t0 = time.monotonic()
    row = dict(step=label, at=round(time.time(), 3))
    try:
        r = session.get(URL, timeout=20)
        row["status"] = r.status_code
    except Exception as e:
        row.update(error_fields(e))
    row["wall_ms"] = round((time.monotonic() - t0) * 1000)
    sample = next((t for t in reversed(registry.timings) if t["seq"] > before), None)
    if sample is not None:
        row.update(
            idle_s=sample["idle_s"],
            connects=sample["connects"],
            http=sample["http"],
            **{k: round(sample[k] * 1000) for k in ("connect_s", "tls_s", "ttfb_s", "total_s")},
        )
    return row


def outcome(step):
    if "error" in step or "status" not in step:
        return "fail"
    if "connects" not in step:
        return "no-sample"
    return "reuse" if step["connects"] == 0 else "new"


def idle(session, seconds, upkeep, pings):
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        time.sleep(min(left, UPKEEP_TICK_S))
        if upkeep and until - time.monotonic() > 1:
            try:
                pings.append(session.ping())
            except Exception as e:
                pings.append(error_fields(e))


def settings(mode, sweeper=None, maxage=None):
    m = MODES[mode]
    sweeper = sweeper if sweeper is not None else m["sweeper"]
    maxage = maxage if maxage is not None else m["maxage"]
    opts = dict(m.get("opts", {}))
    if maxage is not None:
        opts[CurlOpt.MAXAGE_CONN] = maxage
    return sweeper, opts


def curve(label, spec, mode, idles, out, sweeper=None, maxage=None):
    sweeper, opts = settings(mode, sweeper, maxage)
    registry = Registry() if sweeper is None else Registry(age=sweeper)
    session = Probe(
        registry=registry,
        impersonate=IMPERSONATE,
        proxies={"http": proxy_url(spec), "https": proxy_url(spec)},
        curl_options=opts,
        discard_cookies=True,
    )
    pings = []
    steps = [fetch(session, registry, "cold"), fetch(session, registry, "warm")]
    try:
        for s in idles:
            idle(session, s, mode == "upkeep", pings)
            steps.append(fetch(session, registry, f"idle{s}") | {"idle_target": s})
    finally:
        session.close()
        registry.shutdown()
    out.append(dict(
        proxy=label, mode=mode, sweeper_age=registry.age,
        maxage=opts.get(CurlOpt.MAXAGE_CONN, int(registry.age)), steps=steps, pings=pings,
    ))


def limit(run):
    survived = None
    for st in run["steps"][2:]:
        result = outcome(st)
        if result == "new":
            return survived, st["idle_target"]
        if result == "reuse":
            survived = st["idle_target"]
    return survived, None


def summary(runs):
    lines = [
        "| proxy | mode | sweeper/maxage (s) | cold ms (connect/tls/ttfb/total) | warm total ms "
        "| survives (s) | dropped at (s) | failed | no sample | idle steps |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for run in sorted(runs, key=lambda r: (r["proxy"], list(MODES).index(r["mode"]))):
        cold, warm = run["steps"][0], run["steps"][1]
        ok, drop = limit(run)
        by = {k: [st["step"] for st in run["steps"] if outcome(st) == k] for k in ("fail", "no-sample")}
        steps = " ".join(
            f"{st['idle_target']}:{outcome(st)}({st.get('total_s', st['wall_ms'])})"
            for st in run["steps"][2:]
        )
        lines.append(
            f"| {run['proxy']} | {run['mode']} | {run.get('sweeper_age')}/{run.get('maxage')} "
            f"| {cold.get('connect_s')}/{cold.get('tls_s')}/{cold.get('ttfb_s')}/{cold.get('total_s')} "
            f"| {warm.get('total_s')} ({outcome(warm)}) | {ok} | {drop or '-'} "
            f"| {' '.join(by['fail']) or '-'} | {' '.join(by['no-sample']) or '-'} | {steps} |"
        )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(
        description="Idle-reuse curve of OF connections through real proxies: "
        "GET onlyfans.com/robots.txt only, no accounts, no cookies."
    )
    ap.add_argument("proxies", type=Path, help="lines of `label host:port:user:pass`")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--idles", default=",".join(map(str, IDLES)))
    ap.add_argument("--sweeper-age", type=int, help="override every mode's registry sweeper age (s)")
    ap.add_argument("--maxage", type=int, help="override every mode's native MAXAGE_CONN (s)")
    args = ap.parse_args()
    idles = [int(x) for x in args.idles.split(",")]
    proxies = [
        line.split(None, 1)
        for line in args.proxies.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    runs = []
    threads = [
        threading.Thread(
            target=curve, args=(label, spec.strip(), mode, idles, runs, args.sweeper_age, args.maxage)
        )
        for label, spec in proxies
        for mode in args.modes.split(",")
    ]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            dict(url=URL, started=started, finished=time.time(), idles=idles, runs=runs),
            indent=1,
        )
    )
    print(summary(runs))


if __name__ == "__main__":
    main()
