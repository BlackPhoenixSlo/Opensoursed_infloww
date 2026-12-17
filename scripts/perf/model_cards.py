#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import json
import os
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "demo-shots"))

import dataset  # noqa: E402
from capture import LAUNCH_ARGS, PASSWORD, PHONE  # noqa: E402
from fixtures import Fixtures  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from seed import Api, seed  # noqa: E402
from slop.lib.stack import Stack  # noqa: E402

LOAF_HOOK_JS = """
(() => {
  const s = { loaves: [], inputs: [] };
  window.__mcPerf = s;
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        s.loaves.push({
          blockingMs: e.blockingDuration || 0,
          durationMs: e.duration || 0,
        });
      }
    }).observe({ type: "long-animation-frame", buffered: true });
  } catch {}
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.interactionId) s.inputs.push({ type: e.name, dur: e.duration || 0 });
      }
    }).observe({ type: "event", buffered: true, durationThreshold: 16 });
  } catch {}
})();
"""

CARD_OF_PATHS = (
    "/api/of/v2/users/me",
    "/api/of/v2/subscriptions/count/all",
    "/api/of/v2/subscriptions/subscribers/chart",
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    xs = sorted(vals)
    idx = min(len(xs) - 1, max(0, int(round((p / 100.0) * (len(xs) - 1)))))
    return round(xs[idx], 1)


def _build_next(dist_dir: str) -> None:
    env = os.environ.copy()
    env["NEXT_DIST_DIR"] = dist_dir
    env["RELAY_URL"] = "http://127.0.0.1:18787"
    r = subprocess.run(
        ["pnpm", "exec", "next", "build", "--turbopack"],
        cwd=str(ROOT / "app"),
        env=env,
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        sys.stderr.write(r.stdout[-2000:] + "\n" + r.stderr[-2000:] + "\n")
        raise RuntimeError(f"next build failed ({dist_dir})")


class _NextServer:
    def __init__(self, dist_dir: str, port: int, relay: str, log_path: Path):
        self.dist_dir = dist_dir
        self.port = port
        self.relay = relay
        self.log_path = log_path
        self.proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> _NextServer:
        env = os.environ.copy()
        env["NEXT_DIST_DIR"] = self.dist_dir
        env["RELAY_URL"] = self.relay
        env["PORT"] = str(self.port)
        env["HOSTNAME"] = "127.0.0.1"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._fp = self.log_path.open("w")
        self.proc = subprocess.Popen(
            ["pnpm", "exec", "next", "start", "-H", "127.0.0.1", "-p", str(self.port)],
            cwd=str(ROOT / "app"),
            env=env,
            stdout=self._fp,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return self
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"next start timed out on :{self.port}")

    def __exit__(self, *_exc: object) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._fp.close()


class _NetTracker:
    def __init__(self, fx: Fixtures, app_url: str, relay_url: str, upstream_delay_ms: int):
        self.fx = fx
        self.app_url = app_url
        self.relay_url = relay_url
        self.upstream_delay_ms = upstream_delay_ms
        self.reset()

    def reset(self) -> None:
        self.browser_of = 0
        self.browser_per_model = 0
        self.browser_dashboard = 0
        self.upstream_of = 0

    def handle(self, route: Any, request: Any) -> None:
        url = request.url
        path = url.split("://", 1)[-1].split("/", 1)[-1]
        path = "/" + path.split("?", 1)[0]
        if path == "/admin/stats/per-model":
            self.browser_per_model += 1
        elif path == "/admin/screens/dashboard":
            self.browser_dashboard += 1
        elif path in CARD_OF_PATHS:
            self.browser_of += 1
            self.upstream_of += 1
            if self.upstream_delay_ms > 0:
                time.sleep(self.upstream_delay_ms / 1000.0)
        if path.startswith("/api/of/"):
            status, body = self.fx.of_reply(request.method, url, dict(request.headers))
            if status is not None:
                route.fulfill(status=status, content_type="application/json", body=json.dumps(body))
                return
        route.continue_()


def _reset_perf(page: Any) -> None:
    page.evaluate("() => { if (window.__mcPerf) { window.__mcPerf.loaves = []; window.__mcPerf.inputs = []; } }")


def _read_perf(page: Any) -> dict[str, Any]:
    return page.evaluate("""() => {
      const s = window.__mcPerf || { loaves: [], inputs: [] };
      const blk = s.loaves.map((l) => l.blockingMs || 0);
      const inp = s.inputs.map((i) => i.dur || 0);
      return {
        loaf_n: s.loaves.length,
        blk_max: blk.length ? Math.max(...blk) : 0,
        blk_sum: blk.reduce((a, b) => a + b, 0),
        in_max: inp.length ? Math.max(...inp) : 0,
        cards: document.querySelectorAll('[data-model-avatar]').length,
      };
    }""")


def _measure(page: Any, tracker: _NetTracker, fn: Any, settle_ms: int = 350) -> dict[str, Any]:
    _reset_perf(page)
    tracker.reset()
    t0 = time.monotonic()
    fn()
    page.wait_for_timeout(settle_ms)
    wall_ms = round((time.monotonic() - t0) * 1000.0, 1)
    perf = _read_perf(page)
    return {
        "wall_ms": wall_ms,
        **perf,
        "browser_of": tracker.browser_of,
        "upstream_of": tracker.upstream_of,
        "browser_per_model": tracker.browser_per_model,
        "browser_dashboard": tracker.browser_dashboard,
    }


def _run_once(
    browser: Any,
    app_url: str,
    fx: Fixtures,
    relay_url: str,
    state: dict[str, Any],
    cpu_throttle: int,
    upstream_delay_ms: int,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    tracker = _NetTracker(fx, app_url, relay_url, upstream_delay_ms)

    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, storage_state=state)
    ctx.add_init_script(LOAF_HOOK_JS)
    page = ctx.new_page()
    page.route("**/*", tracker.handle)
    cdp = ctx.new_cdp_session(page)
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu_throttle})

    def _home_cold() -> None:
        page.goto(f"{app_url}/", wait_until="domcontentloaded", timeout=30_000)
        page.locator("[data-model-avatar]").first.wait_for(state="visible", timeout=20_000)

    out["home_cold"] = _measure(page, tracker, _home_cold)

    def _period_switch() -> None:
        tabs = page.locator('[data-track="dash-period"]')
        if tabs.count() >= 2:
            tabs.nth(1).click()
            page.wait_for_timeout(300)

    out["home_period_switch"] = _measure(page, tracker, _period_switch)

    page.goto(f"{app_url}/creators", wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_timeout(300)

    def _home_warm() -> None:
        page.goto(f"{app_url}/", wait_until="domcontentloaded", timeout=30_000)
        page.locator("[data-model-avatar]").first.wait_for(state="visible", timeout=20_000)

    out["home_warm"] = _measure(page, tracker, _home_warm)

    page.goto(f"{app_url}/analytics/creator-reports", wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_timeout(500)

    def _reports_extras() -> None:
        btn = page.locator('button[aria-controls="creator-reports-extras"]').first
        if btn.count():
            btn.click()
            page.locator("[data-model-avatar]").first.wait_for(state="visible", timeout=20_000)

    out["reports_extras"] = _measure(page, tracker, _reports_extras)
    ctx.close()

    mctx = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True, storage_state=state)
    mctx.add_init_script(LOAF_HOOK_JS)
    mpage = mctx.new_page()
    mpage.route("**/*", tracker.handle)
    mcdp = mctx.new_cdp_session(mpage)
    mcdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu_throttle})
    mpage.goto(f"{app_url}/analytics/creator-reports", wait_until="domcontentloaded", timeout=30_000)
    mpage.wait_for_timeout(500)

    def _mobile_to_home() -> None:
        mpage.goto(f"{app_url}/", wait_until="domcontentloaded", timeout=30_000)
        mpage.locator("[data-model-avatar]").first.wait_for(state="visible", timeout=20_000)

    out["mobile_to_home"] = _measure(mpage, tracker, _mobile_to_home)
    mctx.close()
    return out


def _summarize(rows: list[dict[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    keys = list(rows[0].keys())
    summary: dict[str, dict[str, Any]] = {}
    for sc in keys:
        sc_rows = [r[sc] for r in rows]
        summary[sc] = {
            "runs": len(sc_rows),
            "wall_p50": _pct([r["wall_ms"] for r in sc_rows], 50),
            "wall_p95": _pct([r["wall_ms"] for r in sc_rows], 95),
            "blk_max_p50": _pct([r["blk_max"] for r in sc_rows], 50),
            "blk_sum_p50": _pct([r["blk_sum"] for r in sc_rows], 50),
            "loaf_p50": _pct([r["loaf_n"] for r in sc_rows], 50),
            "in_max_p50": _pct([r["in_max"] for r in sc_rows], 50),
            "browser_of_med": round(statistics.median(r["browser_of"] for r in sc_rows), 1),
            "upstream_of_med": round(statistics.median(r["upstream_of"] for r in sc_rows), 1),
            "per_model_med": round(statistics.median(r["browser_per_model"] for r in sc_rows), 1),
            "dashboard_med": round(statistics.median(r["browser_dashboard"] for r in sc_rows), 1),
            "cards_med": round(statistics.median(r["cards"] for r in sc_rows), 1),
            "raw": sc_rows,
        }
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--cpu-throttle", type=int, default=4)
    ap.add_argument("--upstream-delay-ms", type=int, default=0)
    ap.add_argument("--dist-dir", default=".next/perf-model-cards")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--lock", default=str(Path.home() / "oi-tmp" / "nbr-bench.lock"))
    ap.add_argument("--out", default="")
    ap.add_argument("--allow-busy", action="store_true")
    args = ap.parse_args()

    load5 = os.getloadavg()[1]
    if not args.allow_busy and load5 > 40:
        sys.stderr.write(f"HOLD load5={load5:.2f} (> 40)\n")
        return 2

    if not args.skip_build:
        _build_next(args.dist_dir)

    d = dataset.build()
    fx = Fixtures(d)
    port = _free_port()
    app_url = f"http://127.0.0.1:{port}"
    logdir = Path("/tmp/model-cards-bench")
    rows: list[dict[str, dict[str, Any]]] = []

    lock_path = Path(args.lock)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with Stack(ui=False, fault=None, logdir=logdir, app_mode="prod") as st:
        with lock_path.open("a+") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                with _NextServer(args.dist_dir, port, st.relay, logdir / "next.log"), sync_playwright() as pw:
                    browser = pw.chromium.launch(args=LAUNCH_ARGS)
                    boot = browser.new_context()
                    r = boot.request.post(
                        f"{st.relay}/auth/register",
                        data={"username": dataset.OWNER_USERNAME, "password": PASSWORD},
                    )
                    uid = r.json()["user_id"]
                    seed(d, db=st.db, sessions=st.sessions, user_id=uid, api=Api(boot.request, st.relay))
                    state = boot.storage_state()
                    boot.close()

                    for _ in range(args.runs):
                        rows.append(_run_once(
                            browser, app_url, fx, st.relay, state, args.cpu_throttle, args.upstream_delay_ms,
                        ))
                    browser.close()
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)

    summary = _summarize(rows)
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2))
    print(f"=== MODEL CARDS BASELINE ({args.runs} runs, {args.cpu_throttle}x CPU, delay={args.upstream_delay_ms}ms) ===")
    for sc, m in summary.items():
        print(
            f"  {sc:20s}: wall p50={m['wall_p50']}ms p95={m['wall_p95']}ms | "
            f"blk max={m['blk_max_p50']}ms sum={m['blk_sum_p50']}ms loaf={m['loaf_p50']} | "
            f"of={m['browser_of_med']} pm={m['per_model_med']} dash={m['dashboard_med']} cards={m['cards_med']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
