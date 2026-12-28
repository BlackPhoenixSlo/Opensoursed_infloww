from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import fnmatch
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "capture"))
os.environ.pop("CAPTURE_SITE", None)

import blank  # noqa: E402
import drive  # noqa: E402
import gate  # noqa: E402
import mirror  # noqa: E402
import policy  # noqa: E402
import readers  # noqa: E402
import record  # noqa: E402
import sites  # noqa: E402
import store  # noqa: E402
import watch  # noqa: E402

API = "https://apiv3.fansly.com"
WAF_ORIGIN = "https://abc123.edge.sdk.awswaf.com"
WAF_PATH = "/abc/verify"
USERNAME = "plantedcreator"
IDS = [{"role": "creator", "username": USERNAME, "displayName": "Planted Creator",
        "accountId": "900000000000000001"}]


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def decide_table(fails):
    rows = [
        ("GET", "https://cdn3.fansly.com/abc/1.jpg", False, "continue", "continued", False),
        ("HEAD", "https://apiv3.fansly.com/api/v1/account/me", False, "continue", "continued", False),
        ("OPTIONS", "https://apiv3.fansly.com/api/v1/message/ack", False, "continue", "continued", False),
        ("POST", "https://apiv3.fansly.com/api/v1/message/ack?ngsw-bypass=true", False, "fulfill", "faked", False),
        ("POST", "https://apiv3.fansly.com/api/v1/notifications/ack", False, "fulfill", "faked", False),
        ("POST", "https://apiv3.fansly.com/api/v1/status?ngsw-bypass=true", False, "fulfill", "faked", False),
        ("POST", "https://apiv3.fansly.com/api/v1/it/pis", False, "fulfill", "faked", False),
        ("POST", "https://apiv3.fansly.com/api/v1/mediastory/view", False, "fulfill", "faked", False),
        ("PUT", "https://apiv3.fansly.com/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://apiv3.fansly.com/api/v1/message/ack/extra", False, "fail", "halted", True),
        ("POST", "https://apiv3.fansly.com/api/v2/message/ack", False, "fail", "halted", True),
        ("POST", "https://evil.example/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://fansly.com/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://fansly-upload.s3-accelerate.amazonaws.com/x", False, "fail", "halted", True),
        ("POST", "https://api-iam.intercom.io/messenger/web/ping", False, "fulfill", "faked", False),
        ("POST", "https://g2ytx5gg.messenger.intercom-chat.com/messenger/web/ping", False, "fulfill", "faked", False),
        ("PUT", "https://api-iam.intercom.io/messenger/web/ping", False, "fail", "halted", True),
        ("POST", "https://api-iam.intercom.io/messenger/web/events", False, "fail", "halted", True),
        ("POST", "https://metrics.fansly.com/event/track/v1/", False, "fulfill", "faked", False),
        ("POST", "https://metrics.fansly.com/event/track/v2/", False, "fail", "halted", True),
        ("POST", "http://api-iam.intercom.io/messenger/web/ping", False, "fail", "halted", True),
        ("POST", "https://www.google-analytics.com/g/collect", False, "fail", "halted", True),
        ("POST", "https://abc123.edge.sdk.awswaf.com/abc/verify", False, "continue", "waf", False),
        ("POST", "http://abc123.edge.sdk.awswaf.com/abc/verify", False, "fail", "halted", True),
        ("POST", "https://abc123.edge.sdk.awswaf.com:9443/abc/verify", False, "fail", "halted", True),
        ("POST", "https://abc123.edge.sdk.awswaf.com/abc/other", False, "fail", "halted", True),
        ("POST", "https://unlisted.edge.sdk.awswaf.com/abc/verify", False, "fail", "halted", True),
        ("PUT", "https://abc123.edge.sdk.awswaf.com/abc/verify", False, "fail", "halted", True),
        ("POST", "https://awswaf.com.evil.example/verify", False, "fail", "halted", True),
        ("DELETE", "https://apiv3.fansly.com/api/v1/message", False, "fail", "halted", True),
        ("GET", "https://fansly.com/login", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/strangler/Signout", False, "continue", "continued", False),
        ("GET", "https://cdn3.fansly.com/abc/1.jpg", True, "fail", "denied", False),
        ("POST", "https://apiv3.fansly.com/api/v1/message/ack", True, "fail", "denied", False),
        ("POST", "https://abc.edge.sdk.awswaf.com/verify", True, "fail", "denied", False),
    ]
    for method, url, halted, action, decision, halt in rows:
        v = gate.decide(method, url, "XHR", halted, API)
        got = (v.action, v.decision, v.halt)
        check(got == (action, decision, halt),
              f"decide {method} {url} halted={halted}: {got} != {(action, decision, halt)}", fails)
    v = gate.decide("POST", "https://api-iam.intercom.io/messenger/web/ping", "XHR", False, API)
    check((v.status, v.body, v.provenance) == (204, "", "telemetry"), f"intercom ping fake {v}", fails)
    v = gate.decide("POST", "http://127.0.0.1:5555/api/v1/status", "Fetch", False,
                    "http://127.0.0.1:5555")
    check(v.action == "fulfill", "decide fakes On-open paths on the self-test's local origin", fails)
    v = gate.decide("POST", "http://127.0.0.1:5555/sink", "Fetch", False, "http://127.0.0.1:5555")
    check(v.action == "fail" and v.halt, "decide halts a non-On-open POST on the local origin", fails)
    v = gate.decide("post", "https://apiv3.fansly.com/api/v1/message/ack", "XHR", False, API)
    check(v.action == "fulfill", "decide matches the method case-insensitively", fails)
    print("decide: method x host x path x halted table")


def on_open_table(fails):
    rows = {
        "/api/v1/message/ack": "recorded",
        "/api/v1/status": "recorded",
        "/api/v1/it/pis": "unverified",
        "/api/v1/notifications/ack": "unverified",
        "/api/v1/mediastory/view": "unverified",
    }
    for path, prov in rows.items():
        r = gate.on_open_reply("POST", API + path + "?ngsw-bypass=true", API)
        check(r is not None, f"on_open_reply {path} has a reply", fails)
        if r is None:
            continue
        body, provenance = r
        check(provenance == prov, f"on_open_reply {path} provenance {provenance} != {prov}", fails)
        check(json.loads(body)["success"] is True, f"on_open_reply {path} body success", fails)
    body, _ = gate.on_open_reply("POST", API + "/api/v1/status", API)
    resp = json.loads(body)["response"]
    check(set(resp) == {"accountId", "statusId", "lastSeenAt", "updatedAt"} and resp["statusId"] == 1,
          f"on_open_reply /status shape {sorted(resp)}", fails)
    check(json.loads(gate.on_open_reply("POST", API + "/api/v1/message/ack", API)[0])
          == {"success": True}, "on_open_reply /message/ack body", fails)
    check(gate.on_open_reply("GET", API + "/api/v1/message/ack", API) is None,
          "on_open_reply ignores GET", fails)
    check(gate.on_open_reply("POST", "https://other.example/api/v1/message/ack", API) is None,
          "on_open_reply ignores other hosts", fails)
    check(gate.on_open_reply("POST", API + "/api/v1/message/send", API) is None,
          "on_open_reply ignores other paths", fails)
    print("on_open_reply: shapes and provenance")


def redact_table(fails):
    rows = [
        (f"/{USERNAME}", "/{username}"),
        (f"/{USERNAME.upper()}/posts", "/{username}/posts"),
        ("/api/v1/account/900000000000000001", "/api/v1/account/{id}"),
        ("/messages/900544249083420672", "/messages/{id}"),
        ("/api/v1/messaging/groups", "/api/v1/messaging/groups"),
        ("/12345678", "/12345678"),
        ("/123456789", "/{id}"),
        ("/", "/"),
        (f"/@{USERNAME}", "/@{username}"),
        (f"/@{USERNAME.upper()}/posts", "/@{username}/posts"),
        (f"/%40{USERNAME}", "/@{username}"),
        ("/@someoneelse", "/@{username}"),
        ("/@", "/@"),
        ("/a@b", "/a@b"),
    ]
    for path, want in rows:
        got = gate.redact_path(path, IDS)
        check(got == want, f"redact_path {path!r} -> {got!r} != {want!r}", fails)
    check(gate.redact_path(f"/{USERNAME}", []) == f"/{USERNAME}",
          "redact_path with no identities leaves names", fails)
    check(gate.redact_path(f"/@{USERNAME}", []) == "/@{username}",
          "redact_path takes any /@ segment as a username, identities read or not", fails)
    uuid_ids = [{"role": "creator", "username": "u", "accountId": "3F2B8C1E-9A4D-4E6F-8B7A-1C2D3E4F5A6B"}]
    got = gate.redact_path("/api/creator/3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b/posts", uuid_ids)
    check(got == "/api/creator/{id}/posts", f"redact_path redacts a known UUID account id: {got!r}", fails)
    for path, want in (("/api/v1/messages/with/uidStranger_0123456789-abcdefghijklmnopqrstuv", "/api/v1/messages/with/{id}"),
                       ("/api/v2/features-tips-notifications/should-show", "/api/v2/features-tips-notifications/should-show")):
        got = gate.redact_path(path, [])
        check(got == want, f"redact_path takes a long token nobody listed as an id: {got!r}", fails)
    print("redact_path: username, /@username, known account ids, 9+ digit ids and long tokens")


def stale_table(fails):
    rows = [(None, 100.0, 2.0, True), (99.0, 100.0, 2.0, False), (98.0, 100.0, 2.0, False),
            (97.9, 100.0, 2.0, True), (101.0, 100.0, 2.0, False)]
    for beat, now, max_age, want in rows:
        check(gate.is_stale(beat, now, max_age) is want,
              f"is_stale({beat}, {now}, {max_age}) != {want}", fails)
    print("is_stale: edges")


def binds_table(fails):
    ok = {"pass": True, "browser_id": "b1", "cases": []}
    check(gate.selftest_binds(ok, "b1") is None, "selftest_binds passes a matching self-test", fails)
    for st, bid, label in [(None, "b1", "missing"),
                           ({"pass": False, "browser_id": "b1"}, "b1", "failed"),
                           (ok, "b2", "other browser id")]:
        r = gate.selftest_binds(st, bid)
        check(isinstance(r, str) and "self-test" in r, f"selftest_binds refuses {label}: {r!r}", fails)
    print("selftest_binds: missing, failed, other browser")

    blanked = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": "http://127.0.0.1:5/t/page.html"}]
    check(gate.unblanked_refusal(blanked) is None, "unblanked_refusal passes blank and non-Fansly tabs", fails)
    for t in ({"type": "page", "url": "https://fansly.com/home"},
              {"type": "iframe", "url": "https://apiv3.fansly.com/x"}):
        r = gate.unblanked_refusal(blanked + [t])
        check(isinstance(r, str) and "blank" in r, f"unblanked_refusal refuses an open {t['type']}: {r!r}", fails)
    check(gate.unblanked_refusal(blanked + [{"type": "service_worker", "url": "https://fansly.com/sw.js"}]) is None,
          "unblanked_refusal skips a site service worker (blank never closes it, gate attach freezes it)", fails)
    print("unblanked_refusal: any Fansly page/frame refused, service workers left to the freeze")


def fanvue_table(fails):
    fv = sites.FANVUE.api_origin
    rows = [
        ("GET", "https://cdn.fanvue.com/abc/1.jpg", False, "continue", "continued", False),
        ("HEAD", fv + "/me", False, "continue", "continued", False),
        ("OPTIONS", fv + "/messages", False, "continue", "continued", False),
        ("POST", fv + "/api/v1/message/ack", False, "fulfill", "faked", False),
        ("POST", fv + "/messages", False, "fail", "halted", True),
        ("PUT", fv + "/messages/1/read", False, "fail", "halted", True),
        ("DELETE", fv + "/messages/1", False, "fail", "halted", True),
        ("POST", "https://www.fanvue.com/api/purchase", False, "fail", "halted", True),
        ("POST", API + "/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://api-iam.intercom.io/messenger/web/ping", False, "fulfill", "faked", False),
        ("POST", "https://metrics.fansly.com/event/track/v1/", False, "fail", "halted", True),
        ("POST", "https://g2ytx5gg.messenger.intercom-chat.com/messenger/web/ping", False, "fail", "halted", True),
        ("POST", "https://www.fanvue.com/activity/events", False, "fulfill", "faked", False),
        ("POST", "https://www.fanvue.com/activity/events/x", False, "fail", "halted", True),
        ("POST", "https://www.fanvue.com/api/v1/messages", False, "fail", "halted", True),
        ("PUT", "https://www.fanvue.com/activity/events", False, "fail", "halted", True),
        ("POST", "https://api2.amplitude.com/2/httpapi", False, "fulfill", "faked", False),
        ("POST", "https://o1059622.ingest.sentry.io/api/6048544/envelope/?sentry_key=k", False, "fulfill", "faked",
         False),
        ("POST", "https://sockjs-eu.pusher.com/pusher/app/k/123/abc/xhr_streaming?t=1", False, "fulfill", "faked",
         False),
        ("POST", "https://sockjs-eu.pusher.com/pusher/app/k/123/abc/xhr_send", False, "fulfill", "faked", False),
        ("POST", "http://sockjs-eu.pusher.com/pusher/app/k/123/abc/xhr_send", False, "fail", "halted", True),
        ("POST", "https://sockjs-eu.pusher.com/other", False, "fail", "halted", True),
        ("POST", "https://evil.sockjs-eu.pusher.com/pusher/app/k", False, "fail", "halted", True),
        ("DELETE", "https://sockjs-eu.pusher.com/pusher/app/k", False, "fail", "halted", True),
        ("POST", "https://api.onesignal.com/apps/a/users", False, "fulfill", "faked", False),
        ("POST", "https://evil.example/x", False, "fail", "halted", True),
        ("POST", WAF_ORIGIN + WAF_PATH, False, "continue", "waf", False),
        ("GET", "https://www.fanvue.com/", True, "fail", "denied", False),
        ("POST", fv + "/messages", True, "fail", "denied", False),
    ]
    with patch.object(gate, "SITE", sites.FANVUE), \
            patch.object(policy, "WAF_ENDPOINTS", {(WAF_ORIGIN, WAF_PATH)}):
        for method, url, halted, action, decision, halt in rows:
            v = gate.decide(method, url, "XHR", halted, fv)
            got = (v.action, v.decision, v.halt)
            check(got == (action, decision, halt),
                  f"fanvue decide {method} {url} halted={halted}: {got} != {(action, decision, halt)}", fails)
        blanked = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": "https://fansly.com/home"},
                   {"type": "page", "url": "https://notfanvue.com/x"}]
        check(gate.unblanked_refusal(blanked) is None, "fanvue unblanked_refusal passes non-Fanvue tabs", fails)
        for url in ("https://fanvue.com/", "https://www.fanvue.com/messages", "https://api.fanvue.com/x"):
            r = gate.unblanked_refusal(blanked + [{"type": "page", "url": url}])
            check(isinstance(r, str) and "Fanvue" in r, f"fanvue unblanked_refusal refuses {url}: {r!r}", fails)
    check(gate.decide("POST", "https://sockjs-eu.pusher.com/pusher/app/k/1/a/xhr_send", "XHR", False, API).halt,
          "Fanvue telemetry prefixes do not fake under Fansly", fails)
    owned = sorted(e for e in sites.FANVUE.telemetry if sites.FANVUE.owns("https://" + e[0]))
    check(owned == [("www.fanvue.com", "/activity/events")],
          f"the only faked Fanvue-owned write is the first-party analytics proxy: {owned}", fails)
    check(not any(sites.FANVUE.owns("https://" + h) for h, _ in sites.FANVUE.telemetry_prefixes),
          "no Fanvue host is faked by prefix", fails)
    check(all(p.startswith("/") and len(p) > 1 for _, p in sites.FANVUE.telemetry_prefixes),
          "every telemetry prefix names a path, never a whole host", fails)
    env = {k: v for k, v in os.environ.items() if k != "CAPTURE_SITE"}
    probe = "import gate, record, mirror; print(gate.API_ORIGIN, gate.DEFAULT_ROOT.name, len(gate.SITE.telemetry), " \
            "record.API_HOST, mirror.WEB_ORIGIN)"
    probe2 = "import gate, drive, mirror; print(mirror.PLAN_PATH.name, len(mirror.REQUIRED['routes']), " \
             "len(mirror.REQUIRED['states']), gate.SITE.capture_port, ','.join(sorted(gate.SITE.user_media_labels)), " \
             "gate.SITE.thread_query, len(gate.SITE.telemetry_prefixes))"
    for site, want, want2 in (
            (None, f"{API} fansly-live-capture 3 apiv3.fansly.com https://fansly.com",
             "mirror_plan.json 56 34 9231 cdn3,mediav2 None 0"),
            ("fanvue", f"{fv} fanvue-live-capture 14 api.fanvue.com https://www.fanvue.com",
             "mirror_plan.fanvue.json 136 125 9261 media chat 4")):
        for code, expect in ((probe, want), (probe2, want2)):
            p = subprocess.run([sys.executable, "-c", code], cwd=HERE / "capture", capture_output=True, text=True,
                               timeout=30, env=env if site is None else {**env, "CAPTURE_SITE": site})
            check(p.stdout.strip() == expect, f"CAPTURE_SITE={site} wiring: {p.stdout.strip()!r} != {expect!r}",
                  fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30, env={**env, "CAPTURE_SITE": "bogus"})
    check(p.returncode != 0 and "CAPTURE_SITE" in p.stderr, f"unknown CAPTURE_SITE refused: {p.stderr[-200:]}", fails)
    print("fanvue: same decide rules on Fanvue hosts, own telemetry faked, Fansly's not, CAPTURE_SITE wiring")


def mym_table(fails):
    my = sites.MYM.api_origin
    rows = [
        ("GET", "https://media.prod-v2.mym.fans/abc/1.jpg", False, "continue", "continued", False),
        ("GET", "https://styx.mym.fans/v1/messaging/events", False, "continue", "continued", False),
        ("HEAD", "https://api.mym.fans/creators/me", False, "continue", "continued", False),
        ("OPTIONS", my + "/v1/chats", False, "continue", "continued", False),
        ("POST", my + "/v1/chats/123/ack", False, "fail", "halted", True),
        ("POST", my + "/v2/chats/messages", False, "fail", "halted", True),
        ("POST", my + "/v2/pushes", False, "fail", "halted", True),
        ("POST", my + "/v1/seen-items/x", False, "fail", "halted", True),
        ("PATCH", "https://api.mym.fans/creators/me", False, "fail", "halted", True),
        ("DELETE", my + "/v1/cloud/medias", False, "fail", "halted", True),
        ("POST", "https://creators.mym.fans/app/ajax/chat/fan/1/live", False, "fail", "halted", True),
        ("POST", "https://mym.fans/app/ajax/update_email", False, "fail", "halted", True),
        ("POST", "https://sentry.mym-service.tech/api/10/other/", False, "fail", "halted", True),
        ("POST", "http://sentry.mym-service.tech/api/10/envelope/", False, "fail", "halted", True),
        ("PUT", "https://mympierreqvocc.dataplane.rudderstack.com/v1/track", False, "fail", "halted", True),
        ("POST", "https://mympierreqvocc.dataplane.rudderstack.com/beacon/v1/batch", False, "fail", "halted", True),
        ("POST", API + "/api/v1/status", False, "fail", "halted", True),
        ("POST", "https://api-iam.intercom.io/messenger/web/ping", False, "fail", "halted", True),
        ("POST", "https://metrics.fansly.com/event/track/v1/", False, "fail", "halted", True),
        ("POST", "https://www.fanvue.com/activity/events", False, "fail", "halted", True),
        ("POST", "https://evil.example/x", False, "fail", "halted", True),
        ("GET", "https://creators.mym.fans/app/login", False, "continue", "continued", False),
        ("GET", "https://creators.mym.fans/app/login?logout=true", False, "fail", "halted", True),
        ("HEAD", "https://creators.mym.fans/app/login?logout=true", False, "fail", "halted", True),
        ("GET", "https://creators.mym.fans/app/chat", True, "fail", "denied", False),
        ("POST", "https://sentry.mym-service.tech/api/10/envelope/", True, "fail", "denied", False),
    ]
    rows += [("POST", f"https://{h}{p}", False, "fulfill", "faked", False) for h, p in sorted(sites.MYM.telemetry)]
    check(not any(h == "mym.fans" or h.endswith(".mym.fans") for h, _ in sites.MYM.telemetry),
          "no MYM telemetry fake on a mym.fans host", fails)
    with patch.object(gate, "SITE", sites.MYM):
        for method, url, halted, action, decision, halt in rows:
            v = gate.decide(method, url, "XHR", halted, my)
            got = (v.action, v.decision, v.halt)
            check(got == (action, decision, halt),
                  f"mym decide {method} {url} halted={halted}: {got} != {(action, decision, halt)}", fails)
        v = gate.decide("POST", "https://sentry.mym-service.tech/api/20/envelope/?sentry_version=7", "Fetch", False, my)
        check((v.status, v.body, v.provenance) == (204, "", "telemetry"), f"mym sentry fake {v}", fails)
        blanked = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": "https://fansly.com/home"},
                   {"type": "page", "url": "https://www.fanvue.com/home"}, {"type": "page", "url": "https://notmym.fans/x"},
                   {"type": "page", "url": "https://sentry.mym-service.tech/x"}]
        check(gate.unblanked_refusal(blanked) is None, "mym unblanked_refusal passes non-MYM tabs", fails)
        for url in ("https://mym.fans/app/feed", "https://creators.mym.fans/app/chat", "https://styx.mym.fans/x",
                    "https://cdn.mym.fans/build/x.js"):
            r = gate.unblanked_refusal(blanked + [{"type": "page", "url": url}])
            check(isinstance(r, str) and "MYM" in r, f"mym unblanked_refusal refuses {url}: {r!r}", fails)
    env = {k: v for k, v in os.environ.items() if k != "CAPTURE_SITE"}
    probe = "import gate, record, mirror; print(gate.API_ORIGIN, gate.DEFAULT_ROOT.name, len(gate.SITE.telemetry), " \
            "record.API_HOST, mirror.WEB_ORIGIN)"
    want = f"{my} mym-live-capture {len(sites.MYM.telemetry)} styx.mym.fans https://creators.mym.fans"
    p = subprocess.run([sys.executable, "-c", probe], cwd=HERE / "capture", capture_output=True, text=True,
                       timeout=30, env={**env, "CAPTURE_SITE": "mym"})
    check(p.stdout.strip() == want, f"CAPTURE_SITE=mym wiring: {p.stdout.strip()!r} != {want!r}", fails)
    errs = mirror.check_plan(mirror.load_plan(HERE / "capture" / "mirror_plan.mym.json"), None)
    check(errs == [], f"mirror_plan.mym.json passes check_plan: {errs}", fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30, env={**env, "CAPTURE_SITE": "mym"})
    check(p.returncode == 1 and "no required routes" in p.stdout and "no required states" in p.stdout
          and "unknown placeholder" not in p.stdout,
          f"MYM plan without coverage requirements must fail: {p.stdout!r}", fails)
    print("mym: same decide rules on MYM hosts, MYM telemetry faked, others not, CAPTURE_SITE wiring, plan")


def loyalfans_table(fails):
    lf = sites.LOYALFANS.api_origin
    rows = [
        ("GET", "https://cdn-static.loyalfans.com/main-QCYOUW2H.js", False, "continue", "continued", False),
        ("GET", lf + "/api/v1/messages/with/abc?mid=", False, "fail", "halted", True),
        ("HEAD", lf + "/api/v1/Messages/with/abc", False, "fail", "halted", True),
        ("GET", lf + "/api/v1/messages/without", False, "continue", "continued", False),
        ("GET", "https://interact.loyalfans.com/socket.io/?EIO=4&transport=polling", False, "fail", "refused", False),
        ("GET", lf + "/socket.io/?EIO=4&transport=polling", False, "fail", "refused", False),
        ("GET", "https://example.com/socket.io/?EIO=4&transport=polling", False, "continue", "continued", False),
        ("GET", lf + "/api/v2/application/idv/session", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/settings/payout-method/idv/session", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/application/idv/status", False, "fail", "refused", False),
        *[("GET", f"{lf}/api/{p}", False, "fail", "refused", False) for p in (
            "alternative-pay/abc", "v1/confirm-email-unsubscribe/abc", "v1/check-email-unsubscribe/abc", "v1/sign/campaign",
            "v1/chat/history/abc", "v2/away", "v2/charge/abc", "v2/download/abc", "v2/settings/payout-method/idv/status",
            "v2/funds/exports", "v2/tracking-links/export", "v2/tracking-links/abc/conversions/export")],
        *[("GET", f"{lf}/api/{p}", False, "continue", "continued", False) for p in (
            "v2/tracking-links", "v2/tracking-links/abc", "v2/tracking-links/abc/conversions", "v2/downloads", "v1/chat")],
        ("GET", lf + "/api/v2/application/idv/sessions", False, "continue", "continued", False),
        ("GET", lf + "/api/v2/age-verification/session/incode", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/age-verification/session/yoti/abc", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/age-verification", False, "continue", "continued", False),
        ("GET", lf + "/api/v2/setup/account-sync", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/setup", False, "continue", "continued", False),
        ("GET", lf + "/api/v1/messages/unread/counter", False, "continue", "continued", False),
        ("HEAD", lf + "/api/v1/auth/user/me", False, "continue", "continued", False),
        ("OPTIONS", lf + "/api/v2/messages", False, "continue", "continued", False),
        ("GET", lf + "/api/v1/messages/mark-conversation/read/abc", False, "fail", "refused", False),
        ("GET", lf + "/api/v1/messages/mark-conversation/unread/abc", False, "fail", "refused", False),
        ("GET", lf + "/api/v1/messages/mark-conversations-as-read/read", False, "fail", "refused", False),
        ("HEAD", lf + "/API/v1/messages/Mark-Conversation/read/abc", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/friendship/confirm-friend-request/abc", False, "fail", "refused", False),
        ("GET", lf + "/api/v2/friendship/status/abc", False, "continue", "continued", False),
        ("GET", lf + "/oauth/abc", False, "fail", "refused", False),
        ("GET", f"{lf}/api/v2/messages/gallery/{LF_UID}", False, "fail", "refused", False),
        ("GET", f"{lf}/api/v2/friendship/follow/{LF_UID}", False, "fail", "refused", False),
        ("POST", lf + "/api/v2/messages/send-message", False, "fail", "halted", True),
        ("POST", lf + "/api/v2/messages/mass-message/bundle", False, "fail", "halted", True),
        ("POST", lf + "/api/v2/messages", False, "continue", "read_post", False),
        *[("POST", f"{lf}/api/{p}", False, "fulfill", "faked", False) for p in (
            "v2/features-tips-notifications/should-show", "v2/social/recent-media/abc", "v1/notifications")],
        *[("POST", f"{lf}/api/{p}", False, "fail", "halted", True) for p in (
            "v2/features-tips-notifications/should-show/dismiss", "v2/features-tips-notifications/global/dismiss",
            "v2/social/recent-media", "v2/social/recent-media/a/b", "v2/social/photos/abc", "v1/notifications/mark-read",
            "v1/notifications/mark-read-all", "v1/notifications/counter", "v1/notifications/abc")],
        ("POST", lf + "/api/v2/messages/send-message", False, "fail", "halted", True),
        ("POST", lf + "/api/v1/logout", False, "fail", "halted", True),
        ("POST", lf + "/api/v1/auth/refresh-token", False, "fail", "halted", True),
        ("DELETE", lf + "/api/v1/messages/delete-conversation/abc", False, "fail", "halted", True),
        ("PUT", lf + "/api/v2/application/profile", False, "fail", "halted", True),
        ("POST", "https://lfmetrics.loyalfans.com/", False, "fail", "halted", True),
        ("POST", "https://interact.loyalfans.com/socket.io/?EIO=4&transport=polling", False, "fail", "halted", True),
        ("POST", "https://pagead2.googlesyndication.com/ccm/collect?en=page_view", False, "fulfill", "faked", False),
        ("POST", "https://pagead2.googlesyndication.com/ccm/other", False, "fail", "halted", True),
        ("PUT", "https://www.google-analytics.com/g/collect", False, "fail", "halted", True),
        ("POST", "http://www.google-analytics.com/g/collect", False, "fail", "halted", True),
        ("POST", "https://firebaseinstallations.googleapis.com/v1/projects/a/installations", False, "fulfill", "faked",
         False),
        ("POST", "https://firebaseinstallations.googleapis.com/v2/x", False, "fail", "halted", True),
        ("POST", "https://sentry.mym-service.tech/api/10/envelope/", False, "fail", "halted", True),
        ("POST", API + "/api/v1/status", False, "fail", "halted", True),
        ("POST", "https://evil.example/x", False, "fail", "halted", True),
        ("GET", lf + "/messages", True, "fail", "denied", False),
        ("POST", "https://www.google-analytics.com/g/collect", True, "fail", "denied", False),
    ]
    rows += [("POST", f"https://{h}{p}", False, "fulfill", "faked", False)
             for h, p in sorted(sites.LOYALFANS.telemetry)]
    check(not any(sites.LOYALFANS.owns("https://" + h)
                  for h, _ in sites.LOYALFANS.telemetry | sites.LOYALFANS.telemetry_prefixes),
          "no LoyalFans telemetry fake on a loyalfans.com host", fails)
    with patch.object(gate, "SITE", sites.LOYALFANS):
        for method, url, halted, action, decision, halt in rows:
            v = gate.decide(method, url, "XHR", halted, lf)
            got = (v.action, v.decision, v.halt)
            check(got == (action, decision, halt),
                  f"loyalfans decide {method} {url} halted={halted}: {got} != {(action, decision, halt)}", fails)
        blanked = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": "https://mym.fans/app/feed"},
                   {"type": "page", "url": "https://notloyalfans.com/x"}]
        check(gate.unblanked_refusal(blanked) is None, "loyalfans unblanked_refusal passes other tabs", fails)
        for url in ("https://www.loyalfans.com/messages", "https://loyalfans.com/", "https://interact.loyalfans.com/x"):
            r = gate.unblanked_refusal(blanked + [{"type": "page", "url": url}])
            check(isinstance(r, str) and "LoyalFans" in r, f"loyalfans unblanked_refusal refuses {url}: {r!r}", fails)
    check(sites.port_refusal(sites.PRIVACY, 9273) == "port :9273 is reserved for loyalfans",
          "the LoyalFans creator port is reserved", fails)
    env = {**{k: v for k, v in os.environ.items() if k != "CAPTURE_SITE"}, "CAPTURE_SITE": "loyalfans"}
    probe = "import gate, record, mirror; print(gate.API_ORIGIN, gate.DEFAULT_ROOT.name, len(gate.SITE.telemetry), " \
            "record.API_HOST, mirror.WEB_ORIGIN)"
    want = f"{lf} loyalfans-live-capture {len(sites.LOYALFANS.telemetry)} www.loyalfans.com {lf}"
    p = subprocess.run([sys.executable, "-c", probe], cwd=HERE / "capture", capture_output=True, text=True,
                       timeout=30, env=env)
    check(p.stdout.strip() == want, f"CAPTURE_SITE=loyalfans wiring: {p.stdout.strip()!r} != {want!r}", fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30, env=env)
    check(p.returncode == 0 and "plan OK" in p.stdout,
          f"LoyalFans plan covers its required rows: {p.stdout!r}", fails)
    plan = json.loads((HERE / "capture" / sites.LOYALFANS.plan).read_text())
    plan = plan if isinstance(plan, list) else plan["entries"]
    must = [e for e in plan if not e.get("optional") or e.get("variant") in ("dark", "phone")]
    check(set(sites.LOYALFANS.required_routes) == {e["url"] for e in must if e["kind"] == "page"}
          and set(sites.LOYALFANS.required_states) == {e["id"] for e in must if e["kind"] == "state"}
          and len(sites.LOYALFANS.required_routes) == 34 and len(sites.LOYALFANS.required_states) == 44,
          "LoyalFans requires every non-optional row and the dark and phone rows", fails)
    print("loyalfans: GET writes refused, third-party beacons faked, own hosts never, CAPTURE_SITE wiring, plan")


LF_HOST = "www.loyalfans.com"
LF_READ = "/api/v2/PM/list"


def _lf(*paths, **kw):
    return dataclasses.replace(sites.LOYALFANS, read_posts=frozenset((LF_HOST, p) for p in paths), **kw)


def read_post_table(fails):
    url = f"https://{LF_HOST}{LF_READ}"
    passed, halted = ("continue", "read_post", False), ("fail", "halted", True)
    rows = [
        ("POST", url, passed), ("post", url, passed), ("POST", url + "?page=2&ngsw-bypass=true", passed),
        ("GET", url, ("continue", "continued", False)),
        ("PUT", url, halted), ("PATCH", url, halted), ("DELETE", url, halted),
        ("POST", url + "/", halted), ("POST", url + "/partner/abc", halted), ("POST", url + ";x=1", halted),
        ("POST", url.replace("/PM/", "/%50M/"), halted), ("POST", url.replace("/PM/", "%2FPM/"), halted),
        ("POST", url.replace("/PM/", "/x/../PM/"), halted), ("POST", url.replace("/PM/", "//PM/"), halted),
        ("POST", url.replace("/PM/", "/pm/"), halted),
        ("POST", url.replace("https:", "http:"), halted),
        ("POST", url.replace(LF_HOST, LF_HOST + ":8443"), halted), ("POST", url.replace(LF_HOST, LF_HOST + ":443"), halted),
        ("POST", url.replace(LF_HOST, LF_HOST + ":"), halted),
        ("POST", url.replace(LF_HOST, "u:p@" + LF_HOST), halted), ("POST", url.replace(LF_HOST, "@" + LF_HOST), halted),
        ("POST", url.replace(LF_HOST, "evil.example@" + LF_HOST), halted),
        ("POST", url.replace(LF_HOST, LF_HOST + "@evil.example"), halted),
        ("POST", url.replace(LF_HOST, LF_HOST + "."), halted), ("POST", url.replace(LF_HOST, "loyalfans.com"), halted),
        ("POST", url.replace(LF_HOST, LF_HOST + ".evil.example"), halted),
        ("POST", url.replace(LF_HOST, "www-loyalfans.com"), halted),
        ("POST", f"https://{LF_HOST}/api/v2/messages/send-message", halted),
    ]
    with patch.object(gate, "SITE", _lf(LF_READ)):
        for method, u, want in rows:
            v = gate.decide(method, u, "XHR", False, sites.LOYALFANS.api_origin)
            check((v.action, v.decision, v.halt) == want, f"read_post {method} {u}: {v} != {want}", fails)
        v = gate.decide("POST", url, "XHR", True, sites.LOYALFANS.api_origin)
        check((v.action, v.decision) == ("fail", "denied"), f"read_post after a halt: {v}", fails)
        v = gate.decide("POST", url, "XHR", False, sites.LOYALFANS.api_origin)
        line = gate.request_line(1.0, "s", "page", {"method": "POST", "url": url + "?q=1", "postData": "SECRETBODY"},
                                 "XHR", v, IDS)
        check((line["decision"], line["host"], line["path"], line["query_keys"])
              == ("read_post", LF_HOST, LF_READ, ["q"]) and "SECRETBODY" not in json.dumps(line),
              f"read_post log line: {line}", fails)

        def run_backstop(u, deny_all=False, method="POST"):
            conn = _sw_conn()
            b, sdir = _sw_backstop(conn)
            b.deny_all = deny_all
            asyncio.run(b.paused("s-p", {"requestId": "r", "request": {"method": method, "url": u}}))
            return ([m for m, *_ in conn.calls if m.startswith("Fetch.")], b.deny_all, (sdir / "HALT").exists(),
                    [ln["decision"] for ln in _jsonl(sdir)])
        check(run_backstop(url) == (["Fetch.continueRequest"], False, False, ["read_post"]),
              f"watchdog passes and logs a listed read POST: {run_backstop(url)}", fails)
        check(run_backstop(url, method="GET") == (["Fetch.continueRequest"], False, False, []),
              f"watchdog leaves a plain read unlogged: {run_backstop(url, method='GET')}", fails)
        check(run_backstop(url + "/") == (["Fetch.failRequest"], True, True, ["halted"]),
              f"watchdog halts an unlisted POST: {run_backstop(url + '/')}", fails)
        check(run_backstop(url, True) == (["Fetch.failRequest"], True, False, ["denied"]),
              f"watchdog denies a listed read POST after a halt: {run_backstop(url, True)}", fails)

    for site, path, query, want in (
            (_lf("/api/v1/messages/with/abc"), "/api/v1/messages/with/abc", "", "halted"),
            (_lf("/api/v2/setup/account-sync"), "/api/v2/setup/account-sync", "", "halted"),
            (_lf(LF_READ, blocked_gets=frozenset({(LF_READ.lower(), "logout")})), LF_READ, "?logout=1", "halted"),
            (_lf(LF_READ, blocked_gets=frozenset({(LF_READ.lower(), "logout")})), LF_READ, "", "read_post"),
            (_lf(LF_READ, telemetry=frozenset({(LF_HOST, LF_READ)})), LF_READ, "", "faked")):
        with patch.object(gate, "SITE", site):
            v = gate.decide("POST", f"https://{LF_HOST}{path}{query}", "XHR", False, site.api_origin)
        check(v.decision == want, f"refusals win over the read-POST list {path}{query}: {v}", fails)
    ack = dataclasses.replace(sites.FANSLY, read_posts=frozenset({("apiv3.fansly.com", "/api/v1/message/ack")}))
    with patch.object(gate, "SITE", ack):
        check(gate.decide("POST", API + "/api/v1/message/ack", "XHR", False, API).decision == "faked",
              "an On-open reply wins over the read-POST list", fails)
    for site in sites.SITES.values():
        if site is not sites.LOYALFANS:
            check(not _lf_posts(site), f"{site.key} ships an empty read-POST list", fails)
        with patch.object(gate, "SITE", site):
            check(gate.decide("POST", url, "XHR", False, site.api_origin).halt, f"{site.key} still halts {url}", fails)

    r = Root()
    lf_get = "/api/v1/messages/with/abc"
    for i, (name, ln, site, want) in enumerate((
            ("listed", req("POST", "read_post", host=LF_HOST, path=LF_READ), _lf(LF_READ), None),
            ("other path", req("POST", "read_post", host=LF_HOST, path=LF_READ + "/x"), _lf(LF_READ), "read-POST list"),
            ("other host", req("POST", "read_post", host="loyalfans.com", path=LF_READ), _lf(LF_READ), "read-POST list"),
            ("PUT", req("PUT", "read_post", host=LF_HOST, path=LF_READ), _lf(LF_READ), "read-POST list"),
            ("empty list", req("POST", "read_post", host=LF_HOST, path=LF_READ), sites.LOYALFANS, "read-POST list"),
            ("listed session path", req("POST", "read_post", host=LF_HOST, path=lf_get), _lf(lf_get), "session_paths"),
            ("session GET", req("GET", "continued", host=LF_HOST, path=lf_get), sites.LOYALFANS, "session_paths"),
            ("polling GET", req("GET", "continued", host="interact.loyalfans.com", path="/socket.io/"),
             sites.LOYALFANS, "session_paths"),
            ("encoded session GET", req("GET", "continued", host=LF_HOST, path="/api/v1/x%2f..%2flogout"),
             sites.LOYALFANS, "session_paths"),
            ("refused session GET", req("GET", "refused", host=LF_HOST, path=lf_get), sites.LOYALFANS, None),
            ("plain GET", req("GET", "continued", host=LF_HOST, path="/api/v1/messages/unread"), sites.LOYALFANS, None),
            ("same path elsewhere", req("GET", "continued", host="example.com", path=lf_get), sites.LOYALFANS, None),
            ("no session_paths", req("GET", "continued", host=LF_HOST, path=lf_get), sites.FANSLY, None))):
        res = gate.audit(r.session(f"rp-{i}", swept(site, [ARMED, ln, STOPPED]), UNREAD), 100.0, site)
        ok = res.passed if want is None else len(res.failures) == 1 and want in res.failures[0]
        check(ok, f"audit read_post {name}: {res.failures}", fails)
    print("read_post: exact host and path only, refusals first, watchdog and audit agree, only LoyalFans lists any")


LF_WRITE = re.compile(
    r"(^|[/_-])(send|unsend|delete|remove|follow|unfollow|friendship|tip|buy|upload|settings|refresh|view|dismiss|create"
    r"|update|edit|set|add|save|change|make|move|rename|block|unblock|post-now|post-scheduled-post|bundle|unsubscribe"
    r"|approve|confirm|invite|release|stop|start|enable|disable|opt|touch|favorite|like|react|vote|pin|theme|auth|logout"
    r"|token|mtoken|get-redirection|session|setup|snapchat|invoice|crawl|event|export|verify|3ds|review|charge|report"
    r"|submit|cancel|reject|mark|clear|bookmark|reaction|action|login|sign|validate"
    r"|label|keywords|documents)([/_-]|$)")


LF_JUDGED_READS = {
    "/api/v2/settings/security/2fa", "/api/v1/settings/security/social-accounts", "/api/v1/settings/referrals",
    "/api/v2/posts/person-tags/release-forms/list", "/api/v2/settings/message-pricing/individual/list",
    "/api/v2/settings/payout-method/status", "/api/v2/timeline/label/list",
    "/api/v1/chat-room/block-list",
}


def _lf_never():
    doc = (HERE.parent / "docs" / "loyalfans-mirror-routes.md").read_text()
    verbs = {v: {"/api/" + p for ln in re.findall(rf"^- {v}: (.+)$", doc, re.M) for p in re.findall(r"`([^`]+)`", ln)}
             for v in ("GET", "POST", "PUT", "DELETE")}
    never = {p for p in verbs["POST"] if LF_WRITE.search(p)} | verbs["PUT"] | verbs["DELETE"]
    return verbs, never, verbs["GET"] & verbs["POST"]


def _lf_posts(site):
    return sorted(site.read_posts | {(site.api_host, p + "/{slug}") for p in site.profile_reads})


def _lf_planted(site_list, patterns):
    rx = [re.compile("/".join("[^/]+" if s == "{x}" else re.escape(s) for s in p.casefold().split("/"))
                     + (".*" if p.endswith("/") else "")) for p in patterns]
    return [(site.key, path) for site in site_list for host, path in _lf_posts(site)
            if sites.LOYALFANS.owns(f"https://{host}/")
            and (LF_WRITE.search(low := policy.plain_path(path).casefold()) or any(r.fullmatch(low) for r in rx))]


def _lf_unlisted(site_list, posts):
    known = [re.compile("/".join("[^/]+" if s == "{x}" else re.escape(s) for s in p.split("/"))) for p in posts]
    return [(site.key, host, path) for site in site_list for host, path in _lf_posts(site)
            if "loyalfans.com" in host.casefold()
            and not (re.fullmatch(r"(www|interact)\.loyalfans\.com", host) and any(k.fullmatch(path.removesuffix("{slug}")) for k in known))]


def _lf_unjudged(entries, doc):
    section = doc.partition("\n## Read-POST evidence\n")[2].partition("\n## ")[0]
    cells = [[c.strip() for c in ln.strip("|").split("|")] for ln in section.splitlines() if ln.startswith("|")]
    at = cells[0].index("verdict") if cells else 0
    judged = {c[0].strip("`"): c[at] for c in cells[2:]}
    return sorted((h, p) for h, p in entries if h != LF_HOST or judged.get(p) != "read")


def evidence_table(fails):
    doc = (HERE.parent / "docs" / "loyalfans-mirror-routes.md").read_text()
    missing = _lf_unjudged(_lf_posts(sites.LOYALFANS), doc)
    check(sites.LOYALFANS.read_posts and not missing, f"a listed read POST has no evidence row with verdict read: {missing}", fails)
    fake = ("x\n## Read-POST evidence\n\n| path | body | verdict |\n|---|---|---|\n| `/a` | `{}` | read |\n| `/b` | `{}` | write |\n"
            "\n## Next\n| `/c` | `{}` | read |\n")
    for host, path, ok in ((LF_HOST, "/a", True), (LF_HOST, "/b", False), (LF_HOST, "/c", False), (LF_HOST, "/A", False),
                           (LF_HOST, "/a/x", False), ("loyalfans.com", "/a", False)):
        check(bool(_lf_unjudged({(host, path)}, fake)) != ok, f"evidence for {host}{path}", fails)
    print(f"evidence: {len(sites.LOYALFANS.read_posts)} listed LoyalFans read POST(s), {len(missing)} without a verdict-read row")


def never_list_table(fails):
    verbs, never, dual = _lf_never()
    check(len(verbs["POST"]) > 400 and len(never) > 200 and len(dual) > 15,
          f"the routes doc still parses: {len(verbs['POST'])} POST, {len(never)} writes, {len(dual)} under both", fails)
    listed = {path for _, path in sites.LOYALFANS.read_posts}
    check(LF_JUDGED_READS <= listed and not LF_JUDGED_READS & (verbs["PUT"] | verbs["DELETE"] | dual),
          "a write-looking name is excused only while listed, and never when the path also takes GET, PUT or DELETE", fails)
    found = [f for f in _lf_planted(sites.SITES.values(), never | dual) if f[1] not in LF_JUDGED_READS]
    check(not found, f"a site's read-POST list holds a LoyalFans write: {found}", fails)
    odd = _lf_unlisted(sites.SITES.values(), verbs["POST"])
    check(not odd, f"a listed LoyalFans POST is not in the routes doc under its plain host: {odd}", fails)
    for host, p, want in (("www.loyalfans.com.", "v2/messages", True), ("www.loyalfans.com:8443", "v2/messages", True),
                          ("WWW.loyalfans.com", "v2/messages", True), (LF_HOST, "v2/never-documented", True),
                          (LF_HOST, "v2/messages", False)):
        got = _lf_unlisted([dataclasses.replace(sites.MYM, read_posts=frozenset({(host, "/api/" + p)}))], verbs["POST"])
        check(bool(got) == want, f"odd entry {host} {p}: {got}", fails)
    for p in sorted(never | dual):
        concrete = p.replace("{x}", "abc") + ("abc" if p.endswith("/") else "")
        check(_lf_planted([_lf(concrete)], never | dual), f"a planted {p} is caught", fails)
    for p in ("v2/messages/send-message", "v1/messages/delete-conversation/abc", "v1/friends/follow",
              "v2/friendship/request/abc", "v1/funds/tip", "v2/messages/buy", "v1/upload", "v2/settings/privacy",
              "v1/auth/refresh-token", "v2/stories/view", "v1/view-video", "v1/chat-room/tips-menu", "v1/sign/campaign",
              "v2/syndication/profile", "v2/user-lists/ordering", "v2/timeline/label", "v2/profile/keywords",
              "v1/studio/model-management/documents"):
        check(_lf_planted([dataclasses.replace(sites.MYM, read_posts=frozenset({(LF_HOST, "/api/" + p)}))], never | dual),
              f"{p} planted on another site's list is caught", fails)
    for p in ("v1/messages/delete-conversation", "v1/friends/follow", "v2/friendship/request"):
        check(_lf_planted([_lf(profile_reads=("/api/" + p,))], never | dual), f"{p} planted as a profile read is caught", fails)
    check(_lf_unlisted([_lf(profile_reads=("/api/v2/never-documented",))], verbs["POST"]), "an undocumented profile read is caught", fails)
    reads = {"/api/" + p for p in (
        "v2/messages", "v2/PM/list", "v1/notifications/counter", "v2/funds/earnings/summary", "v2/stories/viewers/list",
        "v2/features-tips-notifications/should-show", "v2/followers")}
    check(reads <= verbs["POST"], f"the sample reads are in the routes doc: {reads - verbs['POST']}", fails)
    caught = _lf_planted([_lf(*reads)], never | dual)
    check(not caught, f"known reads are not on the never-list: {caught}", fails)
    print(f"never-list: {len(never)} LoyalFans writes and {len(dual)} GET+POST paths kept off every site's list")


def privacy_table(fails):
    pv = sites.PRIVACY.api_origin
    rows = [
        ("GET", "https://privacy.com.br/chat", False, "continue", "continued", False),
        ("GET", "https://service.privacy.com.br/ping", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/cdn-cgi/zaraz/s.js", False, "continue", "continued", False),
        ("HEAD", "https://cdn.privacy.com.br/x.jpg", False, "continue", "continued", False),
        ("OPTIONS", "https://browser-intake-datadoghq.com/api/v2/rum", False, "continue", "continued", False),
        ("POST", "https://privacy.com.br/cdn-cgi/zaraz/t", False, "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/api/log-exception", False, "fulfill", "faked", False),
        ("POST", "https://browser-intake-datadoghq.com/api/v2/rum?ddsource=browser", False, "fail", "halted", True),
        ("POST", "https://browser-intake-datadoghq.com/api/v2/logs", False, "fail", "halted", True),
        ("POST", "https://browser-intake-datadoghq.eu/api/v2/rum", False, "fail", "halted", True),
        ("POST", "https://browser-intake-datadoghq.eu/api/v2/logs", False, "fail", "halted", True),
        ("POST", "https://www.google.com/ccm/collect?en=page_view", False, "fulfill", "faked", False),
        ("POST", "https://ad.doubleclick.net/ccm/s/collect", False, "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/api/track", False, "fulfill", "faked", False),
        ("POST", "https://service.privacy.com.br/mediavideotoken/generate", False, "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/mediavideotoken/generate", False, "fail", "halted", True),
        ("POST", "http://service.privacy.com.br/mediavideotoken/generate", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br:443/mediavideotoken/generate", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/mediavideotoken/generate?file_id=x", False, "fulfill", "faked", False),
        ("POST", "https://service.privacy.com.br/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/mediavideotoken/generate/x", False, "fail", "halted", True),
        ("POST", "https://www.google.com/ccm/collect/x", False, "fail", "halted", True),
        ("POST", "https://google.com/ccm/collect", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/api/theme", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/cdn-cgi/zaraz/t/x", False, "fail", "halted", True),
        ("PUT", "https://privacy.com.br/cdn-cgi/zaraz/t", False, "fail", "halted", True),
        ("POST", "http://privacy.com.br/api/log-exception", False, "fail", "halted", True),
        ("POST", "https://www.privacy.com.br/api/log-exception", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/cdn-cgi/zaraz/t", False, "fail", "halted", True),
        ("POST", "https://browser-intake-datadoghq.com/api/v2/replay", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/chat", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/x", False, "fail", "halted", True),
        ("POST", "https://api.privacy.com.br/x", False, "fail", "halted", True),
        ("PATCH", "https://privacy.com.br/settings", False, "fail", "halted", True),
        ("DELETE", "https://privacy.com.br/posts/1", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/Strangler/Login", False, "fail", "halted", True),
        ("POST", "https://api-iam.intercom.io/messenger/web/ping", False, "fail", "halted", True),
        ("POST", "https://metrics.fansly.com/event/track/v1/", False, "fail", "halted", True),
        ("POST", "https://www.fanvue.com/activity/events", False, "fail", "halted", True),
        ("POST", "https://challenges.cloudflare.com/x", False, "fail", "halted", True),
        ("POST", WAF_ORIGIN + WAF_PATH, False, "continue", "waf", False),
        ("GET", "https://privacy.com.br/", True, "fail", "denied", False),
        ("POST", "https://privacy.com.br/api/log-exception", True, "fail", "denied", False),
        ("GET", "https://privacy.com.br/strangler/Signout", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/STRANGLER/SIGNOUT/", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler/%53ignout?x=1", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler/%2553ignout", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/chat/../strangler/Signout", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br//strangler//Signout", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler\\Signout", False, "fail", "refused", False),
        ("HEAD", "https://privacy.com.br/strangler/Signout", False, "fail", "refused", False),
        ("OPTIONS", "https://privacy.com.br/strangler/Signout", False, "fail", "refused", False),
        ("GET", "https://service.privacy.com.br/strangler/Signout", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/auth?route=sign-in", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/auth/authorize", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/auth/recovery-password", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/v2/auth/recovery-password", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/login", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/redefinesenha", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/cadastro", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/Strangler/Login", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler/Authorize", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/qr", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/tiktok", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br./strangler/Signout", False, "fail", "refused", False),
        ("GET", "https://service.privacy.com.br./login", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/auth-callback", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/authorize", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/AUTH", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/v2/authx", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/loginx", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/chat/auth", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/strangler/Signout", True, "fail", "denied", False),
        ("GET", "https://privacy.com.br/settings", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/strangler/Signout/%2e%2e%2f%2e%2e", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler/Signout/%252e%252e%252f%252e%252e", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/strangler/%53ignout/%2E%2E%2F%2E%2E", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/login%5cx", False, "fail", "refused", False),
        ("GET", "https://service.privacy.com.br/auth/%2e%2e%2fx", False, "fail", "refused", False),
        ("GET", "https://privacy.com.br/chat", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/vault", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/static/app.min.js", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br/chat/login-tips", False, "continue", "continued", False),
        ("GET", "https://privacy.com.br.evil.example/login", False, "continue", "continued", False),
        ("POST", "https://privacy.com.br/api/v1/message/ack", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/api/v1/status", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/api/v1/notifications/ack", False, "fail", "halted", True),
        ("POST", "http://127.0.0.1:5555/api/v1/status", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/event-logger-queue-receiver/queued-message/send", False,
         "fulfill", "faked", False),
        ("POST", "https://service.privacy.com.br/event-logger-queue-receiver/other", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/omnisearch/search?term=&page=1&limit=10", False,
         "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/omnisearch/search", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/profiletracking/profile-tracking-data", False,
         "fulfill", "faked", False),
        ("POST", "https://service.privacy.com.br/profiletracking/other", False, "fail", "halted", True),
        ("POST", "https://privacy.com.br/securemetric/td", False, "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/securemetric/d/pagead/form-data/1", False, "fulfill", "faked", False),
        ("POST", "https://privacy.com.br/securemetricx/td", False, "fail", "halted", True),
        ("POST", "https://service.privacy.com.br/securemetric/td", False, "fail", "halted", True),
    ]
    with patch.object(gate, "SITE", sites.PRIVACY), \
            patch.object(policy, "WAF_ENDPOINTS", {(WAF_ORIGIN, WAF_PATH)}):
        for method, url, halted, action, decision, halt in rows:
            v = gate.decide(method, url, "XHR", halted, pv)
            got = (v.action, v.decision, v.halt)
            check(got == (action, decision, halt),
                  f"privacy decide {method} {url} halted={halted}: {got} != {(action, decision, halt)}", fails)
        v = gate.decide("POST", "https://privacy.com.br/cdn-cgi/zaraz/t", "XHR", False, pv)
        check((v.status, v.body, v.provenance) == (204, "", "telemetry"), f"zaraz fake {v}", fails)
        for url, why in (("https://privacy.com.br/login%5cx", "hidden path"),
                         ("https://cdn.privacy.com.br/a%2Fb.jpg", "hidden path"),
                         ("https://privacy.com.br/strangler/Signout", "session route")):
            v = gate.decide("GET", url, "XHR", False, pv)
            check(v.reason == why, f"privacy refusal reason {url}: {v.reason!r} != {why!r}", fails)
        local = "http://127.0.0.1:5555"
        v = gate.decide("GET", local + "/strangler/Signout", "Fetch", False, local)
        check(v.decision == "refused" and not v.halt, f"privacy self-test refuses sign-out on loopback: {v}", fails)
        v = gate.decide("GET", "http://127.0.0.2:5555/strangler/Signout", "Fetch", False, local)
        check(v.decision == "continued", f"refusal keys on the site's hosts and api_origin only: {v}", fails)
        blanked = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": "https://fansly.com/home"},
                   {"type": "page", "url": "https://notprivacy.com.br/x"},
                   {"type": "page", "url": "https://privacy.com/"},
                   {"type": "page", "url": "https://privacy.com.br.evil.example/"}]
        check(gate.unblanked_refusal(blanked) is None, "privacy unblanked_refusal passes non-Privacy tabs", fails)
        for t in ({"type": "page", "url": "https://privacy.com.br/chat"},
                  {"type": "iframe", "url": "https://modules.privacy.com.br/x"}):
            r = gate.unblanked_refusal(blanked + [t])
            check(isinstance(r, str) and "Privacy" in r, f"privacy unblanked_refusal refuses {t['url']}: {r!r}", fails)
        sw = {"type": "service_worker", "url": "https://privacy.com.br/securemetric/_/service_worker/1/sw.js"}
        check(gate.unblanked_refusal(blanked + [sw]) is None, "privacy unblanked_refusal skips its service worker",
              fails)
    env = {k: v for k, v in os.environ.items() if k != "CAPTURE_SITE"}
    probe = "import gate, record, mirror, sites; print(gate.API_ORIGIN, gate.DEFAULT_ROOT.name, len(gate.SITE.telemetry), " \
            "record.API_HOST, mirror.WEB_ORIGIN, sites.current().default_port)"
    p = subprocess.run([sys.executable, "-c", probe], cwd=HERE / "capture", capture_output=True, text=True,
                       timeout=30, env={**env, "CAPTURE_SITE": "privacy"})
    want = f"{pv} privacy-live-capture 6 service.privacy.com.br https://privacy.com.br None"
    check(p.stdout.strip() == want, f"CAPTURE_SITE=privacy wiring: {p.stdout.strip()!r} != {want!r}", fails)
    plan = mirror.load_plan(sites.PRIVACY.plan_path)
    pv_req = {"routes": list(sites.PRIVACY.required_routes), "states": list(sites.PRIVACY.required_states)}
    with patch.object(mirror, "PLACEHOLDERS", sites.PRIVACY.placeholders):
        errs = mirror.check_plan(plan, pv_req)
        check(not errs, f"mirror_plan.privacy.json passes its required list: {errs}", fails)
        short = [e for e in plan if e["id"] not in ("banco", "chat/state-filters")]
        errs = mirror.check_plan(short, pv_req)
        check(any("/banco" in e for e in errs) and any("chat/state-filters" in e for e in errs),
              f"a privacy plan short of a route and State fails: {errs}", fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30, env={**env, "CAPTURE_SITE": "privacy"})
    check(p.returncode == 0 and "mirror_plan.privacy.json, 44 pages, 92 states" in p.stdout,
          f"CAPTURE_SITE=privacy gate.py plan --check exits 0: {p.returncode} {p.stdout[-300:]}", fails)
    tracer = sorted(e["id"] for e in plan if e.get("tracer"))
    check(tracer == ["chat", "chat/state-filters", "chat/state-thread", "home", "myprivacy", "settings", "vault"],
          f"privacy tracer marks: {tracer}", fails)
    check(not any("groupId" in e["url"] or e["id"].startswith("chat/thread") for e in plan)
          and "groupId" not in sites.PRIVACY.placeholders,
          "the chat thread opens in-pane: a State of chat, no {groupId} url", fails)
    page_urls = {e["url"] for e in plan if e["kind"] == "page"}
    check(page_urls == set(pv_req["routes"]) and {e["id"] for e in plan if e["kind"] == "state"} == set(pv_req["states"]),
          "every privacy page url and State is required, nothing extra", fails)
    for pid, want in (("chat", True), ("myprivacy", True), ("settings", True), ("settings/my-profile", True),
                      ("home", False), ("vault", False)):
        check(sites.PRIVACY.harvests_links(pid) is want, f"privacy harvests links on {pid}: != {want}", fails)
    check(sites.PRIVACY.user_media_labels == {"image", "video"}, "privacy user media hosts", fails)
    by_id = {e["id"]: e for e in plan}
    thread_subs = [e for e in plan if e["id"].startswith("chat/state-thread-")]
    check(len(thread_subs) == 10 and all(e.get("via") == "chat/state-thread" for e in thread_subs),
          "every in-pane thread sub-State opens via chat/state-thread", fails)
    check(by_id["settings"].get("nav") == "/settings", "settings is reached by its /settings redirect", fails)
    print("privacy: same decide rules, Zaraz/log-exception/ccm/track faked, Datadog halts, writes halt, plan structure")


def log_line_table(fails):
    req = {"url": f"https://apiv3.fansly.com/api/v1/{USERNAME}/media?token=SECRETTOK&limit=10",
           "method": "GET",
           "headers": {"authorization": "AUTHSECRET", "Cookie": "c=COOKIESECRET"},
           "postData": "BODYSECRET"}
    v = gate.decide(req["method"], req["url"], "XHR", False, API)
    line = gate.request_line(1.0, "s1", "page", req, "XHR", v, IDS)
    text = json.dumps(line)
    for secret in ("AUTHSECRET", "COOKIESECRET", "SECRETTOK", "BODYSECRET", USERNAME, "authorization"):
        check(secret not in text, f"gate.jsonl line holds {secret}", fails)
    check(line["path"] == "/api/v1/{username}/media", f"line path {line['path']}", fails)
    check(sorted(line["query_keys"]) == ["limit", "token"], f"line query keys {line['query_keys']}", fails)
    check(line["decision"] == "continued" and line["host"] == "apiv3.fansly.com",
          "line decision/host", fails)
    bare = {"url": f"https://apiv3.fansly.com/api/v1/x?%40{USERNAME}%0aevil%3dvalue&{USERNAME}=1&limit=2",
            "method": "GET"}
    line = gate.request_line(1.0, "s1", "page", bare, "XHR", v, IDS)
    text = json.dumps(line)
    check(USERNAME not in text and "evil" not in text and "limit" in line["query_keys"],
          f"gate.jsonl query keys: a bare or encoded key holds no handle, injects nothing: {line['query_keys']}", fails)
    print("gate.jsonl line: no header, token, body or username")


class FakeConn:
    def __init__(self, targets, crash_reports=True, fail=(), collateral=(), already=(), silent_once=(),
                 destroyed=(), crash_error=(), late=None, spawn=False):
        self.targets = [dict(t) for t in targets]
        self.crash_reports, self.fail, self.collateral = crash_reports, set(fail), set(collateral)
        self.already, self.silent_once, self.destroyed = set(already), set(silent_once), set(destroyed)
        self.crash_error, self.late, self.spawn, self.lists = set(crash_error), late or {}, spawn, 0
        self.calls, self.sent, self.seq = [], [], 0
        self.ended = {k: {} for k in blank.TARGET_END.values()}

    def end(self, kind, tid):
        self.seq += 1
        self.ended[kind][tid] = self.seq

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        self.calls.append((method, session_id or (params or {}).get("targetId")))
        self.sent.append((method, params))
        if method in self.fail:
            raise RuntimeError(method)
        if method == "Target.getTargets":
            self.lists += 1
            self.targets += self.late.pop(self.lists, [])
            if self.spawn:
                self.targets.append({"targetId": f"n{self.lists}", "type": "page", "url": "https://fansly.com/n"})
            return {"targetInfos": [dict(t) for t in self.targets]}
        if method == "Target.closeTarget":
            self.targets = [t for t in self.targets if t["targetId"] != params["targetId"]]
        if method == "Target.attachToTarget":
            return {"sessionId": "s-" + params["targetId"]}
        if method == "Page.navigate":
            for t in self.targets:
                if t["targetId"] == session_id[2:]:
                    t["url"] = "about:blank"
        if method == "Page.crash":
            tid = session_id[2:]
            if tid in self.already:
                raise RuntimeError("{'code': -32000, 'message': 'The target has already crashed'}")
            if tid in self.crash_error:
                raise RuntimeError("{'code': -32000, 'message': 'Target crashed'}")
            if tid in self.destroyed:
                self.end("destroyed", tid)
            elif tid in self.silent_once:
                self.silent_once.discard(tid)
            elif self.crash_reports:
                for x in [tid, *sorted(self.collateral)]:
                    self.end("crashed", x)
            await asyncio.sleep(60)
        return {}


BLANK_TARGETS = [{"targetId": "p1", "type": "page", "url": "https://fansly.com/home"},
                 {"targetId": "f1", "type": "iframe", "url": "https://other.example/x", "parentId": "p1"},
                 {"targetId": "p2", "type": "page", "url": "about:blank"},
                 {"targetId": "p3", "type": "page", "url": "about:blank", "openerId": "p1"},
                 {"targetId": "w1", "type": "service_worker", "url": "https://fansly.com/sw.js"}]


def _blank(c, sessions=None, close_others=False):
    t0 = time.monotonic()
    r = asyncio.run(blank.blank_web_pages(c, {"p1": "s-p1"} if sessions is None else sessions, close_others))
    return r, time.monotonic() - t0


def _seq(c, keep=("Page.crash", "Page.navigate")):
    return [(m, s) for m, s in c.calls if m in keep or (m == "Target.closeTarget" and s == "w1")]


def blank_table(fails):
    saved = blank.CRASH_WAIT
    blank.CRASH_WAIT = 0.2
    crash_f1, crash_p1, nav_p1 = ("Page.crash", "s-f1"), ("Page.crash", "s-p1"), ("Page.navigate", "s-p1")
    try:
        c = FakeConn(BLANK_TARGETS)
        r, _ = _blank(c, close_others=True)
        seq = _seq(c)
        check(r == (1, []) and seq == [crash_f1, crash_p1, nav_p1]
              and not any(m.startswith("ServiceWorker.") for m, _ in c.calls),
              f"blank: no ServiceWorker.* (it unfreezes), frozen SW not closed, iframe+page crashed, blanked: "
              f"{r} {seq}", fails)
        check(("Target.closeTarget", "p1") not in c.calls, f"blank keeps the page tab: {c.calls}", fails)

        c = FakeConn(BLANK_TARGETS, crash_reports=False)
        r, _ = _blank(c, {"p1": "s-p1", "f1": "s-f1"})
        attaches = [s for m, s in c.calls if m == "Target.attachToTarget"]
        check(r == (1, ["f1", "p1"]) and not attaches,
              f"blank reuses the caller's sessions, also on retry (no explicit attach): {r} {attaches}", fails)

        for name, kw in [("never reported", {"crash_reports": False}), ("refused", {"fail": ("Page.crash",)})]:
            c = FakeConn(BLANK_TARGETS, **kw)
            r, took = _blank(c)
            check(r == (1, ["f1", "p1"]) and _seq(c) == [crash_f1, crash_f1, crash_p1, crash_p1, nav_p1],
                  f"blank crash {name}: retried once, still blanked, both reported unconfirmed: {r} {_seq(c)}", fails)
            if name == "refused":
                check(took < blank.CRASH_WAIT, f"blank does not wait out a refused crash: {took:.2f}s", fails)

        c = FakeConn(BLANK_TARGETS, silent_once=("p1",))
        r, _ = _blank(c)
        check(r == (1, []) and _seq(c) == [crash_f1, crash_p1, crash_p1, nav_p1],
              f"blank retries a silent crash and accepts the second: {r} {_seq(c)}", fails)

        for name, kw in [("'already crashed'", {"already": ("f1", "p1")}),
                         ("'Target crashed'", {"crash_error": ("f1", "p1")})]:
            c = FakeConn(BLANK_TARGETS, **kw)
            r, took = _blank(c)
            check(r == (1, []) and took < blank.CRASH_WAIT and _seq(c) == [crash_f1, crash_p1, nav_p1],
                  f"blank counts a {name} reply as crashed, no wait, no retry: {r} {took:.2f}s {_seq(c)}", fails)

        c = FakeConn(BLANK_TARGETS, destroyed=("f1",))
        r, took = _blank(c)
        check(r == (1, []) and took < 2 * blank.CRASH_WAIT,
              f"blank counts a destroyed target as done: {r} {took:.2f}s", fails)

        late = {3: [{"targetId": "f2", "type": "iframe", "url": "blob:https://fansly.com/u", "parentId": "p1"},
                    {"targetId": "f3", "type": "iframe", "url": "data:text/html,x", "parentId": "f2"},
                    {"targetId": "fx", "type": "iframe", "url": "https://x.example/", "parentId": "p3"},
                    {"targetId": "p4", "type": "page", "url": "https://fansly.com/pop", "openerId": "p1"}]}
        c = FakeConn(BLANK_TARGETS, late=late)
        r, _ = _blank(c)
        crashes = [s for m, s in c.calls if m == "Page.crash"]
        check(r == (2, []) and crashes == ["s-f1", "s-p1", "s-f2", "s-f3", "s-fx", "s-p4"]
              and ("Page.navigate", "s-p4") in c.calls,
              f"blank re-lists: late iframes (any URL, any parent) and a late popup crashed: {r} {crashes}", fails)

        c = FakeConn(BLANK_TARGETS, spawn=True)
        r, _ = _blank(c)
        check(set(r[1]) == {"n6", "n7"},
              f"blank reports tabs still live after its last pass: {r}", fails)

        c = FakeConn(BLANK_TARGETS, collateral=("p3",))
        c.end("crashed", "p2")
        _blank(c)
        navs = [s for m, s in c.calls if m == "Page.navigate"]
        check(navs == ["s-p1", "s-p3"],
              f"blank blanks a page that crashed with it, not one crashed before the call: {navs}", fails)

        c = FakeConn(BLANK_TARGETS, fail=("Page.navigate",))
        sessions = {"p1": "s-p1"}
        _blank(c, sessions)
        check(("Target.closeTarget", "p1") in c.calls and "p1" not in sessions,
              f"blank closes a page it cannot navigate: {c.calls}", fails)
    finally:
        blank.CRASH_WAIT = saved

    info = {"sessionId": "s-p1", "targetInfo": {"targetId": "p1", "type": "page"}}
    for halted in (False, True):
        g = object.__new__(gate.Gate)
        g.halted, g.patterns, g.conn = halted, [], FakeConn([], fail=("Fetch.enable",))
        g.event = lambda *a, **k: None

        async def no_halt(reason):
            pass
        g.halt = no_halt
        asyncio.run(g.arm(None, info))
        check((("Target.closeTarget", "p1") in g.conn.calls) is not halted,
              f"gate arm failure closes the tab only before a halt (halted={halted}): {g.conn.calls}", fails)
        b = watch.Backstop(Path("/nonexistent"), 1)
        b.deny_all, b.conn = halted, FakeConn([], fail=("Fetch.enable",))
        asyncio.run(b.arm(None, info))
        check((("Target.closeTarget", "p1") in b.conn.calls) is not halted,
              f"backstop arm failure closes the tab only before blanking (deny_all={halted}): {b.conn.calls}", fails)

    light = ("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "light"}]})
    for ttype, want in (("page", True), ("iframe", True), ("worker", False)):
        c = FakeConn([])
        asyncio.run(gate.arm_stub(c.send, "s1", ttype))
        check((light in c.sent) is want, f"arm_stub forces light scheme on {ttype}: {c.sent}", fails)

    saved = gate.BLANK_EXIT_WAIT
    gate.BLANK_EXIT_WAIT = 0.05
    try:
        for done in (False, True):
            g = object.__new__(gate.Gate)
            events = []
            g.halted, g.event = True, lambda name, **kw: events.append(name)

            async def run(done=done):
                g.blank_done = asyncio.Event()
                if done:
                    g.blank_done.set()
                await g.wait_blank()
            asyncio.run(run())
            check(events == ([] if done else ["blank_unconfirmed"]),
                  f"gate exit waits for the halt blank (done={done}): {events}", fails)
    finally:
        gate.BLANK_EXIT_WAIT = saved

    class WS:
        def __init__(self, replies=()):
            self.replies, self.sent = list(replies), []

        async def send(self, raw):
            self.sent.append(json.loads(raw))

        async def close(self):
            pass

        def __aiter__(self):
            async def gen():
                for m in ("Target.targetCrashed", "Target.targetDestroyed", "Target.detachedFromTarget"):
                    yield json.dumps({"method": m, "params": {"targetId": "t9"}})
                while self.replies:
                    await asyncio.sleep(0.01)
                    if self.sent:
                        yield json.dumps({"id": self.sent[-1]["id"], **self.replies.pop(0)})
            return gen()

    async def read():
        conn = gate.Conn(WS())
        await conn.closed.wait()
        return conn.seq, conn.ended
    check(asyncio.run(read()) == (3, {"crashed": {"t9": 1}, "destroyed": {"t9": 2}, "detached": {"t9": 3}}),
          "Conn records crash, destroy and detach by target in order", fails)

    async def dial(reply):
        ws = WS([reply])
        saved_url, saved_connect = gate.browser_ws_url, gate.websockets.connect

        async def fake_connect(*a, **k):
            return ws
        gate.browser_ws_url, gate.websockets.connect = (lambda port: "ws://x"), fake_connect
        try:
            await gate.connect(1)
            return [m["method"] for m in ws.sent]
        except Exception as e:
            return type(e).__name__
        finally:
            gate.browser_ws_url, gate.websockets.connect = saved_url, saved_connect
    check(asyncio.run(dial({"result": {}})) == ["Target.setDiscoverTargets"],
          "connect enables target discovery", fails)
    check(asyncio.run(dial({"error": {"code": -1, "message": "no"}})) == "RuntimeError",
          "connect fails when target discovery is refused", fails)
    check(gate._unconfirmed_refusal([]) == 0 and gate._unconfirmed_refusal(["p1"]) == 3,
          "blank/stop exit 3 when a target was blanked without a confirmed crash", fails)
    print("blank_web_pages: renderers crashed before any navigate, unconfirmed crashes reported")


SW_URL = ("https://user:pw!@privacy.com.br/securemetric/_/x-plantedcreator-y/900000000000000001abc/sw.js"
          "?u=900000000000000001&t=tok")
SW_URL_HIDDEN = ("https://plantedcreator.cdn.example/a/%2570lantedcreator/x-foundname-1/900000000000000001abc/sw.js"
                 "?t=tok")
SW_LEAKS = (USERNAME, "foundname", "%2570", "900000000000000001", "user:", "pw!@", "tok")
SW_FREEZE = ("Fetch.enable", "Debugger.enable", "Debugger.setInstrumentationBreakpoint", "Debugger.pause")
SW_NEVER = ("Network.enable", "Runtime.evaluate", "Target.setAutoAttach", "Runtime.runIfWaitingForDebugger",
            "Target.closeTarget", "Debugger.resume")
SW_TARGET = {"targetId": "w1", "type": "service_worker", "url": SW_URL}


def _sw_attach(sid, tid="w1", ttype="service_worker", url=SW_URL, waiting=False):
    return {"sessionId": sid, "targetInfo": {"targetId": tid, "type": ttype, "url": url},
            "waitingForDebugger": waiting}


class _SwConn(FakeConn):
    async def send(self, method, params=None, session_id=None, timeout=10.0):
        if method == "Debugger.pause" and self.hold is not None:
            await self.hold.wait()
        if method in self.peer:
            self.end(*self.peer[method])
        return await super().send(method, params, session_id, timeout)


def _sw_conn(targets=None, peer=None, **kw):
    c = _SwConn([SW_TARGET] if targets is None else targets, **kw)
    c.hold, c.peer = None, peer or {}
    return c


def _sw_gate(conn):
    g = object.__new__(gate.Gate)
    g.halted, g.patterns, g.conn, g.identities = False, [], conn, IDS
    g.sessions, g.by_tid, g.by_target, g.sw_sessions = {}, {}, {}, set()
    g.sw_pending, g.sw_gone, g.sw_seen_at = set(), set(), 0.0
    g.counts, g.found, g.poll_starts, g.tasks = gate.Counter(), {}, {}, set()
    g.session, g.api_origin, g.denying, g.own_fan, g.sdir, g.wrong_account = "s", API, False, None, None, ""
    g.events, g.halts, g.logged = [], [], []
    g.event = lambda name, **kw: g.events.append((name, kw))
    g.log = g.logged.append

    async def halt(reason):
        g.halts.append(reason)
        g.halted = True
    g.halt = halt
    return g


def _sw_frozen_only(c, sids):
    got = [(m, s) for m, s in c.calls if m in SW_FREEZE]
    params = {m: p for m, p in c.sent if m in SW_FREEZE}
    return (got == [(m, sid) for sid in sids for m in SW_FREEZE]
            and params["Fetch.enable"] == {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}
            and params["Debugger.setInstrumentationBreakpoint"] == {"instrumentation": "beforeScriptExecution"}
            and not any(m in SW_NEVER for m, _ in c.calls))


async def _sw_on_attach(g, sid, waiting=False):
    g.on_event({"method": "Target.attachedToTarget", "sessionId": None, "params": _sw_attach(sid, waiting=waiting)})
    await asyncio.gather(*list(g.tasks))


def service_worker_table(fails):
    c = _sw_conn()
    g = _sw_gate(c)

    async def two_attaches():
        await _sw_on_attach(g, "s-a")
        await _sw_on_attach(g, "s-b", waiting=True)
    asyncio.run(two_attaches())
    check(_sw_frozen_only(c, ["s-a", "s-b"]) and not g.halts and not g.by_tid
          and g.counts["armed_targets"] == 0,
          f"gate freezes a service worker on every attach (paused at start too), never closes/resumes/arms it: "
          f"{c.calls} {g.halts}", fails)
    check(asyncio.run(g.wait_armed({"w1"}, 0.1)),
          "gate wait_armed counts a frozen service worker as armed", fails)
    logged = [kw for name, kw in g.events if name == "sw_frozen"]
    blob = json.dumps(logged)
    check(len(logged) == 2 and logged[0].get("host") == "privacy.com.br" and "url" not in logged[0]
          and not any(x in blob for x in SW_LEAKS),
          f"gate logs a frozen service worker as host + redacted path, no userinfo/query/identity: {logged}", fails)

    calls = len(c.calls)
    g.on_event({"method": "Debugger.paused", "sessionId": "s-a", "params": {"reason": "other"}})
    b = watch.Backstop(Path("/nonexistent"), 1)
    b.conn = _sw_conn()
    b.on_event({"method": "Debugger.paused", "sessionId": "s-a", "params": {"reason": "other"}})
    check(len(c.calls) == calls and not g.tasks and not b.tasks and not b.conn.calls,
          "Debugger.paused from a service worker session is a no-op (never resumed)", fails)

    c = _sw_conn()
    g = _sw_gate(c)

    async def pending_freeze():
        c.hold = asyncio.Event()
        t = asyncio.create_task(g.arm(None, _sw_attach("s-a")))
        await asyncio.sleep(0)
        early = await g.wait_armed({"w1"}, 0.1)
        c.hold.set()
        await t
        return early, await g.wait_armed({"w1"}, 0.1)
    check(asyncio.run(pending_freeze()) == (False, True),
          "gate startup: a service worker is not armed until its freeze handler finished OK", fails)

    c = _sw_conn()
    g = _sw_gate(c)
    g.found = {"fan": {"role": "fan", "username": "foundname"}}

    async def sw_request():
        await g.arm(None, _sw_attach("s-a", url=SW_URL_HIDDEN))
        await g.paused("s-a", {"requestId": "r1", "request": {"method": "GET", "url": SW_URL_HIDDEN}})
    asyncio.run(sw_request())
    check(("Fetch.failRequest", "s-a") in c.calls and ("Fetch.continueRequest", "s-a") not in c.calls
          and not g.halts,
          f"gate fails every request a frozen service worker sends: {c.calls}", fails)
    lines = [kw for name, kw in g.events if name == "sw_frozen"] + g.logged
    blob = json.dumps(lines)
    check(len(lines) == 2 and all(ln.get("host") == "{username}.cdn.example" for ln in lines)
          and not any(x in blob for x in SW_LEAKS),
          f"gate redacts SW event + denied SW request: found ids, embedded, double-encoded, host label: {lines}",
          fails)
    check(gate.redact_path("/x-plantedcreator-y", IDS) == "/x-plantedcreator-y",
          "redact_path default (other callers) unchanged: no embedded matching", fails)

    rows = [(f"{m} fails", {"fail": (m,)}, "failed") for m in SW_FREEZE] + [
        ("Debugger.pause fails, peer destroyed it", {"fail": ("Debugger.pause",),
                                                     "peer": {"Debugger.pause": ("destroyed", "w1")}}, "gone"),
        ("Fetch.enable fails, its session detached (sessionId only)",
         {"fail": ("Fetch.enable",), "peer": {"Fetch.enable": ("detached", "s-a")}}, "gone"),
        ("Fetch.enable fails, another session on its target detached",
         {"fail": ("Fetch.enable",), "peer": {"Fetch.enable": ("detached", "w1")}}, "failed"),
    ]
    for label, kw, outcome in rows:
        c = _sw_conn(**kw)
        g = _sw_gate(c)
        asyncio.run(g.arm(None, _sw_attach("s-a")))
        names = [name for name, _ in g.events]
        tried = [m for m, _ in c.calls if m in SW_FREEZE]
        halts, gone = outcome == "failed", outcome == "gone"
        check(len(g.halts) == halts and ("sw_failed" in names) is halts
              and ("sw_frozen" in names) is (not halts and not gone) and ("sw_gone" in names) is gone
              and "s-a" not in g.sessions and tried == list(SW_FREEZE)
              and not any(m in SW_NEVER for m, _ in c.calls),
              f"gate {label}: halts={halts}: {g.halts} {names} {c.calls}", fails)
        b, sdir = _sw_backstop(_sw_conn(**kw))
        asyncio.run(b.arm(None, _sw_attach("s-a")))
        events = [ln.get("event") for ln in _jsonl(sdir)]
        check(b.deny_all is halts and (b.trip_reason is not None) is halts and ("sw_failed" in events) is halts
              and not b.sw_pending
              and [m for m, _ in b.conn.calls if m in SW_FREEZE] == list(SW_FREEZE)
              and not any(m in SW_NEVER for m, _ in b.conn.calls),
              f"backstop {label}: trips={halts}: {b.deny_all} {b.trip_reason} {b.conn.calls}", fails)

    c = _sw_conn([SW_TARGET, {"targetId": "x1", "type": "worker", "url": "https://privacy.com.br/w.js"}])
    r = asyncio.run(blank.blank_web_pages(c, {}, close_others=True))
    check(("Target.closeTarget", "w1") not in c.calls and ("Target.closeTarget", "x1") in c.calls and r == (0, []),
          f"blank close_others never closes a (frozen) service worker, still closes other workers: {r} {c.calls}",
          fails)

    for host_url, leak in (("https://x-plantedcreator-1.cdn.example/sw.js?plantedcreator=1&900000000000000001=2",
                            "plantedcreator"),
                           ("https://a900000000000000001.cdn.example/sw.js", "900000000000000001")):
        c = _sw_conn()
        g = _sw_gate(c)

        async def host_request(u=host_url):
            await g.arm(None, _sw_attach("s-a", url=u))
            await g.paused("s-a", {"requestId": "r1", "request": {"method": "GET", "url": u}})
        asyncio.run(host_request())
        rows = [kw for name, kw in g.events if name == "sw_frozen"] + g.logged
        check(len(rows) == 2 and leak not in json.dumps(rows) and g.logged[0].get("query_keys") == [],
              f"gate SW rows redact identity-bearing host labels and drop the query: {rows}", fails)

    for ttype in ("worker", "shared_worker"):
        c = FakeConn([])
        g = _sw_gate(c)
        asyncio.run(g.arm(None, _sw_attach("s-x", "x1", ttype)))
        check(("Fetch.enable", "s-x") in c.calls and ("Debugger.pause", "s-x") not in c.calls
              and ("Target.closeTarget", "x1") not in c.calls and "s-x" in g.sessions and not g.halts,
              f"gate still arms a {ttype}: {c.calls}", fails)

    c = _sw_conn()
    b = watch.Backstop(Path("/nonexistent"), 1)
    b.conn = c

    async def backstop_two():
        await b.arm(None, _sw_attach("s-a"))
        await b.arm(None, _sw_attach("s-b", waiting=True))
    asyncio.run(backstop_two())
    check(_sw_frozen_only(c, ["s-a", "s-b"]) and not b.deny_all and b.trip_reason is None,
          f"backstop freezes a service worker on every attach, never closes/resumes/arms it: {c.calls}", fails)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "identities.json").write_text(json.dumps(IDS + [{"role": "fan", "username": "foundname"}]))
        (root / "sessions" / "s").mkdir(parents=True)
        c = _sw_conn()
        b = watch.Backstop(root, 1)
        b.conn, b.session = c, "s"

        async def backstop_request():
            c.hold = asyncio.Event()
            t = asyncio.create_task(b.arm(None, _sw_attach("s-a", url=SW_URL_HIDDEN)))
            await asyncio.sleep(0)
            await b.paused("s-a", {"requestId": "r1", "request": {"method": "GET", "url": SW_URL_HIDDEN}})
            c.hold.set()
            await t
        asyncio.run(backstop_request())
        lines = [json.loads(x) for x in (root / "sessions" / "s" / "gate.jsonl").read_text().splitlines()]
        check(("Fetch.failRequest", "s-a") in c.calls and ("Fetch.continueRequest", "s-a") not in c.calls
              and len(lines) == 1 and lines[0].get("host") == "{username}.cdn.example"
              and not any(x in json.dumps(lines) for x in SW_LEAKS),
              f"backstop fails and redacts every request a service worker sends mid-freeze: {c.calls} {lines}",
              fails)

    c = FakeConn([])
    b = watch.Backstop(Path("/nonexistent"), 1)
    b.conn = c
    asyncio.run(b.arm(None, _sw_attach("s-x", "x1", "shared_worker")))
    check(("Fetch.enable", "s-x") in c.calls and ("Debugger.pause", "s-x") not in c.calls
          and b.types.get("s-x") == "shared_worker",
          f"backstop still arms a shared worker: {c.calls}", fails)
    _sw_more_rows(fails)
    _sw_fix_rows(fails)
    _sw_round_rows(fails)
    print("service workers: frozen (Fetch deny + debugger pause) on every attach, never closed or resumed")


def _jsonl(sdir):
    f = sdir / "gate.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


_SW_TMP = tempfile.TemporaryDirectory()


def _sw_backstop(conn):
    root = Path(tempfile.mkdtemp(dir=_SW_TMP.name))
    (root / "sessions" / "s").mkdir(parents=True)
    b = watch.Backstop(root, 1)
    b.conn, b.session = conn, "s"
    return b, root / "sessions" / "s"


class _Boom(Exception):
    pass


class _HoldConn(FakeConn):
    async def send(self, method, params=None, session_id=None, timeout=10.0):
        if method == "Fetch.failRequest" and params.get("requestId") == "r1":
            await self.release.wait()
        return await super().send(method, params, session_id, timeout)


def halt_race_table(fails):
    first = {"requestId": "r1", "request": {"method": "POST", "url": API + "/api/v1/message"}, "resourceType": "Fetch"}
    second = {"requestId": "r2", "request": {"method": "GET", "url": "https://fansly.com/home"},
              "resourceType": "Document"}

    async def race(make, first=first, second=second):
        conn = _HoldConn([])
        conn.release = asyncio.Event()
        obj = make(conn)
        t = asyncio.create_task(obj.paused("p", first))
        for _ in range(5):
            await asyncio.sleep(0)
        await obj.paused("p", second)
        conn.release.set()
        await t
        return [(m, prm["requestId"]) for m, prm in conn.sent if m.startswith("Fetch.")]

    for name, make in (("gate", _sw_gate), ("watchdog", lambda c: _sw_backstop(c)[0])):
        sent = asyncio.run(race(make))
        check(("Fetch.failRequest", "r2") in sent and ("Fetch.continueRequest", "r2") not in sent,
              f"{name}: a GET paused while a halt's failRequest is pending is denied: {sent}", fails)
        lf = f"https://{LF_HOST}"
        write = {**first, "request": {"method": "POST", "url": lf + "/api/v2/PM/send"}}
        listed = {**second, "request": {"method": "POST", "url": lf + LF_READ}, "resourceType": "XHR"}
        with patch.object(gate, "SITE", _lf(LF_READ)):
            sent = asyncio.run(race(make, write, listed))
        check(("Fetch.failRequest", "r2") in sent and ("Fetch.continueRequest", "r2") not in sent,
              f"{name}: a listed read POST paused while a halt is pending is denied: {sent}", fails)
    print("halt race: the deny flag is set before the halting request's CDP reply")


def _sw_more_rows(fails):
    c = _sw_conn(fail=("Debugger.pause",), peer={"Debugger.pause": ("detached", "s-a")})
    g = _sw_gate(c)

    async def detach_mid_freeze():
        c.hold = asyncio.Event()
        t = asyncio.create_task(g.arm(None, _sw_attach("s-a")))
        await asyncio.sleep(0)
        await g.detached(None, {"sessionId": "s-a", "targetId": "w1"})
        c.hold.set()
        await t
    asyncio.run(detach_mid_freeze())
    c2 = _sw_conn()
    g2 = _sw_gate(c2)

    async def detach_before_frozen():
        c2.hold = asyncio.Event()
        t = asyncio.create_task(g2.arm(None, _sw_attach("s-a")))
        await asyncio.sleep(0)
        await g2.detached(None, {"sessionId": "s-a"})
        c2.hold.set()
        await t
    asyncio.run(detach_before_frozen())
    check("s-a" not in g.sessions and "s-a" not in g2.sessions and not g.halts and not g2.halts
          and not g.sw_pending and not g2.sw_pending,
          f"gate adds no stale armed entry for a SW whose detach already ran: {g.sessions} {g2.sessions}", fails)
    check([n for n, _ in g2.events] == ["sw_gone"] and g2.sw_gone == {"w1"},
          f"a SW that froze but detached mid-way logs sw_gone, matching its state: {g2.events} {g2.sw_gone}", fails)

    c = _sw_conn()
    g = _sw_gate(c)
    g.sessions = {"s-p": {"type": "page", "target_id": "p1"}}

    async def other_pending():
        c.hold = asyncio.Event()
        t = asyncio.create_task(g.arm(None, _sw_attach("s-a", tid="w2")))
        await asyncio.sleep(0)
        early = await g.wait_armed({"p1"}, 0.1)
        c.hold.set()
        await t
        return early, await g.wait_armed({"p1"}, 0.1)
    check(asyncio.run(other_pending()) == (False, True),
          "gate startup is not ready while any SW freeze (even an unexpected one) is pending", fails)

    with tempfile.TemporaryDirectory() as td:
        wd = Path(td) / "watchdog.heartbeat"
        g = _sw_gate(FakeConn([]))
        for beat, pending, want in ((None, set(), False), ({"halt_seen": False}, set(), False),
                                    ({"halt_seen": False, "ready": False}, set(), False),
                                    ({"halt_seen": False, "ready": True}, {"s-x"}, False),
                                    ({"halt_seen": False, "ready": True}, set(), True)):
            if beat is None:
                wd.unlink(missing_ok=True)
            else:
                gate.write_json(wd, {"ts": time.time(), **beat})
            g.sw_pending = pending
            check(g.startup_ready(wd) is want,
                  f"gate publishes armed only with a fresh ready watchdog and no pending SW: {beat} {pending}", fails)

    b, _ = _sw_backstop(_sw_conn())

    async def backstop_pending():
        b.conn.hold = asyncio.Event()
        t = asyncio.create_task(b.arm(None, _sw_attach("s-a")))
        await asyncio.sleep(0)
        early = b.heartbeat(1.0, False)
        b.conn.hold.set()
        await t
        return early, b.heartbeat(2.0, True)
    early, late = asyncio.run(backstop_pending())
    check(early == {"ts": 1.0, "halt_seen": False, "ready": False}
          and late == {"ts": 2.0, "halt_seen": True, "ready": True},
          f"watchdog heartbeat is ready only once its SW freezes are done: {early} {late}", fails)

    def boom(*_a, **_k):
        raise _Boom()
    c = _sw_conn()
    g = _sw_gate(c)
    with patch.object(gate, "sw_where", boom):
        asyncio.run(g.arm(None, _sw_attach("s-a")))
    check(len(g.halts) == 1 and not g.sw_pending and "s-a" not in g.sessions,
          f"gate halts when the SW branch raises after the freeze: {g.halts}", fails)
    b, _ = _sw_backstop(_sw_conn())
    with patch.object(blank, "freeze_service_worker", boom):
        asyncio.run(b.arm(None, _sw_attach("s-a")))
    check(b.deny_all and b.trip_reason and not b.sw_pending,
          f"backstop trips when the SW branch raises: {b.trip_reason}", fails)

    jane = [{"role": "creator", "username": "jane.doe", "displayName": "Jane Doe", "accountId": "12345678"}]
    for url, leaks in (("https://jane.doe.example/sw.js", ("jane",)),
                       ("https://cdn.example/Jane%20Doe/12345678/sw.js", ("Jane", "jane", "12345678")),
                       ("https://cdn.example/x/JANE%2520DOE-12345678x/sw.js", ("JANE", "12345678")),
                       ("https://cdn.example/u/87654321/sw.js", ("87654321",))):
        c = _sw_conn()
        g = _sw_gate(c)
        g.identities = jane

        async def jane_request(u=url):
            await g.arm(None, _sw_attach("s-a", url=u))
            await g.paused("s-a", {"requestId": "r1", "request": {"method": "GET", "url": u}})
        asyncio.run(jane_request())
        rows = [kw for name, kw in g.events if name == "sw_frozen"] + g.logged
        blob = json.dumps(rows)
        check(len(rows) == 2 and not any(x in blob for x in leaks),
              f"SW redaction catches username across labels, display name, 8+ digit id: {url} {rows}", fails)
    check(gate.redact_path("/Jane%20Doe/12345678", jane) == "/Jane%20Doe/{id}"
          and gate.request_line(0, "s", "page", {"method": "GET", "url": "https://jane.doe.example/a?b=1"},
                                "Fetch", gate.Verdict("fail", "x"), jane)["host"] == "jane.doe.example",
          "default redaction for other callers: no embedded or display-name matching, a known id segment redacted",
          fails)

    c = _sw_conn()
    g = _sw_gate(c)
    b, sdir = _sw_backstop(_sw_conn())

    async def sw_verdicts():
        await g.arm(None, _sw_attach("s-a"))
        await g.paused("s-a", {"requestId": "r1", "request": {"method": "POST", "url": "https://privacy.com.br/x"}})
        await b.arm(None, _sw_attach("s-a"))
        await b.paused("s-a", {"requestId": "r1", "request": {"method": "GET", "url": "https://privacy.com.br/x"}})
    asyncio.run(sw_verdicts())
    lines = g.logged + [ln for ln in _jsonl(sdir) if "decision" in ln]
    check(len(lines) == 2 and all(ln["reason"] == "service worker frozen" and ln["decision"] == "denied"
                                  for ln in lines) and not g.halts and not b.deny_all,
          f"SW requests get their own verdict, not 'halted': {lines}", fails)


class _WS:
    def __init__(self, msgs):
        self.msgs = msgs

    async def __aiter__(self):
        for m in self.msgs:
            yield json.dumps(m)


class _PublishConn(FakeConn):
    async def send(self, method, params=None, session_id=None, timeout=10.0):
        r = await super().send(method, params, session_id, timeout)
        if method == "Target.getTargets":
            self.during(self.gate)
        return r


def _publish(during):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        c = _PublishConn([{"targetId": "p1", "type": "page", "url": "https://privacy.com.br/"}])
        g = _sw_gate(c)
        c.gate, c.during = g, during
        g.root, g.args, g.browser_id = root, type("A", (), {"port": 1})(), "b"
        wd = root / "watchdog.heartbeat"
        gate.write_json(wd, {"ts": time.time(), "halt_seen": False, "ready": True})
        with patch.object(gate, "WATCHDOG_WAIT", 0.3):
            asyncio.run(g.publish_armed(wd))
        return g, gate.read_ports(root, 1)


def _sw_fix_rows(fails):
    c = _sw_conn()
    g = _sw_gate(c)
    asyncio.run(g.arm(None, {"sessionId": "s-a", "targetInfo": {"type": "service_worker", "url": SW_URL}}))
    check(len(g.halts) == 1 and not g.sw_pending and "s-a" not in g.sessions,
          f"gate halts (and clears pending) when a service worker attach carries no targetId: {g.halts}", fails)
    b, _ = _sw_backstop(_sw_conn())
    asyncio.run(b.arm(None, {"sessionId": "s-a", "targetInfo": {"type": "service_worker", "url": SW_URL}}))
    check(b.deny_all and b.trip_reason and not b.sw_pending,
          f"backstop trips when a service worker attach carries no targetId: {b.trip_reason}", fails)

    async def conn_ended():
        detach = "Target.detachedFromTarget"
        conn = gate.Conn(_WS([{"method": detach, "params": {"sessionId": "s-a"}},
                              {"method": detach, "params": {"sessionId": "s-b", "targetId": "w1"}}]))
        await conn.reader
        return conn
    conn = asyncio.run(conn_ended())
    check(blank._ended(conn, "s-a", "detached", 0) and blank._ended(conn, "s-b", "detached", 0)
          and blank._ended(conn, "w1", "detached", 0),
          f"Conn records a detach by sessionId (also when it carries no targetId): {conn.ended}", fails)

    for ident, url in (({"displayName": "Straße"}, "https://cdn.example/creator-Stra%C3%9Fe/sw.js"),
                       ({"displayName": "Strasse"}, "https://cdn.example/creator-Straße/sw.js"),
                       ({"username": "straße"}, "https://STRASSE.cdn.example/sw.js")):
        got = gate.sw_where(url, [{"role": "creator", **ident}])
        blob = json.dumps(got, ensure_ascii=False).casefold()
        check("stra" not in blob and "{username}" in blob,
              f"SW redaction matches identities case-folded (ß == ss): {ident} {url} -> {got}", fails)

    b, _ = _sw_backstop(_sw_conn(fail=("Debugger.pause",)))
    asyncio.run(b.arm(None, _sw_attach("s-a")))
    check(b.heartbeat(1.0, False)["ready"] is False,
          f"watchdog heartbeat is not ready after a failed service worker freeze: {b.heartbeat(1.0, False)}", fails)
    check(b.trip_cause(True, False, None) == b.trip_reason and b.trip_reason,
          f"a failed SW freeze trips the watchdog even after HALT was seen: {b.trip_reason}", fails)
    b, _ = _sw_backstop(FakeConn([], fail=("Fetch.enable",)))
    asyncio.run(b.arm(None, _sw_attach("s-p", "p1", "page")))
    for halt_seen, gone, stale, want in ((True, False, None, None), (False, False, None, b.trip_reason),
                                         (True, True, "gate heartbeat stale", None)):
        check(b.trip_cause(halt_seen, gone, stale) == want,
              f"non-SW trip causes unchanged after HALT: {halt_seen} {gone} {stale}", fails)
    b, _ = _sw_backstop(_sw_conn())
    for halt_seen, gone, stale, want in ((False, False, None, None), (False, True, None, "gate process gone"),
                                         (False, False, "gate heartbeat stale", "gate heartbeat stale"),
                                         (True, True, "gate heartbeat stale", None)):
        check(b.trip_cause(halt_seen, gone, stale) == want,
              f"watchdog trip cause: halt={halt_seen} gone={gone} stale={stale} -> {want}", fails)
    b.wrote_halt = True
    check(b.trip_cause(True, True, None) == "gate process gone",
          "a HALT the watchdog wrote itself does not hide a dead gate", fails)

    g, ports = _publish(lambda g: None)
    check(ports and ports.get("armed") is True and ports.get("capture_target_id") == "p1" and not g.halts,
          f"gate publishes armed when the watchdog is ready and nothing is pending: {ports} {g.halts}", fails)
    for label, during in (("a SW freeze starts", lambda g: g.sw_pending.add("s-late")),
                          ("the gate halts", lambda g: setattr(g, "halted", True))):
        g, ports = _publish(during)
        check(not (ports or {}).get("armed"),
              f"gate does not publish armed when {label} during its final Target.getTargets: {ports}", fails)


def _sw_round_rows(fails):
    b, sdir = _sw_backstop(_sw_conn(fail=("Debugger.pause",)))
    b.session = None
    (b.root / "identities.json").write_text(json.dumps(IDS))
    asyncio.run(b.arm(None, _sw_attach("s-a")))
    before = _jsonl(sdir)
    b.session = "s"
    b.flush_sw_failed()
    b.flush_sw_failed()
    after = [ln for ln in _jsonl(sdir) if ln.get("event") == "sw_failed"]
    check(b.trip_reason and not before and len(after) == 1 and after[0].get("by") == "watchdog"
          and not any(x in json.dumps(after) for x in SW_LEAKS),
          f"watchdog buffers a sw_failed line from before the session appeared, flushes it once: {before} {after}",
          fails)
    b, sdir = _sw_backstop(_sw_conn())
    asyncio.run(b.arm(None, {"sessionId": "s-a", "targetInfo": {"type": "service_worker", "url": SW_URL}}))
    events = [ln.get("event") for ln in _jsonl(sdir)]
    check(b.trip_reason and events == ["sw_failed"],
          f"watchdog logs sw_failed when the freeze ends in an exception (KeyError): {events}", fails)

    c = _sw_conn()
    g = _sw_gate(c)

    async def frozen_then_detached():
        await g.arm(None, _sw_attach("s-a"))
        await g.detached(None, {"sessionId": "s-a", "targetId": "w1"})
        return await g.wait_armed({"w1"}, 0.1)
    ok = asyncio.run(frozen_then_detached())
    names = [n for n, _ in g.events]
    check(ok and names == ["sw_frozen", "sw_gone"] and g.sw_gone == {"w1"} and "s-a" not in g.sessions
          and not g.halts and not any(x in json.dumps(g.events) for x in SW_LEAKS),
          f"a frozen SW that detaches before wait_armed logs sw_gone and counts as settled: {g.events}", fails)

    c = _sw_conn(fail=("Fetch.enable",))
    c.end("detached", "s-a")
    g = _sw_gate(c)
    asyncio.run(g.arm(None, _sw_attach("s-a")))
    c2 = _sw_conn(fail=("Fetch.enable",))
    c2.end("detached", "s-a")
    check(not g.halts and [n for n, _ in g.events] == ["sw_gone"]
          and asyncio.run(blank.freeze_service_worker(c2, "s-a", "w1")) == "gone",
          f"a SW whose session detach was read before the freeze started is gone, not failed: {g.halts} {g.events}",
          fails)

    got = gate.sw_where(f"https://cdn.example/@{USERNAME}/sw.js", [])
    check(USERNAME not in json.dumps(got) and got["path"] == "/@{username}/sw.js",
          f"a SW under /@handle is redacted before identities are read: {got}", fails)
    got = gate.sw_where("https://cdn.example/u/12345678/sw.js", [{"role": "creator", "accountId": "1234"}])
    check(got["path"] == "/u/{id}/sw.js",
          f"an 8+ digit run is redacted whole before a shorter identity can split it: {got}", fails)

    with tempfile.TemporaryDirectory() as td:
        wd = Path(td) / "watchdog.heartbeat"
        g = _sw_gate(_sw_conn())
        gate.write_json(wd, {"ts": time.time(), "halt_seen": False, "ready": True})
        first = g.startup_ready(wd)
        asyncio.run(g.arm(None, _sw_attach("s-a")))
        mid = g.startup_ready(wd)
        gate.write_json(wd, {"ts": time.time(), "halt_seen": False, "ready": True})
        check((first, mid, g.startup_ready(wd)) == (True, False, True),
              f"a ready watchdog beat older than the gate's last SW attach does not publish armed: {first} {mid}",
              fails)


class Root:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def session(self, sid, lines, unread=None, files=(), idents=1):
        d = self.root / "sessions" / sid
        d.mkdir(parents=True)
        (d / "identities.json").write_text(json.dumps([{"role": "creator", "accountId": f"uid{i}"} for i in range(idents)]))
        with (d / "gate.jsonl").open("w") as f:
            for ln in lines:
                f.write(json.dumps({"session": sid, **ln}) + "\n")
        if unread is not None:
            with (d / "unread.jsonl").open("w") as f:
                for i, groups in enumerate(unread):
                    f.write(json.dumps({"ts": 10 + i, "groups": groups}) + "\n")
        for name in files:
            (d / name).write_text("reason\n")
        return d


def stop_table(fails):
    worker = dict(BLANK_TARGETS[-1], type="worker")
    c = FakeConn([worker])
    check(_blank(c, close_others=True)[0] == (0, []) and ("Target.closeTarget", "w1") in c.calls,
          "worker-only blank closes the worker", fails)
    c = FakeConn([worker], fail=("Target.closeTarget",))
    check(_blank(c, close_others=True)[0] == (0, ["w1"]),
          "worker-only blank reports a worker that remains live", fails)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sdir = gate.session_dir(root, "s1")
        sdir.mkdir(parents=True)
        port_file = gate.ports_path(root, 9231)
        gate.write_json(port_file, {"session": "s1"})
        with patch.object(gate, "_blank", return_value=(0, ["w1"])):
            asyncio.run(gate.do_stop(9231, root))
        check(not (sdir / "STOP").exists() and port_file.exists(),
              "stop keeps interception when a target remains live", fails)


def req(method, decision, ts=5.0, path="/api/v1/x", host="apiv3.fansly.com", **kw):
    return {"ts": ts, "method": method, "host": host, "path": path, "query_keys": [],
            "resource_type": "XHR", "target_type": "page", "decision": decision,
            "reason": "", **kw}


ARMED = {"ts": 1.0, "event": "armed"}
STOPPED = {"ts": 99.0, "event": "stopped"}
SWEPT = {"ts": 98.9, "event": "sweep", "start": 98.5, "pending": 0, "token_seen": True, "hits": 0, "files": []}
UNREAD = [{"g1": 0, "g2": 3}, {"g1": 0, "g2": 3}]


def swept(site, lines):
    return [x for ln in lines for x in ((SWEPT, ln) if site.strict and ln is STOPPED else (ln,))]


def audit_table(fails):
    r = Root()
    cases = [
        ("clean", [ARMED, req("GET", "continued"), STOPPED], UNREAD, (), True),
        ("continued POST", [ARMED, req("POST", "continued"), STOPPED], UNREAD, (), False),
        ("continued HEAD", [ARMED, req("HEAD", "continued"), req("OPTIONS", "continued"), STOPPED],
         UNREAD, (), True),
        ("waf POST", [ARMED, req("POST", "waf", path=WAF_PATH, origin=WAF_ORIGIN), STOPPED], UNREAD, (), True),
        ("unknown waf POST", [ARMED, req("POST", "waf", host="unknown.awswaf.com"), STOPPED],
         UNREAD, (), False),
        ("socket frame", [ARMED, {"ts": 3.0, "event": "ws_frame_sent"}, STOPPED], UNREAD, (), False),
        ("socket created", [ARMED, {"ts": 3.0, "event": "ws_created", "host": "x"}, STOPPED], UNREAD, (), False),
        ("unread drop", [ARMED, STOPPED], [{"g1": 2, "g2": 3}, {"g1": 0, "g2": 3}], (), False),
        ("unread rebounded", [ARMED, STOPPED], [{"g1": 1}, {"g1": 0}, {"g1": 1}], (), False),
        ("unread missing at close", [ARMED, STOPPED], [{"g1": 1, "g2": 0}, {"g2": 0}], (), False),
        ("unread rise", [ARMED, STOPPED], [{"g1": 0, "g2": 3}, {"g1": 1, "g2": 3}], (), True),
        ("one groups obs", [ARMED, STOPPED], [{"g1": 0}], (), False),
        ("empty first obs, drop later", [ARMED, STOPPED], [{}, {"g1": 2}, {"g1": 0}], (), False),
        ("empty first obs, steady", [ARMED, STOPPED], [{}, {"g1": 2}, {}, {"g1": 2}], (), True),
        ("no thread seen twice", [ARMED, STOPPED], [{}, {"g1": 2}, {"g2": 0}], (), False),
        ("no groups obs", [ARMED, STOPPED], None, (), False),
        ("missing stopped", [ARMED, req("GET", "continued")], UNREAD, (), False),
        ("watchdog trip", [ARMED, STOPPED], UNREAD, ("WATCHDOG_TRIP",), False),
        ("halt", [ARMED, {"ts": 4.0, "event": "halt", "reason": "write"}, STOPPED], UNREAD, ("HALT",), False),
        ("halt marker only", [ARMED, STOPPED], UNREAD, ("HALT",), False),
        ("blank unconfirmed", [ARMED, {"ts": 98.0, "event": "blank_unconfirmed", "targets": ["p1"], "by": "stop"},
                               STOPPED], UNREAD, (), False),
        ("unverified fake", [ARMED, req("POST", "faked", ts=20.0, path="/api/v1/it/pis",
                                        provenance="unverified"), STOPPED], UNREAD, (), True),
        ("every known label", [ARMED, *(req("GET", d) for d in ("continued", "denied", "refused", "faked")),
                               STOPPED], UNREAD, (), True),
        ("halted request, no halt marker yet", [ARMED, req("POST", "halted"), STOPPED], UNREAD, (), False),
        ("unknown label", [ARMED, req("GET", "reviewed"), STOPPED], UNREAD, (), False),
        ("no label", [ARMED, {k: v for k, v in req("GET", "").items() if k != "decision"}, STOPPED],
         UNREAD, (), False),
        ("empty label", [ARMED, req("GET", ""), STOPPED], UNREAD, (), False),
        ("odd label", [ARMED, req("GET", ["continued"]), STOPPED], UNREAD, (), False),
    ]
    results = {}
    for site in sites.SITES.values():
        for name, lines, unread, files, want in cases:
            d = r.session(f"{site.key}-{name.replace(' ', '-')}", swept(site, lines), unread, files)
            res = gate.audit(d, 100.0, site)
            results.setdefault(name, res)
            check(res.passed is want, f"audit {site.key} {name}: passed={res.passed} failures={res.failures}", fails)
    check(gate.audit(r.session("default-site", cases[0][1], UNREAD), 100.0).passed, "audit defaults to the site", fails)
    for name, lines, want in (
            ("event on unknown label", [ARMED, {**req("GET", "reviewed"), "event": "request"}, STOPPED], False),
            ("event on continued read", [ARMED, {**req("GET", "continued"), "event": "request"}, STOPPED], False),
            ("event with method", [ARMED, {"ts": 2.0, "event": "x", "method": "POST"}, STOPPED], False),
            ("site marker matches", [{"ts": 0.5, "event": "site", "site": "{site}"}, ARMED, STOPPED], True),
            ("site marker foreign", [{"ts": 0.5, "event": "site", "site": "{other}"}, ARMED, STOPPED], False)):
        for site in sites.SITES.values():
            other = "fanvue" if site.key != "fanvue" else "fansly"
            rows = [{**ln, "site": ln["site"].format(site=site.key, other=other)} if "site" in ln else ln
                    for ln in lines]
            res = gate.audit(r.session(f"{site.key}-{name.replace(' ', '-')}", swept(site, rows), UNREAD), 100.0, site)
            check(res.passed is want, f"audit {site.key} {name}: passed={res.passed} failures={res.failures}", fails)
    write_line = {"session": "x", **req("POST", "continued", path="/api/v1/x", query_keys=["\u2028"])}
    read_line = {"session": "x", **req("GET", "continued", path="/api/v1/x", query_keys=["\u2028"])}
    post_line = {"session": "x", **req("POST", "read_post", host=LF_HOST, path=LF_READ, query_keys=["\u2028"])}
    raw_cases = [
        ("U+2028 in a continued write", json.dumps(write_line, ensure_ascii=False), "", sites.FANSLY, False),
        ("U+2028 in a read", json.dumps(read_line, ensure_ascii=False), "", sites.FANSLY, True),
        ("U+2028 in a listed read_post", json.dumps(post_line, ensure_ascii=False), "", _lf(LF_READ), True),
        ("U+2028 in an unlisted read_post", json.dumps(post_line, ensure_ascii=False), "", sites.LOYALFANS, False),
        ("truncated gate line", '{"ts": 5.0, "decision": "contin', "", sites.FANSLY, False),
        ("non-object gate line", "[]", "", sites.FANSLY, False),
        ("truncated unread line", "", '{"ts": 12, "groups": {"g1"', sites.FANSLY, False),
    ]
    for name, gate_raw, unread_raw, site, want in raw_cases:
        d = r.session("raw-" + name.replace(" ", "-"), [ARMED], UNREAD)
        with (d / "gate.jsonl").open("a", encoding="utf-8") as f:
            f.write((gate_raw + "\n" if gate_raw else "")
                    + "".join(json.dumps({"session": "x", **ln}) + "\n" for ln in swept(site, [STOPPED])))
        if unread_raw:
            with (d / "unread.jsonl").open("a") as f:
                f.write(unread_raw + "\n")
        try:
            res = gate.audit(d, 100.0, site)
            passed, why = res.passed, res.failures
        except Exception as e:
            passed, why = None, type(e).__name__
        check(passed is want, f"audit {site.key} {name}: passed={passed} failures={why}", fails)
    fanvue_run = r.session("fanvue-run-audited-as-fansly", [{"ts": 0.5, "event": "site", "site": "fanvue"}, ARMED,
                                                             req("GET", "continued"), STOPPED], UNREAD)
    res = gate.audit(fanvue_run, 100.0, sites.FANSLY)
    check(not res.passed and any("captured under fanvue" in f for f in res.failures),
          f"a Fanvue session audited under Fansly rules fails: {res.failures}", fails)
    lf_run = r.session("loyalfans-run", [{"ts": 0.5, "event": "site", "site": "loyalfans"}, ARMED, req(
        "POST", "read_post", host=LF_HOST, path=LF_READ), SWEPT, STOPPED], UNREAD)
    check(gate.audit(lf_run, 100.0, _lf(LF_READ)).passed, "a LoyalFans run with a read_post passes as itself", fails)
    for site in (sites.FANSLY, sites.FANVUE):
        res = gate.audit(lf_run, 100.0, dataclasses.replace(site, read_posts=frozenset({(LF_HOST, LF_READ)})))
        check(len(res.failures) == 1 and "captured under loyalfans" in res.failures[0],
              f"a LoyalFans run with a read_post audited under {site.key}: {res.failures}", fails)
    with contextlib.redirect_stdout(io.StringIO()):
        code = gate.main(["audit", "--session", fanvue_run.name, "--root", str(r.root)])
    check(code == 1, f"CAPTURE_SITE unset + explicit Fanvue root: gate.py audit exits 1, got {code}", fails)
    clean = r.session("audit-json-site", [ARMED, req("GET", "continued"), STOPPED], UNREAD)
    with contextlib.redirect_stdout(io.StringIO()):
        gate.main(["audit", "--session", clean.name, "--root", str(r.root)])
    written = json.loads((clean / "audit.json").read_text())
    check(written.get("site") == "fansly" and written.get("passed") is True,
          f"audit.json records the site it was audited under: {written}", fails)
    with patch.object(gate, "SITE", _lf(LF_READ)), contextlib.redirect_stdout(io.StringIO()):
        code = gate.main(["audit", "--session", lf_run.name, "--root", str(r.root)])
    written = json.loads((lf_run / "audit.json").read_text())
    check((code, written.get("site"), written.get("passed")) == (0, "loyalfans", True),
          f"a LoyalFans audit is judged and stamped as LoyalFans: {code} {written}", fails)
    with patch.object(gate, "SITE", sites.FANVUE):
        g = gate.Gate(type("A", (), {"fan_account_id": None})(), r.root, "marker", "b", sites.FANVUE.api_origin)
        g.log_f.close()
    first = gate.read_jsonl(g.sdir / "gate.jsonl")[0]
    check((first.get("event"), first.get("site")) == ("site", "fanvue"), f"the gate records its site first: {first}",
          fails)
    check(results["waf POST"].counts.get("waf") == 1 and results["waf POST"].counts.get("continued_writes") == 0,
          f"audit counts WAF apart: {results['waf POST'].counts}", fails)
    check(any("rose" in w for w in results["unread rise"].warnings),
          f"audit warns on unread rise: {results['unread rise'].warnings}", fails)
    check(not results["clean"].warnings, f"clean audit has no warnings: {results['clean'].warnings}", fails)

    sid = "unverified-next-page"
    d = r.session(sid, [ARMED, req("POST", "faked", ts=time.time() - 50, path="/api/v1/it/pis",
                                   provenance="unverified"), STOPPED], UNREAD)
    pages = r.root / "pages" / "creator" / "stats"
    pages.mkdir(parents=True)
    early = pages / "early.meta.json"
    early.write_text(json.dumps({"session": sid}))
    os.utime(early, (time.time() - 100, time.time() - 100))
    nxt = pages / "overview.meta.json"
    nxt.write_text(json.dumps({"session": sid}))
    os.utime(nxt, (time.time() - 40, time.time() - 40))
    other = r.root / "pages" / "home.meta.json"
    other.write_text(json.dumps({"session": "someone-else"}))
    os.utime(other, (time.time() - 45, time.time() - 45))
    res = gate.audit(d, time.time())
    check(res.passed and any("creator/stats/overview" in w and "/api/v1/it/pis" in w for w in res.warnings),
          f"unverified fake warns naming the next saved page: {res.warnings}", fails)
    print("audit: fixture session table")


def unread_parse_table(fails):
    body = {"success": True, "response": {"data": [{"groupId": "missing"}, {"groupId": "zero", "unreadCount": 0}]}}
    check(readers.unread_from_groups(body) == {"groups": {"zero": 0}, "dropped": 1},
          "missing unread count is unknown and counted as dropped", fails)
    body = {"success": True, "response": {"data": [{"groupId": "zero", "unreadCount": 0}, {"unreadCount": 0},
                                                   {"groupId": "bad", "unreadCount": -1}, "x"]}}
    check(readers.unread_from_groups(body) == {"groups": {"zero": 0}, "dropped": 3},
          "rows without an id, a valid count or a dict shape are counted as dropped", fails)

    body = {"success": True, "response": {"data": [{"groupId": "g1", "unreadCount": 2},
                                                   {"groupId": "g2"}], "aggregationData": {}}}
    check(readers.unread_from_groups(body) == {"groups": {"g1": 2}, "dropped": 1}, "unread_from_groups reads data[]",
          fails)
    body = {"success": True, "response": {"data": [{"groupId": "g1", "unreadCount": "0"}]}}
    check(readers.unread_from_groups(body) == {"groups": {"g1": 0}, "dropped": 0}, "a whole page drops nothing", fails)
    check(readers.unread_from_groups({"success": False}) is None, "unread_from_groups on a failed reply", fails)
    me = {"success": True, "response": {"account": {"id": "1", "username": "u", "displayName": "D",
                                                    "avatar": {"id": "2", "locations": []}, "n": 3}}}
    check(readers.identity_from_me(me) == {"role": "creator", "username": "u", "displayName": "D",
                                        "accountId": "1"}, "identity_from_me", fails)
    check(readers.value_shape(me["response"]["account"]) == {
        "id": "str", "username": "str", "displayName": "str",
        "avatar": {"id": "str", "locations": []}, "n": "int"}, "value_shape keeps keys and types", fails)
    ids = {"success": True, "response": [{"id": "5", "username": "f", "displayName": "F"}]}
    check(readers.identity_from_accounts(ids, "5") == {"role": "fan", "username": "f", "displayName": "F",
                                                    "accountId": "5"}, "identity_from_accounts", fails)
    check(readers.identity_from_accounts(ids, "6") is None, "identity_from_accounts other id", fails)
    print("response readers: unread, identities, shape")


PLANTED_UUID = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
PLANTED_TOKEN = "eyJhbGciOiJIUzI1NiJ9abc123"
PLANTED_NAME = "planted_fan42"


def key_shape_table(fails):
    body = {"success": True, "response": {
        "account": {"id": "900000000000000001", "uuid": PLANTED_UUID, "username": USERNAME,
                    "displayName": "Planted Creator", "email": "planted@example.com",
                    "hash": "DEADBEEFcafe0123", "token": PLANTED_TOKEN, "short": "cafe", "n": 3, "f": 1.5,
                    "ok": False, "gone": None, "avatar": {"locations": []}, "meta": {}},
        "groups": [{"groupId": "42", "unreadCount": 2}, {"groupId": "Planted Creator", "extra": 1}],
        "mixed": {"unreadCount": 1, PLANTED_NAME: 2, "planted@example.com": 3, PLANTED_UUID: 4},
        "byId": {"900000000000000001": {"x": 1}, PLANTED_UUID: {"y": 2}}}}
    want = {
        "$.success": "bool",
        "$.response.account.id": "str:digits:18",
        "$.response.account.uuid": "str:uuid:36",
        "$.response.account.username": "str:other:14",
        "$.response.account.displayName": "str:other:15",
        "$.response.account.email": "str:email:19",
        "$.response.account.hash": "str:hex:16",
        "$.response.account.token": "str:token:26",
        "$.response.account.short": "str:other:4",
        "$.response.account.n": "int",
        "$.response.account.f": "float",
        "$.response.account.ok": "bool",
        "$.response.account.gone": "null",
        "$.response.account.avatar.locations": "[]",
        "$.response.account.meta": "{}",
        "$.response.groups[].groupId": "str:digits:2",
        "$.response.groups[].unreadCount": "int",
        "$.response.mixed.unreadCount": "int",
        "$.response.mixed.{other:13}": "int",
        "$.response.mixed.{email:19}": "int",
        "$.response.mixed.{uuid:36}": "int",
        "$.response.byId.{key:digits}.x": "int",
    }
    for ids in ([], IDS):
        got = gate.key_shapes(body, ids)
        check(got == want, f"key_shapes with {len(ids)} identities: {json.dumps(got, indent=1)}", fails)
    got = gate.key_shapes({"byName": {USERNAME: 1}, "m": {USERNAME: 1, "n": 2}}, IDS)
    check(got == {"$.byName.{key:other}": "int", "$.m.{username}": "int", "$.m.n": "int"},
          f"a known identity as a key: {got}", fails)
    check(gate.key_shapes([], []) == {"$": "[]"} and gate.key_shapes("x", []) == {"$": "str:other:1"},
          "key_shapes on a bare list and scalar", fails)
    planted = ("900000000000000001", PLANTED_UUID, PLANTED_NAME, PLANTED_TOKEN, "Planted Creator",
               "planted@example.com", "DEADBEEFcafe0123", "cafe\"", "SECRETTOK", "plantedcreator99")
    url = (f"https://privacy.com.br/api/v1/profile/plantedcreator99/{PLANTED_UUID}/42/planted%40example.com/"
           f"{PLANTED_TOKEN}/log-exception?{PLANTED_TOKEN}&{PLANTED_NAME}=1&token=SECRETTOK&limit=10")
    for ids in ([], IDS):
        line = gate.key_shape_line(1.0, "s1", url, body, ids)
        text = json.dumps(line)
        for value in planted:
            check(value not in text, f"key-shape line with {len(ids)} identities holds {value!r}", fails)
        check(line["path"] == "/api/v1/profile/{token:16}/{uuid:36}/{digits:2}/{email:19}/{token:26}/log-exception"
              and line["query_keys"] == ["limit", "token", "{other:13}", "{token:26}"]
              and line["host"] == "privacy.com.br" and line["keys"] == want,
              f"key-shape line fields with {len(ids)} identities: {line}", fails)
    line = gate.key_shape_line(1.0, "s1", f"https://privacy.com.br/api/{USERNAME}?{USERNAME}=1", {}, IDS)
    check(line["path"] == "/api/{username}" and line["query_keys"] == ["{username}"],
          f"a known all-letter username in path and query key: {line}", fails)
    check(gate.key_shapes_on() is False, "key-shape logging is off for Fansly", fails)
    with patch.object(gate, "SITE", sites.PRIVACY):
        check(gate.key_shapes_on() is True, "key-shape logging is on for privacy.com.br", fails)
    seeded = [{"role": "creator", "username": "janedoe", "displayName": "Jane", "accountId": "7"}]
    line = gate.key_shape_line(1.0, "s1", "https://privacy.com.br/api/janedoe/posts?janedoe=1&baresecret&limit=2",
                               {"byName": {"janedoe": 1, "total": 2}}, seeded)
    check(line["path"] == "/api/{username}/posts" and line["query_keys"] == ["limit", "{other:10}", "{username}"]
          and line["keys"] == {"$.byName.{username}": "int", "$.byName.total": "int"}
          and "janedoe" not in json.dumps(line) and "baresecret" not in json.dumps(line),
          f"a seeded all-letter username and a bare query key never logged: {line}", fails)
    for value, want in (("application/json; charset=utf-8", True), ("application/vnd.api+json", True),
                        ("text/plain; profile=json", False), ("text/x-component", False),
                        ("application/jsonp", False), ("text/json+x", False)):
        check(gate._is_json([{"name": "Content-Type", "value": value}]) is want, f"_is_json {value!r} != {want}", fails)
    check(not gate._is_json(None), "_is_json with no headers", fails)
    print("key_shapes: key paths and types, ids/tokens/emails as class and length, known identities redacted")


class ShapeConn:
    def __init__(self, body):
        self.body, self.sent = body, []

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        self.sent.append(method)
        return {"body": json.dumps(self.body), "base64Encoded": False}


def shapes_gate_table(fails):
    url = "https://service.privacy.com.br/api/janedoe/feed?limit=1"
    json_ct = [{"name": "content-type", "value": "application/json"}]
    with patch.object(gate, "SITE", sites.PRIVACY):
        for seed in (None, [{"role": "creator", "username": "janedoe", "displayName": "Jane", "accountId": "7"}]):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                if seed:
                    (root / "identities.json").write_text(json.dumps(seed))
                args = type("A", (), {"fan_account_id": None})()
                g = gate.Gate(args, root, "s1", "b", sites.PRIVACY.api_origin)
                g.conn = ShapeConn({"janedoe": {"n": 1}, "total": 2})
                asyncio.run(g.read_response("S", "R", url, "GET", json_ct, 200))
                asyncio.run(g.read_response("S", "R2", url, "GET", [{"name": "content-type", "value": "text/plain"}], 200))
                g.log_f.close()
                events = [ln.get("event") for ln in gate.read_jsonl(g.sdir / "gate.jsonl")][1:]
                lines = gate.read_jsonl(g.sdir / "keyshapes.jsonl")
                shape_patterns = [p for p in g.patterns if p.get("resourceType")]
                if seed is None:
                    check(events == ["keyshapes_off"] and lines == [] and g.conn.sent == [] and not shape_patterns,
                          f"no identities: no key-shape lines, no body read, one event: {events} {lines}", fails)
                else:
                    text = json.dumps(lines)
                    check(events == [] and len(lines) == 1 and len(g.conn.sent) == 1 and len(shape_patterns) == 2
                          and "janedoe" not in text and lines[0]["path"] == "/api/{username}/feed"
                          and lines[0]["keys"] == {"$.{username}.n": "int", "$.total": "int"},
                          f"root-seeded identities: one redacted line, JSON only: {lines} sent={g.conn.sent}", fails)
    with tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": None})(), Path(tmp), "s1", "b", API)
        g.log_f.close()
        logged = [{k: v for k, v in ln.items() if k != "ts"} for ln in gate.read_jsonl(g.sdir / "gate.jsonl")]
        check(logged == [{"session": "s1", "event": "site", "site": "fansly"}]
              and not [p for p in g.patterns if p.get("resourceType")],
              "Fansly gate: no key-shape event, no extra response patterns", fails)
    print("gate key shapes: off without identities, on and redacted with root-seeded ones")


def mask_table(fails):
    tok, ck = "Bearer zq9X" + "a" * 30, "sid=abcd" + "9" * 20
    with tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": None})(), Path(tmp), "s1", "b", API)
        g.log({"decision": "halt", "auth": tok, "cookie": ck, "note": f"Authorization: {tok}"})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            asyncio.run(g.halt(f"denied POST with {tok} Cookie: {ck}"))
        g.log_f.close()
        text = (g.sdir / "gate.jsonl").read_text() + (g.sdir / "HALT").read_text() + out.getvalue()
        check("a" * 30 not in text and "9" * 20 not in text and "zq9X***" in text and "abcd***" in text,
              f"gate log, HALT file and stdout keep 4 chars + *** of tokens and cookies: {text[:300]!r}", fails)
    print("gate mask: tokens and cookies cut to 4 chars + *** in log, HALT and stdout")


PV_CONTEXT = {"profileName": "fakecreatr", "nickname": "Fake Nick", "userType": 1, "avatarUrl": "x",
              "followers": 0, "following": 0, "verified": False, "viewedFlows": ["fakeflow"], "profileAccounts": []}
PV_WALLET = {"creatorId": 11111111, "userId": 10000001, "state": "fakestate", "canTransact": False,
             "rollout": {"newMybank": False}, "disabledFeatures": []}
PV_FAN_ID = 10000002


class DispatchConn:
    def __init__(self, bodies):
        self.bodies, self.sent = bodies, []

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        self.sent.append((method, (params or {}).get("requestId")))
        b = self.bodies.get((params or {}).get("requestId"))
        return {"body": b if isinstance(b, str) else json.dumps(b), "base64Encoded": False}


LF_UID, LF_SLUG, LF_NAME = "uidSynthetic_0123456789-abcdefghijklmnopqrstuv", "plantedslug", "Planted Person"
LF_TOKEN = "lfTok-0123456789_abcdefghijklmnopqrstuvwxyzABCDEF"
LF_PK, LF_SK = "PKsynthetic/0001+Zq", "SKsynthetic/0002+Zq"
LF_API = sites.LOYALFANS.api_origin
LF_SOCKET = f"wss://interact.loyalfans.com/socket.io/?EIO=4&transport=websocket&token={LF_TOKEN}"


def lf_me(kind="model", status=1, uid=LF_UID, slug=LF_SLUG, **top):
    return {"response": {"user": {"uid": uid, "slug": slug, "name": LF_NAME, "user_type": kind}, "appliance_status": status,
                         "adt": {"region": {"n": 1}, "pk": LF_PK, "sk": LF_SK}, "balance": {"n": 1}}, **top}


LF_OLD_ME = {"success": True, "user": lf_me()["response"]}


def loyalfans_identity_table(fails):
    creator = {"role": "creator", "username": LF_SLUG, "displayName": LF_NAME, "accountId": LF_UID}
    for name, body, want in (
            ("approved model", lf_me(), creator),
            ("member", lf_me("member", 0), {**creator, "role": "fan"}),
            ("model not approved", lf_me(status=0), None),
            ("status as a string", lf_me(status="1"), None),
            ("status as a bool", lf_me(status=True), None),
            ("no status", lf_me(status=None), None),
            ("studio", lf_me("studio"), None),
            ("no user type", lf_me(None), None),
            ("numeric uid", lf_me(uid=5), None),
            ("empty uid", lf_me(uid=""), None),
            ("no slug", lf_me(slug=None), None),
            ("the old envelope", LF_OLD_ME, None),
            ("user one level up", {"response": {**lf_me()["response"]["user"], "appliance_status": 1}}, None),
            ("response is a list", {"response": [lf_me()["response"]]}, None),
            ("no body", None, None)):
        got = readers.loyalfans_identity(body)
        check(got == want, f"loyalfans identity {name}: {got}", fails)
    check(readers.reader_for("loyalfans", "/api/v1/auth/user/me") is not None
          and readers.reader_for("loyalfans", "/api/v1/auth/user/me/x") is None
          and readers.reader_for("loyalfans", "/api/v1/auth/user/me", "POST") is None
          and readers.reader_for("loyalfans", "/api/v2/messages", "POST") is not None
          and readers.reader_for("loyalfans", "/api/v2/messages") is None
          and readers.reader_for("loyalfans", "/api/v2/messages/gallery", "POST") is None
          and readers.reader_for("fansly", "/api/v2/messages", "POST") is None
          and readers.response_patterns("loyalfans") == ["/api/v1/auth/user/me*", "/api/v2/messages*"],
          "loyalfans reads the identity GET and the inbox POST", fails)


HANG = object()


class LfConn(DispatchConn):
    async def send(self, method, params=None, session_id=None, timeout=10.0):
        if method == "Fetch.getResponseBody" and self.bodies.get(params["requestId"]) is HANG:
            await asyncio.sleep(60)
        if method != "Fetch.getResponseBody":
            return {"targetInfos": []}
        return await super().send(method, params, session_id, timeout)


def lf_run(events, bodies=None, plant=None, r=None, sid="s1", accounts=None):
    r = r or Root()
    args = type("A", (), {"fan_account_id": None, "port": 9999})()
    out = io.StringIO()
    with patch.object(gate, "SITE", sites.LOYALFANS), contextlib.redirect_stdout(out):
        g = gate.Gate(args, r.root, sid, "b", LF_API, accounts)
        (g.sdir / "unread.jsonl").write_text("".join(json.dumps({"groups": u}) + "\n" for u in UNREAD))
        for rel, text in (plant or {}).items():
            (r.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (r.root / rel).write_text(text)
        gate.write_json(g.sdir / "watchdog.heartbeat", {"ts": time.time() + 5})
        conn = LfConn(bodies or {})
        conn.closed = type("E", (), {"is_set": staticmethod(lambda: False)})()

        async def connect(port, on_event):
            for m in events:
                on_event({"method": m[0], "sessionId": "S", "params": m[1]})
            return conn

        async def armed(path):
            gate.write_json(gate.ports_path(r.root, 9999), {"session": sid})
        g.publish_armed = armed

        async def stopped():
            run = asyncio.create_task(g.run())
            await asyncio.sleep(0.05)
            await gate.do_stop(9999, r.root)
            return await run
        with patch.object(gate, "connect", connect), patch.object(gate, "_blank", return_value=(0, [])):
            code = asyncio.run(stopped())
    return r, g, code, gate.audit(g.sdir, time.time() + 1, sites.LOYALFANS), out.getvalue()


def lf_sent(rid, url, auth=f"Bearer {LF_TOKEN}"):
    return ("Fetch.requestPaused", {"requestId": rid, "resourceType": "XHR", "request": {
        "url": url, "method": "GET", "headers": {"Authorization": auth} if auth else {}}})


def lf_got(rid, url=LF_API + "/api/v1/auth/user/me"):
    return ("Fetch.requestPaused", {"requestId": rid, "resourceType": "XHR", "responseStatusCode": 200,
                                    "request": {"url": url, "method": "GET"}})


LF_FAN, LF_FAN_SLUG = "uidOwnFan_0123456789-abcdefghijklmnopqrstuvwxyz", "plantedfan"
LF_STRANGER = "uidStranger_0123456789-abcdefghijklmnopqrstuv"
LF_ACCOUNTS = {"expect": {"role": "creator", "uid": LF_UID}, "own_fan": {"uid": LF_FAN, "slug": LF_FAN_SLUG}}
LF_OWN = LF_ACCOUNTS["own_fan"]
LF_THREAD = "/api/v1/messages/with/"
LF_INBOX = LF_API + "/api/v2/messages"
LF_WHOLE = json.dumps({"limit": 20, "all": True})


def lf_row(uid, unread=False, slug=None, **last):
    seen = None if unread else {"date": "2026-01-02 03:04:05"}
    return {"read": not unread, "last_message": {"own": False, "seen_at": seen, **last}, "partner": {"uid": uid, "slug": slug or (LF_FAN_SLUG if uid == LF_FAN else "s")}}


def lf_inbox(*rows):
    return {"success": True, "conversations": list(rows)}


def lf_posted(rid, sent=LF_WHOLE, url=LF_INBOX, status=200):
    return ("Fetch.requestPaused", {"requestId": rid, "resourceType": "XHR", "responseStatusCode": status,
                                    "request": {"url": url, "method": "POST", **({"postData": sent} if sent else {})}})


def lf_proof(sessions, sid, uid=LF_UID, slug=LF_SLUG, role="creator", accounts=None):
    d = sessions / sid
    gate.write_json(d / "accounts.json", LF_ACCOUNTS if accounts is None else accounts)
    gate.write_json(d / "identities.json", [{"role": role, "username": slug, "displayName": LF_NAME, "accountId": uid}])


def loyalfans_own_profile_table(fails):
    photos, videos = f"{LF_API}/api/v2/social/photos", f"{LF_API}/api/v2/social/videos"
    ok = f"{photos}/ourcreator"
    with patch.object(gate, "SITE", sites.LOYALFANS):
        for method, url, own, want in (
                ("POST", ok, "ourcreator", "own_profile"), ("POST", f"{videos}/ourcreator", "ourcreator", "own_profile"),
                ("POST", photos, None, "read_post"), ("POST", ok, None, "halted"), ("POST", ok, "", "halted"),
                ("POST", f"{photos}/", "", "halted"), ("POST", f"{photos}/stranger", "ourcreator", "halted"),
                ("POST", ok + "2", "ourcreator", "halted"), ("POST", ok[:-1], "ourcreator", "halted"),
                ("POST", ok + "/", "ourcreator", "halted"), ("POST", ok + "/delete", "ourcreator", "halted"),
                ("POST", ok + "?ngsw-bypass=", "ourcreator", "own_profile"), ("POST", f"{photos}/stranger?u=/ourcreator", "ourcreator", "halted"), ("POST", ok + "#x", "ourcreator", "halted"),
                ("POST", f"{photos}/stranger/../ourcreator", "ourcreator", "halted"),
                ("POST", f"{photos}/OurCreator", "ourcreator", "halted"), ("POST", f"{photos}/%6furcreator", "ourcreator", "halted"),
                ("POST", f"{LF_API}/api/v2/social/get-tippers/ourcreator", "ourcreator", "halted"),
                ("POST", ok.replace("https", "http"), "ourcreator", "halted"), ("POST", ok.replace("www.", "x."), "ourcreator", "halted"),
                ("DELETE", ok, "ourcreator", "halted"), ("PUT", ok, "ourcreator", "halted")):
            got = gate.decide(method, url, "XHR", False, LF_API, None, own)
            check(got.decision == want, f"own profile {method} {url} own={own!r}: {got}", fails)
        check(gate.decide("POST", ok, "XHR", True, LF_API, None, "ourcreator").decision == "denied", "a halted gate reads no profile", fails)
        for name, accounts, slug, want in (
                ("ours", LF_ACCOUNTS, LF_SLUG, "Fetch.continueRequest"), ("a stranger's", LF_ACCOUNTS, "stranger", "Fetch.failRequest"),
                ("typed, not proved", {"expect": {"role": "creator", "uid": LF_FAN}, "own_profile": LF_SLUG}, LF_SLUG, "Fetch.failRequest")):
            conn = FakeConn([])
            b, sdir = _sw_backstop(conn)
            b.api_origin = LF_API
            lf_proof(sdir.parent, "s", accounts=accounts)
            asyncio.run(b.paused("p", {"requestId": "r", "request": {"url": f"{photos}/{slug}", "method": "POST"}}))
            check([m for m, *_ in conn.calls if m.startswith("Fetch.")] == [want], f"watchdog and profile {name}: {conn.calls}", fails)

    other = "uidOther_0123456789-abcdefghijklmnopqrstuvwxyz"
    me, fan_me = {"expect": LF_ACCOUNTS["expect"]}, {"expect": {"role": "fan", "uid": LF_FAN}}
    ours, renamed, stranger = {}, {"slug": "renamed"}, {"uid": other, "slug": "stranger", "accounts": {"expect": {"role": "creator", "uid": other}}}
    row = req("POST", "own_profile", host=LF_HOST, path="/api/v2/social/photos/{username}")
    for name, accounts, proofs, ln, want in (
            ("proved in this session", me, {"s5": ours}, row, True),
            ("an accounts file that still types a handle", {**me, "own_profile": "typed"}, {"s5": ours}, row, True),
            ("proved in an earlier session", me, {"s1": ours}, row, True), ("a fan session, proved earlier", fan_me, {"s1": ours}, row, True),
            ("proved twice alike", me, {"s1": ours, "s5": ours}, row, True), ("proved only later", fan_me, {"s6": ours}, row, False),
            ("a new handle later", me, {"s5": ours, "s6": renamed}, row, True),
            ("typed, never proved", {**me, "own_profile": LF_SLUG}, {}, row, False), ("no accounts file", None, {"s1": ours}, row, False),
            ("proof of another uid than its session expects", me, {"s1": {"accounts": {"expect": {"role": "creator", "uid": other}}}}, row, False),
            ("proof from a session that expected no one", me, {"s1": {"accounts": {}}}, row, False),
            ("a fan's own identity", fan_me, {"s1": {"role": "fan"}}, row, False),
            ("another creator than this session's", me, {"s1": stranger}, row, False),
            ("two handles for one uid", me, {"s1": renamed, "s5": ours}, row, False), ("two creators", fan_me, {"s1": ours, "s2": stranger}, row, False),
            ("a handle that is a path", me, {"s5": {"slug": LF_SLUG + "/delete"}}, row, False),
            ("another path", me, {"s5": ours}, {**row, "path": "/api/v2/social/get-tippers/{username}"}, False),
            ("another host", me, {"s5": ours}, {**row, "host": "x.com"}, False), ("a GET", me, {"s5": ours}, {**row, "method": "GET"}, False)):
        r = Root()
        d = r.session("s5", swept(sites.LOYALFANS, [ARMED, ln, STOPPED]), UNREAD)
        for sid, kw in proofs.items():
            lf_proof(r.root / "sessions", sid, **kw)
        (d / "accounts.json").unlink(missing_ok=True)
        if accounts:
            store.keep_accounts(d, accounts)
        res = gate.audit(d, 100.0, sites.LOYALFANS)
        check(res.passed if want else len(res.failures) == 1 and "own creator's" in res.failures[0], f"audit of a profile read, {name}: {res.failures}", fails)
        if ln is row:
            with patch.object(gate, "SITE", sites.LOYALFANS):
                got = gate.profile_owner(d, f"{photos}/x", LF_API)
            check(got == (LF_SLUG if want else None), f"the proved handle, {name}: {got!r}", fails)
    print("loyalfans own profile: the handle is the proved creator's; gate, watchdog and audit agree")


def loyalfans_profile_session(fails):
    tabs = [("Fetch.requestPaused", {"requestId": t, "resourceType": "XHR", "request": {
        "url": f"{LF_API}/api/v2/social/{t}/{LF_SLUG}", "method": "POST"}}) for t in ("photos", "videos")]
    signed_in = [lf_sent("m1", LF_API + "/api/v1/auth/user/me"), lf_got("m1")]
    fan_me = {"expect": {"role": "fan", "uid": LF_FAN}}, {"m1": lf_me("member", uid=LF_FAN, slug=LF_FAN_SLUG)}
    ours = LF_ACCOUNTS, {"m1": lf_me()}
    proof = {"sessions/s0/accounts.json": json.dumps(LF_ACCOUNTS), "sessions/s0/identities.json": json.dumps([readers.loyalfans_identity(lf_me())])}
    passed, stopped = ["own_profile"] * 2, ["halted", "denied"]

    def run(name, events, who, want, r=None, sid="s1", plant=None):
        r, g, code, res, out = lf_run(events, who[1], plant, r, sid, who[0])
        log = (g.sdir / "gate.jsonl").read_text()
        rows = [x for x in gate.read_jsonl(g.sdir / "gate.jsonl") if "/social/" in x.get("path", "")]
        check([x["decision"] for x in rows] == want and res.passed == (want == passed), f"session, {name}: {rows} {res.failures}", fails)
        halt = (g.sdir / "HALT").read_text() if (g.sdir / "HALT").exists() else ""
        check(LF_SLUG not in log + out + halt, f"session, {name}: the handle is masked", fails)
        return r
    r = run("the handle proved first", signed_in + tabs, ours, passed)
    run("a later fan session, before it signed in", tabs + signed_in, fan_me, passed, r, "s2")
    run("nothing proved yet", tabs + signed_in, ours, stopped)
    run("a typed handle", tabs + signed_in, ({**LF_ACCOUNTS, "own_profile": LF_SLUG}, ours[1]), stopped)
    run("a fan session, no creator proved", signed_in + tabs, fan_me, stopped)
    run("proved by another session while the gate runs", signed_in + tabs, fan_me, passed, plant=proof)
    run("an earlier session proved another handle", signed_in + tabs, ours, stopped,
        plant={**proof, "sessions/s0/identities.json": json.dumps([readers.loyalfans_identity(lf_me(slug="renamed"))])})

    for sid, want in (("s2", "Fetch.continueRequest"), ("s0", "Fetch.failRequest")):
        (r.root / "sessions" / sid).mkdir(exist_ok=True)
        gate.write_json(r.root / "sessions" / sid / "accounts.json", fan_me[0])
        gate.write_json(gate.ports_path(r.root, 9999), {"session": sid, "api_origin": LF_API})
        conn, done = FakeConn([]), []

        async def started(self):
            async def ask():
                while not self.session:
                    await asyncio.sleep(0.01)
                await self.paused("p", tabs[0][1])
                done.append(True)
            self.conn, self.tasks = conn, {asyncio.create_task(ask())}
            conn.closed = type("E", (), {"is_set": staticmethod(lambda: bool(done))})()
            return conn
        with patch.object(gate, "SITE", sites.LOYALFANS), patch.object(watch.Backstop, "start", started), \
                contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(asyncio.wait_for(watch.watch(9999, r.root), 10))
        got = [m for m, *_ in conn.calls if m.startswith("Fetch.")]
        check(got == [want], f"watchdog of session {sid}, the handle proved in s1: {got}", fails)
    print("loyalfans profile session: gate and watchdog pass the two tabs only once the handle is proved")


def loyalfans_own_fan_table(fails):
    own = LF_API + LF_THREAD + LF_FAN
    named = LF_API + LF_THREAD + LF_FAN_SLUG
    enc = LF_FAN.replace("u", "%75", 1)
    rows = [
        ("GET", own, LF_OWN, "own_thread"), ("GET", own + "?limit=20&page_token=x", LF_OWN, "own_thread"),
        ("GET", own, None, "halted"), ("GET", own, {}, "halted"),
        ("GET", LF_API + LF_THREAD, {"uid": "", "slug": ""}, "halted"),
        ("GET", LF_API + LF_THREAD + LF_STRANGER, LF_OWN, "halted"),
        ("GET", LF_API + LF_THREAD + LF_FAN.lower(), LF_OWN, "halted"),
        ("GET", LF_API + LF_THREAD + LF_FAN.upper(), LF_OWN, "halted"),
        ("GET", own + "x", LF_OWN, "halted"), ("GET", own[:-1], LF_OWN, "halted"),
        ("GET", own + "/", LF_OWN, "halted"), ("GET", own + "/more", LF_OWN, "halted"),
        ("GET", own + "#x", LF_OWN, "halted"), ("GET", own + ";x", LF_OWN, "halted"),
        ("GET", LF_API + LF_THREAD + enc, LF_OWN, "halted"),
        ("GET", f"{own}/../{LF_STRANGER}", LF_OWN, "halted"),
        ("GET", f"{own}%2f..%2f{LF_STRANGER}", LF_OWN, "halted"),
        ("GET", f"{LF_API}/api/v1/messages//with/{LF_FAN}", LF_OWN, "halted"),
        ("GET", f"{LF_API}/api/v1/x/../messages/with/{LF_FAN}", LF_OWN, "halted"),
        ("GET", LF_API + "/api/v1/Messages/with/" + LF_FAN, LF_OWN, "halted"),
        ("GET", f"{LF_API}{LF_THREAD}{LF_STRANGER}?u={LF_FAN}", LF_OWN, "halted"),
        ("GET", f"https://loyalfans.com{LF_THREAD}{LF_FAN}", LF_OWN, "halted"),
        ("GET", f"http://www.loyalfans.com{LF_THREAD}{LF_FAN}", LF_OWN, "halted"),
        ("GET", f"https://www.loyalfans.com:443{LF_THREAD}{LF_FAN}", LF_OWN, "halted"),
        ("GET", f"https://www.loyalfans.com{LF_THREAD}{LF_FAN}".replace("://", "://x@"), LF_OWN, "halted"),
        ("GET", named, LF_OWN, "own_thread"), ("GET", named + "?timezone=x&mid=y", LF_OWN, "own_thread"),
        ("GET", named, None, "halted"), ("GET", named, {"uid": LF_FAN}, "halted"),
        ("GET", LF_API + LF_THREAD, LF_OWN, "halted"), ("GET", LF_API + LF_THREAD + "stranger", LF_OWN, "halted"),
        ("GET", named + "9", LF_OWN, "halted"), ("GET", named[:-1], LF_OWN, "halted"),
        ("GET", named.replace("planted", "Planted"), LF_OWN, "halted"), ("GET", named.replace("pl", "%70l"), LF_OWN, "halted"),
        ("GET", named + "/", LF_OWN, "halted"), ("GET", named + "/stranger", LF_OWN, "halted"),
        ("GET", named + "#x", LF_OWN, "halted"), ("GET", named + "%2f..%2fstranger", LF_OWN, "halted"),
        ("GET", f"{LF_API}/api/v1/messages/mark-conversation/read/{LF_FAN_SLUG}", LF_OWN, "refused"),
        ("GET", f"{LF_API}/api/v2/messages/gallery/{LF_FAN_SLUG}", LF_OWN, "refused"),
        ("GET", f"{LF_API}/api/v2/messages/get-message/{LF_FAN}/m1", LF_OWN, "refused"),
        ("POST", named, LF_OWN, "halted"),
        ("HEAD", own, LF_OWN, "halted"), ("OPTIONS", own, LF_OWN, "halted"),
        ("POST", own, LF_OWN, "halted"), ("DELETE", own, LF_OWN, "halted"),
        ("GET", f"{LF_API}/api/v1/messages/mark-conversation/{LF_FAN}/read", LF_OWN, "refused"),
        ("GET", f"{LF_API}/api/v1/messages/mark-conversations-as-read", LF_OWN, "refused"),
        ("GET", f"{LF_API}/api/v2/messages/gallery/{LF_FAN}", LF_OWN, "refused"),
        ("POST", f"{LF_API}/api/v2/messages/gallery/{LF_FAN}", LF_OWN, "halted")]
    with patch.object(gate, "SITE", sites.LOYALFANS):
        for method, url, fan, want in rows:
            got = gate.decide(method, url, "XHR", False, LF_API, fan)
            check(got.decision == want, f"own thread {method} {url} fan={fan!r}: {got}", fails)
        check(gate.decide("GET", own, "XHR", True, LF_API, LF_OWN).decision == "denied", "a halted gate reads no thread", fails)
    with patch.object(gate, "SITE", dataclasses.replace(sites.LOYALFANS, thread_read=None)):
        check(gate.decide("GET", own, "XHR", False, LF_API, LF_OWN).decision == "refused", "no thread_read, no pass", fails)

    for uid, want in ((LF_FAN, ("Fetch.continueRequest", "own_thread")), (LF_FAN_SLUG, ("Fetch.continueRequest", "own_thread")),
                      (LF_STRANGER, ("Fetch.failRequest", "halted"))):
        with patch.object(gate, "SITE", sites.LOYALFANS):
            conn = FakeConn([])
            b, sdir = _sw_backstop(conn)
            b.api_origin, b.own_fan = LF_API, LF_ACCOUNTS["own_fan"]
            (sdir / "unread.jsonl").write_text(json.dumps({"groups": {}, "own_fan": True}) + "\n")
            asyncio.run(b.paused("p", lf_sent("t", LF_API + LF_THREAD + uid)[1]))
        got = [m for m, *_ in conn.calls if m.startswith("Fetch.")], [ln["decision"] for ln in _jsonl(sdir)]
        check(got[0] == [want[0]] and got[1] in ([], [want[1]]), f"watchdog and own thread {want[1]}: {got}", fails)

    for name, obs, uid, want in (("handle, no inbox yet", None, LF_FAN_SLUG, "halted"), ("handle, not proved", [{}], LF_FAN_SLUG, "halted"),
                                 ("handle, another account's", [{"own_fan": True}, {"own_fan": False}], LF_FAN_SLUG, "halted"),
                                 ("uid, not proved", [{}], LF_FAN, None)):
        with patch.object(gate, "SITE", sites.LOYALFANS):
            b, sdir = _sw_backstop(FakeConn([]))
            b.api_origin, b.own_fan = LF_API, LF_OWN
            if obs is not None:
                (sdir / "unread.jsonl").write_text("".join(json.dumps(o) + "\n" for o in obs))
            asyncio.run(b.paused("p", lf_sent("t", LF_API + LF_THREAD + uid)[1]))
        check((sdir / "HALT").exists() == (want == "halted"), f"watchdog, {name}: {_jsonl(sdir)}", fails)

    with patch.object(gate, "SITE", sites.LOYALFANS):
        b, sdir = _sw_backstop(FakeConn([]))
        b.api_origin, b.own_fan, halted = LF_API, LF_OWN, []
        for proof in (True, False):
            with (sdir / "unread.jsonl").open("a") as f:
                f.write(json.dumps({"own_fan": proof}) + "\n")
            asyncio.run(b.paused("p", lf_sent("t", LF_API + LF_THREAD + LF_FAN_SLUG)[1]))
            halted.append((sdir / "HALT").exists())
    check(halted == [False, True], f"the watchdog drops a proof the inbox takes back: {halted}", fails)
    for name, method, path in (("a torn inbox log proves no handle", "GET", LF_THREAD + LF_FAN_SLUG),
                               ("a profile handle is masked", "POST", "/api/v2/social/photos/some.one")):
        with patch.object(gate, "SITE", sites.LOYALFANS):
            b, sdir = _sw_backstop(FakeConn([]))
            b.api_origin, b.own_fan = LF_API, LF_OWN
            (sdir / "unread.jsonl").write_text(json.dumps({"own_fan": True}) + "\n{torn\n")
            sent = lf_sent("t", LF_API + path)[1]
            asyncio.run(b.paused("p", {**sent, "request": {**sent["request"], "method": method}}))
        said = (sdir / "HALT").read_text() if (sdir / "HALT").exists() else ""
        check(said and "some.one" not in said + (sdir / "gate.jsonl").read_text(), f"watchdog, {name}: {said!r}", fails)

    r = Root()
    (r.root / "sessions" / "s1").mkdir(parents=True)
    store.keep_accounts(r.root / "sessions" / "s1", LF_ACCOUNTS)
    gate.write_json(gate.ports_path(r.root, 9999), {"session": "s1", "api_origin": LF_API})
    seen = []

    async def started(self):
        seen.append(self)
        return type("C", (), {"closed": type("E", (), {"is_set": staticmethod(lambda: True)})()})()
    with patch.object(watch.Backstop, "start", started), contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(watch.watch(9999, r.root))
    check(seen[0].own_fan == LF_ACCOUNTS["own_fan"], f"the watchdog reads the session's own fan: {seen[0].own_fan}", fails)

    r = Root()
    good = req("GET", "own_thread", host=LF_HOST, path=LF_THREAD + "{id}")
    for i, (name, ln, accounts, site, want) in enumerate((
            ("our fan", good, LF_ACCOUNTS, sites.LOYALFANS, None),
            ("our fan by name", {**good, "path": LF_THREAD + "{username}"}, LF_ACCOUNTS, sites.LOYALFANS, None),
            ("no fan given", good, {"expect": LF_ACCOUNTS["expect"]}, sites.LOYALFANS, "not our own fan's"),
            ("no accounts file", good, None, sites.LOYALFANS, "not our own fan's"),
            ("another uid", {**good, "path": LF_THREAD + LF_STRANGER}, LF_ACCOUNTS, sites.LOYALFANS, "not our own fan's"),
            ("another host", {**good, "host": "loyalfans.com"}, LF_ACCOUNTS, sites.LOYALFANS, "not our own fan's"),
            ("mark-read", {**good, "path": "/api/v1/messages/mark-conversation/{id}/read"}, LF_ACCOUNTS, sites.LOYALFANS,
             "not our own fan's"),
            ("POST", {**good, "method": "POST"}, LF_ACCOUNTS, sites.LOYALFANS, "not our own fan's"),
            ("another site", good, LF_ACCOUNTS, sites.FANSLY, "not our own fan's"),
            ("passed without the decision", {**good, "decision": "continued"}, LF_ACCOUNTS, sites.LOYALFANS, "session_paths"))):
        d = r.session(f"own-{i}", swept(site, [ARMED, ln, STOPPED]), UNREAD)
        if accounts:
            store.keep_accounts(d, accounts)
        res = gate.audit(d, 100.0, site)
        ok = res.passed if want is None else len(res.failures) == 1 and want in res.failures[0]
        check(ok, f"audit own thread, {name}: {res.failures}", fails)

    me = LF_API + "/api/v1/auth/user/me"
    opened = [lf_sent("m1", me), lf_got("m1")]
    inbox = lf_inbox(lf_row(LF_FAN), lf_row(LF_STRANGER, True))
    r, g, code, res, out = lf_run([*opened, lf_sent("t1", own), lf_posted("i1"), lf_sent("t2", named),
                                   lf_posted("i2"), lf_posted("i3", json.dumps({"search_term": "x"}))],
                                  {"m1": lf_me(), "i1": inbox, "i2": inbox, "i3": lf_inbox()},
                                  {"sessions/s1/unread.jsonl": ""}, accounts=LF_ACCOUNTS)
    log = (g.sdir / "gate.jsonl").read_text()
    paths = [(x["path"], x["decision"]) for x in map(json.loads, log.splitlines()) if "/messages/with" in x.get("path", "")]
    obs = [{k: v for k, v in o.items() if k != "ts"} for o in gate.read_jsonl(g.sdir / "unread.jsonl")]
    check(res.failures == [] and paths == [(LF_THREAD + "{id}", "own_thread"), (LF_THREAD + "{username}", "own_thread")],
          f"a session with our own fan passes: {res.failures} {paths}", fails)
    check(obs == [{"groups": {LF_FAN: 0, LF_STRANGER: 1}, "dropped": 0, "partial": False, "more": False, "own_fan": True}] * 2 + [
                  {"groups": {}, "dropped": 0, "partial": True, "more": False}], f"the gate writes the inbox observations: {obs}", fails)
    check(not any(v in log + out for v in (LF_FAN, LF_FAN_SLUG)) and LF_STRANGER not in out,
          f"no chat uid is printed, our fan's is masked in the log: {out!r}", fails)
    check(stat.S_IMODE((g.sdir / "accounts.json").stat().st_mode) == 0o600, "the session's accounts file is 0600", fails)

    r, g, code, res, out = lf_run([*opened, lf_sent("t1", LF_API + LF_THREAD + LF_STRANGER), lf_sent("n1", LF_API + "/api/v1/x")],
                                  {"m1": lf_me()}, accounts=LF_ACCOUNTS)
    decided = [x["decision"] for x in gate.read_jsonl(g.sdir / "gate.jsonl") if x.get("path") and x.get("method")]
    check((g.sdir / "HALT").exists() and decided[-2:] == ["halted", "denied"] and LF_STRANGER not in out,
          f"a stranger's thread stops the session: {decided} {out!r}", fails)

    twin = lf_row(LF_STRANGER, slug=LF_FAN_SLUG)
    for name, rows, want in (("no inbox row yet", [], ["halted"]), ("no row of our fan", [lf_row(LF_STRANGER)], ["halted"]),
                            ("our fan's row and a stranger's with the handle", [lf_row(LF_FAN), twin], ["denied"]),
                            ("the handle on a stranger's row", [twin], ["denied"]),
                            ("the handle in capitals on a stranger's row", [lf_row(LF_STRANGER, slug=LF_FAN_SLUG.upper())], ["denied"]),
                            ("our fan under another handle", [lf_row(LF_FAN, slug="renamed")], ["denied"]),
                            ("our fan's own row", [lf_row(LF_FAN)], ["own_thread"])):
        r, g, code, res, out = lf_run([*opened, *([lf_posted("i1")] if rows else []), lf_sent("t2", named)],
                                      {"m1": lf_me(), "i1": lf_inbox(*rows)}, {"sessions/s1/unread.jsonl": ""}, accounts=LF_ACCOUNTS)
        decided = [x["decision"] for x in gate.read_jsonl(g.sdir / "gate.jsonl") if "/messages/with" in x.get("path", "")]
        check(decided == want and (g.sdir / "HALT").exists() == (want != ["own_thread"]) and LF_FAN_SLUG not in out,
              f"our fan's handle, {name}: {decided} {out!r}", fails)

    other = "uidOther_0123456789-abcdefghijklmnopqrstuvwxyz"
    for name, body, bad in (("the expected account", lf_me(), False), ("another creator", lf_me(uid=other), True),
                            ("the expected uid as a fan", lf_me("member"), True),
                            ("another, not approved", lf_me(status=0, uid=other), True)):
        r, g, code, res, out = lf_run([*opened, lf_sent("n1", LF_API + "/api/v1/x")], {"m1": body}, accounts=LF_ACCOUNTS)
        halted = (g.sdir / "HALT").exists()
        ids = store.read_json(g.sdir / "identities.json") or []
        check(halted == bad and bool(ids) != bad and res.passed != bad and other not in out and g.denying == bad,
              f"signed in as {name}: halted {halted}, {len(ids)} identities, {res.failures}, {out!r}", fails)

    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp).resolve() / "a.json"

        def load(d, mode=0o600, path=f):
            f.unlink(missing_ok=True)
            f.write_text(d if isinstance(d, str) else json.dumps(d))
            f.chmod(mode)
            return store.load_accounts(path)
        check(load(LF_ACCOUNTS) == (LF_ACCOUNTS, None), "a good accounts file loads", fails)
        expect, fan = LF_ACCOUNTS["expect"], LF_ACCOUNTS["own_fan"]
        check(load({"expect": expect})[1] is None and load({"expect": {**expect, "role": "fan"}})[1] is None,
              "own_fan is optional and a fan session loads", fails)
        for typed in ("typed", "a/b", None):
            got = load({**LF_ACCOUNTS, "own_profile": typed})
            check(got == (LF_ACCOUNTS, None), f"an old file's own_profile is dropped: {got}", fails)
        for name, d, kw in (
                ("readable by others", LF_ACCOUNTS, {"mode": 0o644}), ("not JSON", "{", {}), ("a list", [], {}),
                ("no expect", {"own_fan": fan}, {}), ("unknown key", {**LF_ACCOUNTS, "x": 1}, {}),
                ("bad role", {"expect": {**expect, "role": "model"}}, {}), ("empty uid", {"expect": {**expect, "uid": ""}}, {}),
                ("long uid", {"expect": {**expect, "uid": "a" * 129}}, {}), ("uid with a slash", {"expect": {**expect, "uid": "a/b"}}, {}),
                ("uid with a newline", {"expect": {**expect, "uid": LF_UID + "\n"}}, {}),
                ("own_fan null", {"expect": expect, "own_fan": None}, {}), ("no slug", {"expect": expect, "own_fan": {"uid": LF_FAN}}, {}),
                ("dotted slug", {"expect": expect, "own_fan": {**fan, "slug": ".."}}, {}),
                ("slug with a query", {"expect": expect, "own_fan": {**fan, "slug": "a?b"}}, {}),
                ("fan is the creator", {"expect": expect, "own_fan": {**fan, "uid": LF_UID}}, {}),
                ("a fan with an own fan", {"expect": {**expect, "role": "fan"}, "own_fan": fan}, {})):
            got, why = load(d, **kw)
            check(got is None and why and not any(v in why for v in (LF_UID, LF_FAN, LF_FAN_SLUG)), f"accounts {name}: {why!r}", fails)
        load(LF_ACCOUNTS)
        link = f.with_name("link.json")
        link.symlink_to(f)
        check(store.load_accounts(link)[0] is None and store.load_accounts(f.with_name("none"))[0] is None,
              "an accounts link or a missing file refuses", fails)
        repo = Path(tmp) / "repo"
        (repo / "sub").mkdir(parents=True)
        (repo / ".git").write_text("gitdir: x")
        inside = repo / "sub" / "a.json"
        inside.write_text(json.dumps(LF_ACCOUNTS))
        inside.chmod(0o600)
        check("git" in str(store.load_accounts(inside)[1]), "an accounts file inside a checkout refuses", fails)

        def run(site, *argv):
            err = io.StringIO()
            with patch.object(gate, "SITE", site), patch.object(gate, "browser_id", side_effect=ConnectionRefusedError), \
                    contextlib.redirect_stderr(err):
                rc = gate.main(["run", "--port", str(site.capture_port or 9241), "--root", tmp, *argv])
            return rc, err.getvalue()
        for site, argv, want in (
                (sites.LOYALFANS, (), "needs --accounts"), (sites.LOYALFANS, ("--fan-account-id", "5"), "process list"),
                (sites.LOYALFANS, ("--accounts", str(inside)), "git checkout"), (sites.LOYALFANS, ("--accounts", str(f)), "self-test"),
                (sites.PRIVACY, ("--accounts", str(f)), "strict site")):
            rc, said = run(site, *argv)
            check(rc != 0 and want in said, f"run {site.key} {argv[:1]}: {rc} {said!r}", fails)
    print("loyalfans own fan: one exact thread GET, the watchdog and audit agree, a wrong account stops the session")


def loyalfans_inbox_table(fails):
    a, b = "chatA", "chatB"
    for name, row, want in (
            ("read", lf_row(a), {a: 0}), ("unread", lf_row(a, True), {a: 1}),
            ("read flag alone false", {**lf_row(a), "read": False}, {a: 1}),
            ("seen_at alone null", lf_row(a, seen_at=None), {a: 1}),
            ("own last message the fan has not opened", lf_row(a, own=True, seen_at=None), {a: 0}),
            ("own last message, chat unread", {**lf_row(a, own=True), "read": False}, {a: 1}),
            ("no read flag", {k: v for k, v in lf_row(a).items() if k != "read"}, None),
            ("read as a number", {**lf_row(a), "read": 1}, None),
            ("no seen_at", {**lf_row(a), "last_message": {"own": False}}, None),
            ("seen_at as text", lf_row(a, seen_at="x"), None), ("no last message", {**lf_row(a), "last_message": None}, None),
            ("no partner", {**lf_row(a), "partner": None}, None), ("numeric uid", lf_row(5), None), ("empty uid", lf_row(""), None),
            ("uid with a slash", lf_row("a/b"), None), ("not a row", "x", None)):
        got = readers.loyalfans_inbox(lf_inbox(row), LF_WHOLE)
        check(got == {"groups": want or {}, "dropped": int(want is None), "partial": want is None, "more": False}, f"inbox row {name}: {got}", fails)
    got = readers.loyalfans_inbox(lf_inbox(lf_row(a, True), lf_row(a), lf_row(b)), LF_WHOLE)
    check(got == {"groups": {a: 1, b: 0}, "dropped": 1, "partial": True, "more": False}, f"a doubled chat keeps unread: {got}", fails)
    for name, body in (("no body", None), ("not a success", {**lf_inbox(lf_row(a)), "success": False}), ("no rows", {"success": True})):
        got = readers.loyalfans_inbox(body, LF_WHOLE)
        check(got == {"groups": {}, "dropped": 1, "partial": True, "more": False}, f"inbox {name}: {got}", fails)
    for sent, partial in ((LF_WHOLE, False), ("{}", False), (json.dumps({"limit": 5, "unread": False}), False), (None, True), ("x", True),
                          ("[]", True), *[(json.dumps({"limit": 20, k: "x"}), True) for k in
                                          ("search_term", "user_list_id", "user_uid", "page_token", "unread", "unseen", "without_reply", "new_filter")]):
        got = readers.loyalfans_inbox(lf_inbox(lf_row(a)), sent)["partial"]
        check(got == partial, f"inbox request {sent}: partial {got}", fails)
    for fixture, want in (("inbox", 0), ("inbox_unread", 1), ("inbox_more", 0)):
        body = json.loads((HERE.parent / "loyalfans" / "fixtures" / f"{fixture}_synthetic.json").read_text())
        got = readers.loyalfans_inbox(body, LF_WHOLE)
        check(list(got["groups"].values()) == [want] and got["dropped"] == 0 and got["more"] == (fixture == "inbox_more"), f"fixture {fixture}: {got}", fails)

    r = Root()
    whole, part = (lambda g: {"groups": g, "partial": False}), (lambda g: {"groups": g, "partial": True})
    for i, (name, obs, want) in enumerate((
            ("two whole", [whole({a: 1}), whole({a: 1})], None),
            ("a filtered answer without the chat between", [whole({a: 1}), part({}), whole({a: 1})], None),
            ("a filtered answer without the chat last", [whole({a: 1}), whole({a: 1}), part({})], None),
            ("a paged answer with another chat", [whole({a: 1}), whole({a: 1}), part({b: 1})], None),
            ("one whole, one filtered", [whole({a: 1}), part({a: 1})], "need at least 2"),
            ("two filtered", [part({a: 1}), part({a: 1})], "need at least 2"),
            ("a filtered answer shows the chat read", [whole({a: 1}), whole({a: 1}), part({a: 0})], "dropped in 1"),
            ("read, then unread again", [whole({a: 1}), part({a: 0}), whole({a: 1})], "dropped in 1"),
            ("an answer with an unreadable row", [whole({a: 1}), {"groups": {a: 1}, "partial": True, "dropped": 1}], "need at least 2"),
            ("the chat is gone from the last whole one", [whole({a: 1, b: 0}), whole({b: 0}), part({a: 1})], "missing"))):
        d = r.session(f"in-{i}", swept(sites.LOYALFANS, [ARMED, STOPPED]))
        (d / "unread.jsonl").write_text("".join(json.dumps({"ts": 10 + n, "dropped": 0, **o}) + "\n" for n, o in enumerate(obs)))
        res = gate.audit(d, 100.0, sites.LOYALFANS)
        check(res.passed if want is None else not res.passed and any(want in f for f in res.failures),
              f"audit inbox, {name}: {res.failures}", fails)
    paged = [{**whole({a: 1}), "more": True}] * 2, [whole({a: 1}), {**part({}), "dropped": 1, "more": True}, whole({a: 1})]
    for i, seen in enumerate(paged):
        d = r.session(f"in-more-{i}", swept(sites.LOYALFANS, [ARMED, STOPPED]))
        (d / "unread.jsonl").write_text("".join(json.dumps({"ts": n, "dropped": 0, **o}) + "\n" for n, o in enumerate(seen)))
        res = gate.audit(d, 100.0, sites.LOYALFANS)
        check(res.passed and any("more pages" in w for w in res.warnings), f"audit inbox, more pages {i}: {res.failures} {res.warnings}", fails)
    print("loyalfans inbox: 0/1 per chat, a filtered or paged answer proves no chat gone")


def loyalfans_session_table(fails):
    me = LF_API + "/api/v1/auth/user/me"
    opened = [lf_sent("m1", me), lf_got("m1")]
    r, g, code, res, out = lf_run(opened, {"m1": lf_me()})
    rows = gate.read_jsonl(g.sdir / "gate.jsonl")
    check(code == 0 and res.passed and [x.get("event") for x in rows[-2:]] == ["sweep", "stopped"]
          and rows[-2]["token_seen"] is True and rows[-2]["hits"] == rows[-2].get("pending") == 0
          and 0 < rows[-2].get("start", 0) <= rows[-2]["ts"], f"loyalfans clean stop: {code} {res.failures} {rows[-2:]}", fails)
    kept = {str(f.relative_to(r.root)): f.read_text() for f in r.root.rglob("*") if f.is_file()}
    leaks = [(n, v) for n, text in {**kept, "stdout": out}.items() for v in (LF_TOKEN, LF_PK, LF_SK) if v in text]
    check(not leaks, f"loyalfans gate writes and prints no token or adt value: {leaks}", fails)
    fan = lf_run(opened, {"m1": lf_me("member")})[4]
    said = [ln for ln in record.mask_text(gate.mask_text(out + fan)).splitlines() if "identity:" in ln]
    check(len(LF_UID) == 46 and said == [f"identity: {role}" for role in ("creator", "fan")]
          and LF_SLUG not in out and LF_NAME not in out, f"loyalfans identity line: {out!r}", fails)
    check([n for n, text in kept.items() if LF_SLUG in text or LF_NAME in text] == ["sessions/s1/identities.json"]
          and json.loads(kept["sessions/s1/identities.json"]) == [readers.loyalfans_identity(lf_me())],
          "loyalfans slug and name are kept only for the redactor", fails)

    other = lf_me(uid="uidOther_0123456789-abcdefghijklmnopqrstuvwxyz", slug="otherslug")
    again = [*opened, lf_sent("m2", me), lf_got("m2")]
    nav = json.dumps({"url": f"{LF_API}/?x={LF_TOKEN}", "ts": 0})
    slashed = json.dumps({"at": 0, "x": LF_SK}).replace("/", "\\/")
    odd = "lf/Tok+0123456789==abcdef"
    quoted = json.dumps({"final_url": f"{LF_API}/?next=%2Fx%3Ft%3D{urllib.parse.quote(odd, safe='')}"})
    meta = "pages/feed/state-menu.meta.json"
    for name, events, bodies, plant, want in (
            ("same identity twice", again, {"m1": lf_me(), "m2": lf_me()}, {}, ()),
            ("second creator", again, {"m1": lf_me(), "m2": other}, {}, ("2 different identities",)),
            ("both roles", again, {"m1": lf_me(), "m2": lf_me("member")}, {}, ("2 different identities",)),
            ("the old envelope", opened, {"m1": LF_OLD_ME}, {}, ("no proved identity",)),
            ("token in a session file", opened, {"m1": lf_me()}, {"sessions/s1/last_nav.json": nav}, ("last_nav.json",)),
            ("token in a page's final_url", opened, {"m1": lf_me()}, {meta: nav.replace('"url"', '"final_url"')}, (meta,)),
            ("encoded token in a page's final_url", [lf_sent("m1", me, f"Bearer {odd}"), lf_got("m1")], {"m1": lf_me()},
             {meta: quoted}, (meta,)),
            ("adt in a root file", opened, {"m1": lf_me()}, {"unsettled.jsonl": slashed + "\n"}, ("unsettled.jsonl",)),
            ("adt of an unapproved model", opened, {"m1": lf_me(status=0)}, {"unsettled.jsonl": slashed + "\n"},
             ("no proved identity", "unsettled.jsonl")),
            ("token in the raw capture", opened, {"m1": lf_me()}, {"pages/home.html": LF_TOKEN, "static/a/b.css": LF_TOKEN}, ()),
            ("a read still running", again, {"m1": lf_me(), "m2": HANG}, {}, ("1 gate task(s) still running",)),
            ("no token seen", [lf_sent("m1", me, None), lf_got("m1")], {"m1": lf_me()}, {}, ("never saw",)),
            ("empty bearer", [lf_sent("m1", me, "Bearer undefined"), lf_got("m1")], {"m1": lf_me()}, {}, ("never saw",)),
            ("token of another host", [lf_sent("x1", "https://example.com/x"), lf_got("m1")], {"m1": lf_me()}, {}, ("never saw",))):
        r, g, code, res, out = lf_run(events, bodies, plant)
        check(len(res.failures) == len(want) and all(w in f for w, f in zip(want, res.failures)),
              f"loyalfans session, {name}: {res.failures}", fails)
        log = (g.sdir / "gate.jsonl").read_text()
        check(not any(v in log + str(res.failures) for v in (LF_TOKEN, LF_PK, LF_SK, odd, "Ksynthetic")),
              f"loyalfans session, {name}: the hit row names no value: {log[-300:]}", fails)

    def audited(sid):
        out = io.StringIO()
        with patch.object(gate, "SITE", sites.LOYALFANS), contextlib.redirect_stdout(out):
            return gate.cmd_audit(type("A", (), {"session": sid})(), r.root), out.getvalue()
    r = lf_run(opened, {"m1": lf_me()}, {"assets.json": json.dumps([{"url": "u", "session": "s1", "ts": time.time()}])})[0]
    now = {"session": "s2", "ts": time.time()}
    shared = {"assets.json": [now], "skipped.json": [now], "unsettled.jsonl": {"session": "s2", "at": now["ts"]},
              "pages/home.meta.json": {"session": "s2", "saved_at": now["ts"]}, "selftest.json": {"ts": now["ts"]}}
    lf_run(opened, {"m1": lf_me()}, {f: json.dumps(row) for f, row in shared.items()}, r, "s2")
    got = [audited(sid) for sid in ("s1", "s1", "s2", "s1")]
    check([code for code, _ in got] == [0] * 4, f"loyalfans: a stopped session still passes after a later one: {got}", fails)
    for f, row in (*shared.items(), ("sessions/s1/last_nav.json", {"ts": now["ts"]})):
        if f == "selftest.json":
            continue
        keep = (r.root / f).read_text() if (r.root / f).exists() else "{}"
        (r.root / f).write_text(json.dumps(row).replace('"s2"', '"s1"'))
        code, said = audited("s1")
        check(code == 1 and "1 row(s) written after the secret sweep" in said, f"loyalfans: a late write to {f}: {said!r}", fails)
        (r.root / f).write_text(keep)
    check(audited("s1")[0] == 0, "loyalfans: the late writes undone, the session passes again", fails)

    r = Root()
    with patch.object(gate, "SITE", sites.LOYALFANS):
        g = gate.Gate(type("A", (), {"fan_account_id": None, "port": 9999})(), r.root, "s1", "b", LF_API)

        async def last():
            await asyncio.sleep(0.01)
            g.event("last")

        async def race():
            for _ in range(5):
                g.tasks = {asyncio.create_task(last())}
                await g.sweep()
        asyncio.run(race())
    rows = [x for x in gate.read_jsonl(g.sdir / "gate.jsonl") if x["event"] in ("last", "sweep")]
    pairs = [(a["ts"], b["start"]) for a, b in zip(rows[::2], rows[1::2])]
    check(len(pairs) == 5 and all(ts < start for ts, start in pairs), f"loyalfans: the last awaited row is before the scan: {pairs}", fails)

    r = Root()
    late = req("GET", "continued", ts=98.7, host=LF_HOST)
    for i, (name, lines, idents, want) in enumerate((
            ("swept", [ARMED, SWEPT, STOPPED], 1, None),
            ("no identity", [ARMED, SWEPT, STOPPED], 0, "no proved identity"),
            ("gate dead", [ARMED, STOPPED], 1, "0 secret sweep(s)"),
            ("two sweeps", [ARMED, SWEPT, SWEPT, STOPPED], 1, "2 secret sweep(s)"),
            ("gate row after the sweep", [ARMED, SWEPT, late, STOPPED], 1, "after the secret sweep"),
            ("watchdog row after the stop", [ARMED, SWEPT, STOPPED, {**late, "by": "watchdog"}], 1, "after the secret sweep"),
            ("watchdog row during the scan", [ARMED, {**late, "by": "watchdog"}, SWEPT, STOPPED], 1, "after the secret sweep"),
            ("row in the scan's first ms", [ARMED, {**late, "ts": 98.5004}, SWEPT, STOPPED], 1, "after the secret sweep"),
            ("row just before the scan", [ARMED, {**late, "ts": 98.499}, SWEPT, STOPPED], 1, None),
            *[(f"timestamp {ts!r}", [ARMED, {**late, "ts": ts}, SWEPT, STOPPED], 1, "after the secret sweep")
              for ts in ("1.0", None, [1], True, float("nan"))],
            ("hits missing", [ARMED, {k: v for k, v in SWEPT.items() if k != "hits"}, STOPPED], 1, "secret found"),
            ("pending missing", [ARMED, {k: v for k, v in SWEPT.items() if k != "pending"}, STOPPED], 1, "still running"))):
        res = gate.audit(r.session(f"lf-{i}", lines, UNREAD, idents=idents), 100.0, sites.LOYALFANS)
        ok = res.passed if want is None else len(res.failures) == 1 and want in res.failures[0]
        check(ok, f"loyalfans audit, {name}: {res.failures}", fails)

    r, out = Root(), io.StringIO()
    with patch.object(gate, "SITE", sites.LOYALFANS), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        g = gate.Gate(type("A", (), {"fan_account_id": None})(), r.root, "s1", "b", LF_API)
        g.conn, g.armed_at = LfConn({}), 1.0
        for url in (LF_SOCKET, LF_SOCKET.replace("wss:", "https:"), f"{LF_API}/x?token={LF_TOKEN}"):
            asyncio.run(g.paused("S", lf_sent("w", url)[1]))
        asyncio.run(g.ws_created("S", {"url": LF_SOCKET}))
        g.log_f.close()
        gate._refuse(f"tab on {LF_SOCKET}")
    text = out.getvalue() + "".join(f.read_text() for f in r.root.rglob("*") if f.is_file())
    check("interact.loyalfans.com" in text and "HALT" in text and LF_TOKEN not in text,
          f"loyalfans socket url logs masked: {text[-400:]}", fails)
    print("loyalfans: one identity a session, the log sweep, no token or adt value written or printed")


def pv_room(n, unread=0, fan_id=None):
    return {"roomId": f"aaaaaaaaaaaaaaaaaaaaaa{n:02d}", "unreadCount": unread, "isPinned": False,
            "lastMessage": {"seen": unread == 0, "senderId": 1, "files": []},
            "recipient": {"name": f"Fake Fan {n}", "profileName": f"00000000-0000-4000-8000-0000000000{n:02d}",
                          "id": fan_id or 20000000 + n, "isCreator": False}}


def pv_rooms_q(page, filt="all", online="false", sort="newest"):
    return f"page={page}&filter={filt}&sort={sort}&online={online}"


def pv_total(total):
    return {"summaryList": ["aaaaaaaaaaaaaaaaaaaaaa01"] * min(total, 1), "total": total}


def ledger(*steps):
    led = readers.RoomsLedger()
    obs = None
    for step in steps:
        obs = (led.stale() if step == "stale" else led.unread_total(pv_total(step), led.gen) if isinstance(step, int)
               else led.unread_total(step, led.gen) if isinstance(step, dict)
               else led.unread_total(pv_total(step[1]), led.gen - 1) if step[0] == "old" else led.page(*step))
    return obs


def _start(g, rid, url, method="GET"):
    async def go():
        g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
            "requestId": rid, "request": {"url": url, "method": method}, "resourceType": "XHR"}})
        await asyncio.gather(*list(g.tasks))
    asyncio.run(go())


def _fire(g, rid, url, status=200, method="GET", start=None):
    if "/unread-count" in url if start is None else start:
        _start(g, rid, url, method)

    async def go():
        g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
            "requestId": rid, "request": {"url": url, "method": method}, "resourceType": "XHR",
            "responseStatusCode": status,
            "responseHeaders": [{"name": "content-type", "value": "application/json"}]}})
        await asyncio.gather(*list(g.tasks))
    asyncio.run(go())


def privacy_readers_table(fails):
    check(readers.privacy_creator(PV_CONTEXT) == {"role": "creator", "username": "fakecreatr",
                                               "displayName": "Fake Nick", "accountId": ""},
          "privacy creator from /profile/users/me/context", fails)
    check(readers.privacy_creator({"nickname": "x"}) is None and readers.privacy_creator([]) is None,
          "privacy creator needs a profileName", fails)
    check(readers.privacy_wallet_id(PV_WALLET) == "10000001", "privacy creator id from walletcore userId", fails)
    check(readers.privacy_wallet_id({"userId": "10000001"}) is None and readers.privacy_wallet_id({"userId": True}) is None,
          "walletcore userId must be an int", fails)
    rooms = {"rooms": [pv_room(1), pv_room(2, 3, fan_id=PV_FAN_ID)]}
    check(readers.privacy_fan(rooms, str(PV_FAN_ID)) == {
        "role": "fan", "username": "00000000-0000-4000-8000-000000000002", "displayName": "Fake Fan 2",
        "accountId": str(PV_FAN_ID)}, "privacy fan from rooms[].recipient", fails)
    check(readers.privacy_fan(rooms, "999") is None and readers.privacy_fan(rooms, None) is None,
          "privacy fan: other or no fan id", fails)
    check(readers.rooms_rows(rooms) == ({"aaaaaaaaaaaaaaaaaaaaaa01": 0, "aaaaaaaaaaaaaaaaaaaaaa02": 3}, 0),
          "rooms_rows keys unread by roomId", fails)
    bad = {"rooms": [pv_room(1), {"roomId": "aaaaaaaaaaaaaaaaaaaaaa02"}, {**pv_room(3), "unreadCount": "0"},
                     {**pv_room(4), "unreadCount": -1}, {"unreadCount": 0}, "x", {**pv_room(5), "unreadCount": True}]}
    check(readers.rooms_rows(bad) == ({"aaaaaaaaaaaaaaaaaaaaaa01": 0}, 6), "rooms_rows drops malformed rows", fails)
    check(readers.rooms_rows({"rooms": {}}) is None and readers.rooms_rows(None) is None, "rooms_rows on a non-list", fails)

    one, two, solo = {"rooms": [pv_room(1), pv_room(2)]}, {"rooms": [pv_room(3)]}, {"rooms": [pv_room(1)]}
    zero, empty = {"rooms": []}, {"rooms": []}
    unread = {"rooms": [pv_room(1), pv_room(2, 4)]}
    rows = [
        ("pagination end seen", [(one, pv_rooms_q(1)), (two, pv_rooms_q(2)), (empty, pv_rooms_q(3)), 0], True, 0, 3),
        ("partial page: end never seen", [(one, pv_rooms_q(1)), (two, pv_rooms_q(2))], False, 0, 3),
        ("one page then end", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0], True, 0, 2),
        ("a gap before the empty page", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(3))], False, 0, 2),
        ("rows past the empty page", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), (two, pv_rooms_q(3))],
         False, 0, 3),
        ("no page 1 in the sweep", [(two, pv_rooms_q(2)), (empty, pv_rooms_q(3))], False, 0, 1),
        ("a filtered page does not advance", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2, "unread"))],
         False, 0, 2),
        ("online=true does not advance", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2, online="true"))],
         False, 0, 2),
        ("a repeated page key does not advance", [(one, pv_rooms_q(1)), (empty, "page=2&page=3&filter=all")],
         False, 0, 2),
        ("malformed row", [({"rooms": [pv_room(1), {"roomId": 5}]}, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0],
         True, 1, 1),
        ("malformed body", [(one, pv_rooms_q(1)), ({"error": "x"}, pv_rooms_q(2)), (empty, pv_rooms_q(3))],
         False, 1, 2),
        ("a new page 1 starts a new sweep", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), (one, pv_rooms_q(1))],
         False, 0, 2),
        ("a new page 1 clears dropped", [({"rooms": ["x"]}, pv_rooms_q(1)), (one, pv_rooms_q(1)),
                                         (empty, pv_rooms_q(2)), 0], True, 0, 2),
        ("nonzero unread, end seen", [(unread, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0], True, 0, 2),
        ("empty inbox", [(zero, pv_rooms_q(1)), 0], True, 0, 0),
        ("a zero page 1 then total 0 ends the list", [(one, pv_rooms_q(1)), 0], True, 0, 2),
        ("total 0 survives a new zero page 1", [(one, pv_rooms_q(1)), 0, (one, pv_rooms_q(1))], True, 0, 2),
        ("total 0 then page 1 under another sort", [(one, pv_rooms_q(1)), 0, (one, pv_rooms_q(1, sort="oldest"))],
         True, 0, 2),
        ("a positive total survives a new page 1", [3, (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False, 0, 2),
        ("a duplicate roomId in a page", [({"rooms": [pv_room(1, 1), pv_room(1)]}, pv_rooms_q(1)),
                                          (empty, pv_rooms_q(2)), 0], True, 1, 1),
        ("an empty page later returns rows", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), (two, pv_rooms_q(2))],
         False, 0, 3),
        ("a search on every page earns no credit",
         [(one, pv_rooms_q(1) + "&search=x"), (empty, pv_rooms_q(2) + "&search=x")], False, 0, 2),
        ("total 0 with no page 1", [0, (two, pv_rooms_q(2))], False, 0, 1),
        ("total 0 then a nonzero total", [(one, pv_rooms_q(1)), 0, 1], False, 0, 2),
        ("total above 0 while every listed chat reads 0", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 2],
         False, 0, 2),
        ("total above 0 with an unread chat listed", [(unread, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 4],
         False, 0, 2),
        ("zero sweep, total 2, then a malformed total", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 2,
                                                         {"error": "unauthorized"}], False, 1, 2),
        ("a malformed total after a clean sweep", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0, {"total": "0"}],
         False, 1, 2),
        ("a clean total clears a malformed one", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), {"error": "x"}, 0],
         True, 0, 2),
        ("a new page 1 clears a malformed total", [{"error": "x"}, (one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0],
         True, 0, 2),
        ("a later page under another sort earns no credit",
         [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2, sort="oldest"))], False, 0, 2),
        ("an extra query key on a later page earns no credit",
         [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2) + "&search=x")], False, 0, 2),
        ("a later page with no page 1 key earns no credit",
         [(two, pv_rooms_q(2)), (one, pv_rooms_q(1, sort="oldest")), (empty, pv_rooms_q(2))], False, 0, 2),
        ("a room on two pages", [({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1)), ({"rooms": [pv_room(1)]}, pv_rooms_q(2)),
                                 (empty, pv_rooms_q(3)), 0], True, 1, 1),
        ("a changed interior page restarts the sweep, rooms kept",
         [(one, pv_rooms_q(1)), (two, pv_rooms_q(2)), (empty, pv_rooms_q(3)), ({"rooms": [pv_room(4)]}, pv_rooms_q(2))],
         False, 0, 4),
        ("a filtered unread count beats the sweep's 0",
         [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), ({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1, filt="unread")), 0],
         True, 0, 2),
        ("an end page read before its interior page", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(3)), (two, pv_rooms_q(2))],
         False, 0, 3),
        ("a filtered room the sweep never listed", [(zero, pv_rooms_q(1)), (two, pv_rooms_q(1, filt="unread"))],
         False, 0, 1),
        ("a full sweep with no poll after it", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False, 0, 2),
        ("a poll before the sweep counts when the sweep raises nothing",
         [0, (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], True, 0, 2),
        ("pass B: total 0, a one-room page 1, no page 2", [0, (solo, pv_rooms_q(1))], True, 0, 1),
        ("pass B with a positive total", [1, (solo, pv_rooms_q(1))], False, 0, 1),
        ("pass B with total 0 but a listed room", [{"summaryList": [pv_room(1)["roomId"]], "total": 0},
                                                  (solo, pv_rooms_q(1))], False, 1, 1),
        ("pass B with an unread row", [0, ({"rooms": [pv_room(1, 2)]}, pv_rooms_q(1))], False, 0, 1),
        ("pass B with a stale between", [0, "stale", (solo, pv_rooms_q(1))], False, 0, 1),
        ("pass B with a poll started before a stale", [("old", 0), (solo, pv_rooms_q(1))], False, 0, 1),
        ("pass B then a positive total started before a stale", [0, (solo, pv_rooms_q(1)), ("old", 1)], False, 0, 1),
        ("a fresh poll after one started before a stale", [("old", 0), (solo, pv_rooms_q(1)), 0], True, 0, 1),
        ("pass B with a malformed row", [0, ({"rooms": [pv_room(1), "x"]}, pv_rooms_q(1))], False, 1, 1),
        ("pass B with a malformed body", [0, ({"error": "x"}, pv_rooms_q(1))], False, 1, 0),
        ("pass B then a page 2 with an unread row", [0, (solo, pv_rooms_q(1)), ({"rooms": [pv_room(2, 1)]}, pv_rooms_q(2))],
         False, 0, 2),
        ("pass B then a later positive total", [0, (solo, pv_rooms_q(1)), 1], False, 0, 1),
        ("pass B then a malformed later page", [0, (solo, pv_rooms_q(1)), ({"error": "x"}, pv_rooms_q(2))], False, 1, 1),
        ("pass B then a filtered room the sweep never listed",
         [0, (solo, pv_rooms_q(1)), (two, pv_rooms_q(1, filt="unread"))], False, 0, 2),
        ("an unread page 1 then total 0", [(unread, pv_rooms_q(1)), 0], False, 0, 2),
        ("a malformed row on page 1 then total 0", [({"rooms": [pv_room(1), "x"]}, pv_rooms_q(1)), 0], False, 1, 1),
        ("pass B, then the empty page 2", [0, (solo, pv_rooms_q(1)), (empty, pv_rooms_q(2))], True, 0, 1),
        ("an early poll, then a stale mid-sweep", [0, (one, pv_rooms_q(1)), "stale", (empty, pv_rooms_q(2))],
         False, 0, 2),
        ("an early poll, then a stale before page 1", [0, "stale", (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))],
         False, 0, 2),
        ("an early poll, then a positive total mid-sweep", [0, (one, pv_rooms_q(1)), 1, (empty, pv_rooms_q(2))],
         False, 0, 2),
        ("an early poll, then an unread row in the sweep", [0, (unread, pv_rooms_q(1)), (empty, pv_rooms_q(2))],
         False, 0, 2),
        ("an early poll, then an unread row on a filtered page",
         [0, (one, pv_rooms_q(1)), ({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1, filt="unread")), (empty, pv_rooms_q(2))],
         False, 0, 2),
        ("an early poll, an unread row, then a page 1 at zero",
         [0, (unread, pv_rooms_q(1)), (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False, 0, 2),
        ("an early poll, then a malformed body, a new clean sweep",
         [0, ({"error": "x"}, pv_rooms_q(1)), (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False, 0, 2),
        ("an early poll, then a malformed row, a new clean sweep",
         [0, ({"rooms": [pv_room(1), "x"]}, pv_rooms_q(1)), (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False, 0, 2),
        ("an early poll, then a shifted interior page, a new clean sweep",
         [0, (one, pv_rooms_q(1)), (two, pv_rooms_q(2)), ({"rooms": [pv_room(4)]}, pv_rooms_q(2)),
          (one, pv_rooms_q(1)), (two, pv_rooms_q(2)), (empty, pv_rooms_q(3))], False, 0, 3),
        ("an early poll, an unread row, a clean sweep and a fresh poll",
         [0, (unread, pv_rooms_q(1)), (one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0], True, 0, 2),
        ("a revisited page keeps its higher count",
         [(one, pv_rooms_q(1)), ({"rooms": [pv_room(3, 2)]}, pv_rooms_q(2)), (empty, pv_rooms_q(3)),
          ({"rooms": [pv_room(3)]}, pv_rooms_q(2)), 0], True, 0, 3),
        ("a new empty page 1 forgets the old sweep", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), (zero, pv_rooms_q(1)), 0],
         True, 0, 0),
        ("pass B then page 1 lists another room", [0, (solo, pv_rooms_q(1)), ({"rooms": [pv_room(5)]}, pv_rooms_q(1))],
         False, 0, 1),
    ]
    for label, steps, complete, dropped, n in rows:
        obs = ledger(*steps)
        check((obs["complete"], obs["dropped"], len(obs["groups"])) == (complete, dropped, n),
              f"ledger {label}: {obs}", fails)
    obs = ledger(({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1)), ({"rooms": [pv_room(1)]}, pv_rooms_q(2)))
    check(obs["groups"] == {pv_room(1)["roomId"]: 1}, f"a later 0 never hides an unread room: {obs}", fails)
    obs = ledger(({"rooms": [pv_room(1, 2)]}, pv_rooms_q(1, filt="unread")), ({"rooms": [pv_room(1)]}, "search=x"))
    check(obs["groups"] == {pv_room(1)["roomId"]: 2}, f"a later filtered 0 never hides an unread room: {obs}", fails)
    led = readers.RoomsLedger()
    led.page(one, pv_rooms_q(1))
    for body in ({"summaryList": ["aaaaaaaaaaaaaaaaaaaaaa01"], "total": 0}, {"summaryList": [], "total": 1},
                 {"summaryList": [], "total": -1}, {"total": 0}, {"summaryList": [], "total": "0"}):
        check(led.unread_total(body, led.gen)["complete"] is False, f"no total proof from {body}", fails)
    for body in ({"summaryList": [], "total": 1}, {"total": 0}, {"error": "x"}):
        led = readers.RoomsLedger()
        led.page(solo, pv_rooms_q(1))
        started = led.gen
        led.unread_total(body, led.gen)
        check(led.unread_total(pv_total(0), started)["complete"] is False,
              f"a zero poll started before a malformed total {body} gives no proof", fails)

    with patch.object(gate, "SITE", sites.PRIVACY):
        for label, steps, allowed in (
                ("all zero, end seen", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 0], True),
                ("a zero page 1 then total 0", [(one, pv_rooms_q(1)), 0], True),
                ("a positive total, then an all-zero sweep", [2, (one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False),
                ("a duplicate roomId", [({"rooms": [pv_room(1, 1), pv_room(1)]}, pv_rooms_q(1)),
                                        (empty, pv_rooms_q(2))], False),
                ("an empty page later returns rows", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)),
                                                      (two, pv_rooms_q(2))], False),
                ("zero sweep, total 2, malformed total", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), 2,
                                                          {"error": "unauthorized"}], False),
                ("total 0 then a re-sorted page 1", [(one, pv_rooms_q(1)), 0, (one, pv_rooms_q(1, sort="oldest"))],
                 True),
                ("sort changed at page 2", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2, sort="oldest"))], False),
                ("partial page", [(one, pv_rooms_q(1))], False),
                ("malformed row", [({"rooms": [pv_room(1), "x"]}, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False),
                ("nonzero unread", [(unread, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False),
                ("empty inbox", [(zero, pv_rooms_q(1)), 0], False),
                ("a room on two pages", [({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1)),
                                         ({"rooms": [pv_room(1)]}, pv_rooms_q(2)), (empty, pv_rooms_q(3))], False),
                ("a changed interior page", [(one, pv_rooms_q(1)), (two, pv_rooms_q(2)), (empty, pv_rooms_q(3)),
                                             ({"rooms": [pv_room(4)]}, pv_rooms_q(2))], False),
                ("a filtered unread count after the sweep",
                 [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)), ({"rooms": [pv_room(1, 1)]}, pv_rooms_q(1, filt="unread"))],
                 False),
                ("an end page read before its interior page",
                 [(one, pv_rooms_q(1)), (empty, pv_rooms_q(3)), (two, pv_rooms_q(2))], False),
                ("an unread room shifts up a page", [(one, pv_rooms_q(1)), ({"rooms": [pv_room(3, 2), pv_room(4)]},
                                                                            pv_rooms_q(2)), (empty, pv_rooms_q(3)),
                                                     ({"rooms": [pv_room(4)]}, pv_rooms_q(2)), (empty, pv_rooms_q(3))],
                 False),
                ("a filtered room after an empty inbox", [(zero, pv_rooms_q(1)), (two, pv_rooms_q(1, filt="unread"))],
                 False),
                ("a full sweep with no poll after it", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False),
                ("a room shifted off the sweep, poll says unread", [(one, pv_rooms_q(1)), (two, pv_rooms_q(2)),
                                                                    (empty, pv_rooms_q(3)), 2], False),
                ("a stale zero on a revisited page",
                 [(one, pv_rooms_q(1)), ({"rooms": [pv_room(3, 2)]}, pv_rooms_q(2)), (empty, pv_rooms_q(3)),
                  ({"rooms": [pv_room(3)]}, pv_rooms_q(2)), 0], False),
                ("an empty inbox after a clean sweep", [(one, pv_rooms_q(1)), (empty, pv_rooms_q(2)),
                                                        (zero, pv_rooms_q(1)), 0], False),
                ("pass B: total 0 then a one-room page 1", [0, (solo, pv_rooms_q(1))], True),
                ("pass B with a positive total", [1, (solo, pv_rooms_q(1))], False),
                ("pass B with an unread row", [0, ({"rooms": [pv_room(1, 2)]}, pv_rooms_q(1))], False),
                ("pass B with a stale between", [0, "stale", (solo, pv_rooms_q(1))], False),
                ("pass B then a page 2 with an unread row",
                 [0, (solo, pv_rooms_q(1)), ({"rooms": [pv_room(2, 1)]}, pv_rooms_q(2))], False),
                ("an early zero poll, all-zero sweep, end seen", [0, (solo, pv_rooms_q(1)), (empty, pv_rooms_q(2))],
                 True),
                ("an early zero poll, a stale mid-sweep",
                 [0, (solo, pv_rooms_q(1)), "stale", (empty, pv_rooms_q(2))], False),
                ("an early zero poll, an unread row", [0, (unread, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False),
                ("an early zero poll, a malformed row",
                 [0, ({"rooms": [pv_room(1), "x"]}, pv_rooms_q(1)), (empty, pv_rooms_q(2))], False)):
            r = drive.click_refusal("tclick", "https://privacy.com.br/chat", [ledger(*steps)])
            check((r is None) is allowed, f"click fence on ledger {label}: {r!r}", fails)

    fansly_patterns = [{"urlPattern": f"{API}{p}", "requestStage": "Response"}
                       for p in ("/api/v1/account/me*", "/api/v1/account?ids=*", "/api/v1/messaging/groups*")]
    with tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": "5"})(), Path(tmp), "s1", "b", API)
        check(g.patterns[1:] == fansly_patterns, f"Fansly response patterns unchanged: {g.patterns}", fails)
        g.conn = DispatchConn({
            "r1": {"success": True, "response": {"data": [{"groupId": "g1", "unreadCount": 0}]}},
            "r2": {"success": True, "response": {"account": {"id": "1", "username": "u", "displayName": "D"}}},
            "r3": {"success": True, "response": [{"id": "5", "username": "f", "displayName": "F"}]}})
        _fire(g, "r1", f"{API}/api/v1/messaging/groups?limit=50")
        _fire(g, "r2", f"{API}/api/v1/account/me")
        _fire(g, "r3", f"{API}/api/v1/account?ids=5")
        _fire(g, "r4", f"{API}/chat/rooms?{pv_rooms_q(1)}")
        g.log_f.close()
        check(gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["groups"] == {"g1": 0}
              and [i["role"] for i in gate.read_json(g.sdir / "identities.json")] == ["creator", "fan"]
              and (g.sdir / "account-me.shape.json").exists()
              and ("Fetch.getResponseBody", "r4") not in g.conn.sent,
              f"Fansly paused responses dispatch to its readers, a privacy path to none: {g.conn.sent}", fails)

    pv = sites.PRIVACY.api_origin
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        want = ["/profile/users/me/context*", "/walletcore/accounts/me*", "/chat/rooms*"]
        check(g.patterns[1:] == [{"urlPattern": pv + p, "requestStage": "Response"} for p in want],
              f"privacy response patterns come from its reader table: {g.patterns}", fails)
        check(all(any(fnmatch.fnmatchcase(pv + path, pv + p) for p in want) for path, _, _ in readers.PRIVACY_READERS),
              "every privacy reader path is under a response pattern", fails)
        g.conn = DispatchConn({"c": PV_CONTEXT, "w": PV_WALLET, "p1": {"rooms": [pv_room(1), pv_room(2, 0, PV_FAN_ID)]},
                               "p2": {"rooms": []}, "t": pv_total(0), "m": [{"x": 1}], "wb": {"error": "x"}, "nj": "<html>",
                               "f": {"success": True, "response": {"data": [{"groupId": "g", "unreadCount": 0}]}}})

        def ids():
            return gate.read_json(g.sdir / "identities.json") or []

        def unread():
            return gate.read_jsonl(g.sdir / "unread.jsonl")
        _fire(g, "c", f"{pv}/profile/users/me/context")
        check(ids() == [{"role": "creator", "username": "fakecreatr", "displayName": "Fake Nick", "accountId": ""}],
              f"context response dispatches to the creator reader: {ids()}", fails)
        _fire(g, "w", f"{pv}/walletcore/accounts/me")
        check(ids()[0]["accountId"] == "10000001", f"wallet response fills the creator id: {ids()}", fails)
        _fire(g, "wb", f"{pv}/walletcore/accounts/me")
        check(g.creator_id == "10000001" and ids()[0]["accountId"] == "10000001",
              f"a malformed wallet body keeps the creator id: {ids()}", fails)
        _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        check(len(unread()) == 1 and unread()[0]["complete"] is False and unread()[0]["dropped"] == 0
              and len(unread()[0]["groups"]) == 2 and [i["role"] for i in ids()] == ["creator", "fan"]
              and ids()[1]["accountId"] == str(PV_FAN_ID),
              f"rooms page 1 dispatches to the unread and fan readers: {unread()} {ids()}", fails)
        _fire(g, "p2", f"{pv}/chat/rooms?{pv_rooms_q(2)}")
        check(len(unread()) == 2 and unread()[-1]["complete"] is False, f"empty page 2 waits for a poll: {unread()}", fails)
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        check(len(unread()) == 3 and unread()[-1]["complete"] is True,
              f"unread-count dispatches: {unread()}", fails)
        _fire(g, "nj", f"{pv}/chat/rooms/unread-count")
        check(len(unread()) == 5 and unread()[-2]["complete"] is False and unread()[-1]["dropped"] == 1, f"a non-JSON unread-count is dropped: {unread()}", fails)
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        check(len(unread()) == 6 and unread()[-1]["complete"] is True and unread()[-1]["dropped"] == 0,
              f"a clean unread-count clears the non-JSON one: {unread()}", fails)
        before = list(g.conn.sent)
        for rid, path in (("m", "/chat/messages?roomId=aaaaaaaaaaaaaaaaaaaaaa01"), ("f", "/api/v1/messaging/groups"),
                          ("m", "/chat/rooms/amount-spent?roomIds=x"), ("m", "/chat/roomsx")):
            _fire(g, rid, pv + path)
        new = g.conn.sent[len(before):]
        g.log_f.close()
        check(all(m == "Fetch.continueRequest" for m, _ in new) and len(new) == 4 and len(unread()) == 6,
              f"unknown paths dispatch to no reader: {new}", fails)
        check(g.counts["groups_observations"] == 6, f"observation count: {g.counts}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)

        class SlowPoll(DispatchConn):
            async def send(self, method, params=None, session_id=None, timeout=10.0):
                if method == "Fetch.getResponseBody" and (params or {}).get("requestId") == "t":
                    await asyncio.sleep(0.05)
                return await super().send(method, params, session_id, timeout)
        g.conn = SlowPoll({"t": pv_total(0), "p1": {"rooms": [pv_room(1)]}, "p2": {"rooms": []}})

        async def burst():
            g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
                "requestId": "t", "request": {"url": pv + "/chat/rooms/unread-count", "method": "GET"},
                "resourceType": "XHR"}})
            for rid, path in (("t", "/chat/rooms/unread-count"), ("p1", f"/chat/rooms?{pv_rooms_q(1)}"),
                              ("p2", f"/chat/rooms?{pv_rooms_q(2)}")):
                g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
                    "requestId": rid, "request": {"url": pv + path, "method": "GET"}, "resourceType": "XHR",
                    "responseStatusCode": 200, "responseHeaders": [{"name": "content-type", "value": "application/json"}]}})
            await asyncio.gather(*list(g.tasks))
        asyncio.run(burst())
        g.log_f.close()
        last = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
        check(last["complete"] is True and last["dropped"] == 0,
              f"a poll paused before page 1 but parsed after it counts once the all-zero sweep ends: {last}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)

        class Slow(DispatchConn):
            async def send(self, method, params=None, session_id=None, timeout=10.0):
                if method == "Fetch.getResponseBody" and (params or {}).get("requestId") in ("p1", "t2"):
                    await asyncio.sleep(0.05)
                return await super().send(method, params, session_id, timeout)
        g.conn = Slow({"p1": {"rooms": [pv_room(1)]}, "p2": {"rooms": []}, "t": pv_total(0),
                       "fx": {"rooms": [pv_room(1, 1)]}, "t2": pv_total(1)})

        def pause(rid, path):
            g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
                "requestId": rid, "request": {"url": pv + path, "method": "GET"}, "resourceType": "XHR",
                "responseStatusCode": 200, "responseHeaders": [{"name": "content-type", "value": "application/json"}]}})

        async def late_page_1():
            for rid, path in (("p1", f"/chat/rooms?{pv_rooms_q(1)}"), ("p2", f"/chat/rooms?{pv_rooms_q(2)}"),
                              ("t", "/chat/rooms/unread-count"), ("fx", "/chat/rooms?filter=unread&page=1")):
                pause(rid, path)
            await asyncio.gather(*list(g.tasks))
            done = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
            pause("t2", "/chat/rooms/unread-count")
            now = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
            await asyncio.sleep(0.01)
            return done, now, gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
        done, now, mid = asyncio.run(late_page_1())
        g.log_f.close()
        check(done["groups"].get(pv_room(1)["roomId"]) == 1,
              f"a page 1 body decoded late never erases newer unread evidence: {done}", fails)
        check(now["complete"] is False and mid["complete"] is False and not g.claims,
              f"the fence shuts the moment a rooms or poll response is paused: {now} {mid}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        g.conn = DispatchConn({"p1": {"rooms": []}, "t": pv_total(0)})
        _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        opened = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"]
        g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
        one = len(gate.read_jsonl(g.sdir / "unread.jsonl"))
        g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
        after = gate.read_jsonl(g.sdir / "unread.jsonl")
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        check(opened is True and after[-1]["complete"] is False and len(after) == one
              and gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is True,
              f"a received socket frame shuts the fence once until the next poll: {after}", fails)
        async def frame_mid_poll():
            class Slow(DispatchConn):
                async def send(self, method, params=None, session_id=None, timeout=10.0):
                    if method == "Fetch.getResponseBody":
                        await asyncio.sleep(0.05)
                    return await super().send(method, params, session_id, timeout)
            g.conn = Slow({"p1": {"rooms": []}, "t": pv_total(0)})
            for rid, path in (("p1", f"/chat/rooms?{pv_rooms_q(1)}"), ("t", "/chat/rooms/unread-count")):
                g.on_event({"method": "Fetch.requestPaused", "sessionId": "S", "params": {
                    "requestId": rid, "request": {"url": pv + path, "method": "GET"}, "resourceType": "XHR",
                    "responseStatusCode": 200, "responseHeaders": [{"name": "content-type", "value": "application/json"}]}})
            g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
            await asyncio.gather(*list(g.tasks))
        n0 = len(gate.read_jsonl(g.sdir / "unread.jsonl"))
        asyncio.run(frame_mid_poll())
        tail = gate.read_jsonl(g.sdir / "unread.jsonl")[n0:]
        check(tail and all(o["complete"] is False for o in tail) and g.rooms.pending == 0 and not g.ready,
              f"a socket frame during an in-flight poll keeps the fence shut after it drains: {tail}", fails)
        g.conn = DispatchConn({"p1": {"rooms": []}, "t": pv_total(0)})
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        _fire(g, "t", f"{pv}/chat/rooms/unread-count", status=500)
        last = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
        check(last["dropped"] == 1,
              f"a zero unread-count body on HTTP 500 is dropped, not a poll: {last}", fails)
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        g.claim(g.reader_at(f"{pv}/walletcore/accounts/me", "GET"))
        g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
        check(gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is False,
              "a socket frame queued behind an unread non-fence body shuts the fence at once", fails)
        g.ready[g.drained + 1] = (lambda *a: None, None, "", -1)
        g.drain()
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        with patch.object(g.rooms, "page", side_effect=RuntimeError("boom")):
            _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        g.log_f.close()
        check(g.drained == g.arrivals and not g.ready and g.rooms.pending == 0
              and gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["dropped"] == 1
              and any(e.get("event") == "reader_failed" for e in gate.read_jsonl(g.sdir / "gate.jsonl")),
              f"a raising fence reader counts as dropped and never stalls the queue: {g.ready}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        g.conn = DispatchConn({"t": pv_total(0), "p1": {"rooms": [pv_room(1)]}})
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        with patch.object(g.rooms, "page", side_effect=RuntimeError("boom")):
            _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        shut = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        g.log_f.close()
        check(shut["complete"] is False and gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is True,
              f"a raising page 1 reader needs a fresh poll after the next clean page: {shut}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        g.conn = DispatchConn({"t": '{"total": 0, "summaryList": [], "x": NaN}', "p1": {"rooms": [pv_room(1)]}})
        _fire(g, "t", f"{pv}/chat/rooms/unread-count")
        _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
        g.log_f.close()
        check(gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is False,
              "a poll body with NaN is not JSON and proves nothing", fails)
    for label, between in (("a socket frame before page 1", 0), ("a socket frame between the pages", 1)):
        with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
            g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
            g.conn = DispatchConn({"o": "", "t": pv_total(0), "p1": {"rooms": [pv_room(1)]}, "p2": {"rooms": []}})
            _fire(g, "o", f"{pv}/chat/rooms?{pv_rooms_q(1)}", status=204, method="OPTIONS")
            _fire(g, "o", f"{pv}/chat/rooms/unread-count", status=204, method="OPTIONS")
            check(("Fetch.getResponseBody", "o") not in g.conn.sent and not gate.read_jsonl(g.sdir / "unread.jsonl")
                  and g.rooms.pending == 0 and g.arrivals == 0,
                  f"a preflight OPTIONS response never reaches a reader: {g.conn.sent}", fails)
            _fire(g, "t", f"{pv}/chat/rooms/unread-count")
            if between == 0:
                g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
            _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
            passb = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
            if between == 1:
                g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
            _fire(g, "p2", f"{pv}/chat/rooms?{pv_rooms_q(2)}")
            last = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
            check(passb["complete"] is (between == 1) and passb["dropped"] == 0,
                  f"pass B order (OPTIONS, total 0, one-room page 1) opens unless {label}: {passb}", fails)
            check(last["complete"] is False and last["dropped"] == 0,
                  f"pass B order then page 2 with {label} stays shut: {last}", fails)
            _fire(g, "t", f"{pv}/chat/rooms/unread-count")
            g.log_f.close()
            check(gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is True,
                  f"{label}: a fresh poll reopens: {gate.read_jsonl(g.sdir / 'unread.jsonl')[-1]}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        g.conn = DispatchConn({"o": "", "t": pv_total(0), "p1": {"rooms": [pv_room(1)]}, "p2": {"rooms": []}})
        for rid, path, method, status in (("o", f"/chat/rooms?{pv_rooms_q(1)}", "OPTIONS", 200),
                                          ("o", "/chat/rooms/unread-count", "OPTIONS", 200),
                                          ("t", "/chat/rooms/unread-count", "GET", 200),
                                          ("p1", f"/chat/rooms?{pv_rooms_q(1)}", "GET", 200),
                                          ("o", f"/chat/rooms?{pv_rooms_q(2)}", "OPTIONS", 200),
                                          ("p2", f"/chat/rooms?{pv_rooms_q(2)}", "GET", 200)):
            _fire(g, rid, pv + path, status=status, method=method)
        g.log_f.close()
        last = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
        check(last["complete"] is True and last["dropped"] == 0 and ("Fetch.getResponseBody", "o") not in g.conn.sent,
              f"privacy-creator-actions-20261202/http.jsonl lines 251-266 order (preflights, total 0, page 1, empty page 2) "
              f"opens with no later poll: {last}", fails)
    for label, steps, want in (
            ("a socket frame between the poll's start and its zero response", ["start", "frame", "resp", "p1"], False),
            ("a poll started after a socket frame", ["frame", "start", "resp", "p1"], True),
            ("a zero response whose request start was never seen", ["resp", "p1"], False),
            ("a zero total from a filtered unread-count", ["variant", "p1"], False),
            ("a positive filtered unread-count after an open fence", ["start", "resp", "p1", "variant1"], False),
            ("an unread page 1 between the poll's start and its zero response", ["start", "pu", "resp", "p1"], False),
            ("a malformed page 1 between the poll's start and its zero response", ["start", "pb", "resp", "p1"], False),
            ("two polls in flight answering positive then zero", ["starta", "startb", "respb", "respa", "p1"], False),
            ("a frame queued behind a pending body with the poll's start in between",
             ["hold", "frame", "start", "resp", "release", "p1"], False)):
        with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
            g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
            g.conn = DispatchConn({"t": pv_total(0), "a": pv_total(0), "b": pv_total(1), "v": pv_total(0),
                                   "v1": pv_total(1), "p1": {"rooms": [pv_room(1)]},
                                   "pu": {"rooms": [pv_room(1), pv_room(2, 4)]}, "pb": {"rooms": "x"}})
            held = None
            for step in steps:
                if step.startswith("start"):
                    _start(g, step[5:] or "t", f"{pv}/chat/rooms/unread-count")
                elif step == "frame":
                    g.on_event({"method": "Network.webSocketFrameReceived", "sessionId": "S", "params": {}})
                elif step.startswith("resp"):
                    _fire(g, step[4:] or "t", f"{pv}/chat/rooms/unread-count", start=False)
                elif step.startswith("variant"):
                    _fire(g, "v" + step[7:], f"{pv}/chat/rooms/unread-count?filter=online")
                elif step == "hold":
                    held = g.claim(g.reader_at(f"{pv}/walletcore/accounts/me", "GET"))
                elif step == "release":
                    g.ready[held] = (lambda *a: None, None, "", -1)
                    g.drain()
                else:
                    _fire(g, step, f"{pv}/chat/rooms?{pv_rooms_q(1)}")
            last = gate.read_jsonl(g.sdir / "unread.jsonl")[-1]
            _fire(g, "p1", f"{pv}/chat/rooms?{pv_rooms_q(1)}")
            _fire(g, "t", f"{pv}/chat/rooms/unread-count")
            g.log_f.close()
            check(last["complete"] is want and last["dropped"] == 0
                  and gate.read_jsonl(g.sdir / "unread.jsonl")[-1]["complete"] is True,
                  f"poll generation: {label} -> {want}, a fresh poll reopens: {last}", fails)
    with patch.object(gate, "SITE", sites.PRIVACY), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": str(PV_FAN_ID)})(), Path(tmp), "s1", "b", pv)
        g.conn = DispatchConn({})
        _start(g, "x", "https://elsewhere.example/chat/rooms/unread-count")
        g.halted = True
        _start(g, "h", f"{pv}/chat/rooms/unread-count")
        g.log_f.close()
        check(g.poll_starts == {}, f"no poll start kept for another origin or a request not continued: {g.poll_starts}",
              fails)
    led = readers.RoomsLedger()
    led.page({"rooms": [pv_room(1)]}, pv_rooms_q(1))
    led.unread_total(pv_total(0), led.gen)
    led.stale()
    check(led.page({"rooms": []}, pv_rooms_q(2))["complete"] is False
          and led.unread_total(pv_total(0), led.gen)["complete"] is True,
          f"a stale between a mid-sweep poll and the sweep end needs a fresh poll: {led.obs()}", fails)
    fansly = readers.response_patterns("fansly")
    check(set(readers.READERS) == set(sites.SITES)
          and all(readers.response_patterns(k) == fansly for k in ("fanvue", "mym"))
          and readers.response_patterns("nosuchsite") == [] and readers.reader_for("nosuchsite", "/chat/rooms") is None
          and readers.reader_for("mym", "/api/v1/messaging/groups") is readers._fansly_groups,
          "every site names its readers; fanvue/mym keep Fansly's; an unknown site gets none", fails)
    with patch.object(gate, "SITE", type("S", (), {"key": "nosuchsite"})()), tempfile.TemporaryDirectory() as tmp:
        g = gate.Gate(type("A", (), {"fan_account_id": None})(), Path(tmp), "s1", "b", API)
        g.log_f.close()
        check(g.patterns[1:] == [], f"unknown site: no response patterns: {g.patterns}", fails)
    print("readers: per-site table, privacy identity/unread parsers, fake Fetch.requestPaused dispatch, complete rule")


def cli_table(fails):
    py = sys.executable
    g = str(HERE / "capture" / "gate.py")
    with tempfile.TemporaryDirectory() as root:
        for sub in ("run", "watch", "selftest", "blank", "stop"):
            p = subprocess.run([py, g, sub, "--port", "9222", "--root", root],
                               capture_output=True, text=True, timeout=30)
            check(p.returncode != 0 and "9222" in (p.stdout + p.stderr),
                  f"{sub} --port 9222 refused: rc={p.returncode} {p.stderr[-200:]}", fails)
        with patch.object(gate, "SITE", sites.SITES["fanvue"]), \
                patch.object(gate, "cmd_run", return_value=0) as run, \
                patch.object(watch, "watch", return_value=0) as watch_cmd, \
                patch("selftest.selftest", return_value=0) as selftest_cmd, \
                patch.object(gate, "_blank", return_value=(0, [])) as blank_cmd, \
                patch.object(gate, "do_stop", return_value=(None, 0, [])) as stop_cmd:
            for sub, handler in (("run", run), ("watch", watch_cmd), ("selftest", selftest_cmd),
                                 ("blank", blank_cmd), ("stop", stop_cmd)):
                with contextlib.redirect_stderr(io.StringIO()) as stderr:
                    rc = gate.main([sub, "--port", "9231", "--root", root])
                check(rc != 0 and "reserved for fansly" in stderr.getvalue() and not handler.called,
                      f"{sub} refuses Fansly's port before dispatch", fails)
        with patch.object(gate, "browser_id", side_effect=ConnectionRefusedError), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            rc = gate.main(["run", "--port", "9241", "--root", root])
        check(rc != 0 and "self-test" in stderr.getvalue(),
              f"run on a fresh root refuses naming the self-test: rc={rc} {stderr.getvalue()}", fails)
        check(not (Path(root) / "ports").exists(), "refused run wrote no ports file", fails)
    print("cli: 9222 refused everywhere; run needs the self-test")

REQUIRED = {
    "routes": [
        "/home", "/{username}", "/{username}/media", "/{username}/media/pictures", "/{username}/followers",
        "/{username}/following", "/post/{postId}", "/messages", "/messages/{groupId}", "/creator/chat",
        "/notifications", "/creator", "/creator/vault", "/creator/vault/{albumId}",
        "/creator/stats/overview", "/creator/stats/content", "/creator/stats/audience",
        "/creator/stats/earnings", "/creator/stats/streams", "/creator/wallet/payouts",
        "/creator/wallet/history", "/creator/payout/documentation", "/creator/plans",
        "/creator/trackinglinks", "/creator/subscribers", "/creator/followers", "/creator/topsupporters",
        "/creator/uploads", "/creator/management", "/creator/streaming", "/creator/coperformers",
        "/creator/coperformers/requests", "/creator/coperformers/new", "/creator/coperformers/new/manual",
        "/creator/coperformers/new/request", "/creator/coperformers/new/sign",
        "/creator/coperformers/{coperformerId}", "/scheduled", "/lists", "/lists/{listId}", "/bookmarks",
        "/lists/blocked_accounts", "/lists/muted_accounts", "/lists/vip_accounts",
        "/lists/dm_permission_bypass", "/bookmarks/2007", "/subscriptions", "/settings/account", "/settings/profile",
        "/settings/notifications", "/settings/display", "/settings/payments", "/settings/privacy",
        "/settings/sessions", "/settings/connections", "/settings/about",
    ],
    "states": [
        "home/state-avatar-menu", "home/state-balance-menu", "home/state-post-create",
        "profile/state-post-menu", "profile/state-edit", "profile/state-wall-manage",
        "profile/state-locked-text-story", "messages/state-broadcast-composer",
        "messages/state-broadcast-queue", "messages/state-broadcast-history", "messages/thread/state-menu",
        "messages/thread/state-reaction-picker", "messages/thread/state-notes-edit",
        "messages/thread/state-list-select", "messages/thread/state-message-schedule",
        "messages/thread/state-read-receipts", "creator/vault/state-album-create", "creator/vault/state-upload",
        "creator/stats/audience/state-fan-detail", "creator/plans/state-tier-create",
        "creator/plans/state-promotion-create", "creator/plans/state-promotion-edit",
        "creator/plans/state-gift-code-create", "creator/trackinglinks/state-create",
        "creator/management/state-session-create", "lists/list/state-edit", "lists/list/state-add-account",
        "lists/list/state-row-menu", "settings/account/state-password-change",
        "settings/account/state-email-change", "settings/account/state-2fa",
        "settings/account/state-username-change", "settings/payments/state-add-payment-method",
        "settings/sessions/state-session-close",
    ],
}


def page(pid, url, **kw):
    return {"id": pid, "kind": "page", "url": url, **kw}


def state(pid, parent, url, **kw):
    return {"id": pid, "kind": "state", "url": url, "parent": parent, **kw}


GOOD_PLAN = [page("home", "/home", tracer=True), state("home/state-menu", "home", "/home", tracer=True),
             page("creator", "/creator"), page("settings/account", "/settings/account", tracer=True),
             page("creator/coperformers/detail", "/creator/coperformers/{coperformerId}", optional=True)]


def plan_table(fails):
    rows = [
        ("good", GOOD_PLAN, None),
        ("duplicate id", GOOD_PLAN + [page("home", "/home")], "duplicate id home"),
        ("state parent is a state", GOOD_PLAN + [state("home/state-menu/state-x", "home/state-menu", "/home")],
         "is a State"),
        ("state parent missing", GOOD_PLAN + [state("x/state-y", "x", "/x")], "not in the plan"),
        ("more than 5 tracer pages", GOOD_PLAN + [page(f"p{i}", f"/p{i}", tracer=True) for i in range(4)],
         "tracer pages"),
        ("no tracer state", [e for e in GOOD_PLAN if e["kind"] == "page"], "no tracer State"),
        ("id escapes the root", GOOD_PLAN + [page("../out", "/out")], "path-like"),
        ("unknown placeholder", GOOD_PLAN + [page("x", "/x/{nope}")], "placeholder"),
        ("via a sibling State", GOOD_PLAN + [state("home/state-sub", "home", "/home", via="home/state-menu")], None),
        ("via chain of two", GOOD_PLAN + [state("home/state-sub", "home", "/home", via="home/state-menu"),
                                          state("home/state-sub2", "home", "/home", via="home/state-sub")], None),
        ("via missing", GOOD_PLAN + [state("home/state-sub", "home", "/home", via="home/state-nope")],
         "not a State under the same parent"),
        ("via a page", GOOD_PLAN + [state("home/state-sub", "home", "/home", via="creator")],
         "not a State under the same parent"),
        ("via under another parent", GOOD_PLAN + [state("creator/state-x", "creator", "/creator"),
                                                  state("home/state-sub", "home", "/home", via="creator/state-x")],
         "not a State under the same parent"),
        ("via loops", GOOD_PLAN + [state("home/state-a", "home", "/home", via="home/state-b"),
                                   state("home/state-b", "home", "/home", via="home/state-a")], "via chain loops"),
        ("via itself", GOOD_PLAN + [state("home/state-a", "home", "/home", via="home/state-a")], "via chain loops"),
        ("via on a page", GOOD_PLAN + [page("x", "/x", via="home/state-menu")], "only a State has via"),
        ("nav not a path", GOOD_PLAN + [page("x", "/x", nav="x")], "is not a path"),
        ("via not a string", GOOD_PLAN + [state("home/state-a", "home", "/home", via=[])], "not a State under the same parent"),
    ]
    for name, plan, want in rows:
        errs = mirror.check_plan(plan, None)
        if want is None:
            check(not errs, f"check_plan {name}: {errs}", fails)
        else:
            check(any(want in e for e in errs), f"check_plan {name}: {errs} lacks {want!r}", fails)
    real = mirror.load_plan()
    errs = mirror.check_plan(real, REQUIRED)
    check(not errs, f"real mirror_plan.json passes the ticket 01 REQUIRED literal: {errs}", fails)
    short = [e for e in real if e["id"] not in ("creator/followers", "lists/list/state-row-menu")]
    errs = mirror.check_plan(short, REQUIRED)
    check(any("/creator/followers" in e for e in errs) and any("state-row-menu" in e for e in errs),
          f"a plan short of a ticket 01 route and State fails: {errs}", fails)
    check(mirror.REQUIRED == REQUIRED, "gate's REQUIRED matches the ticket 01 literal in this test", fails)
    tracer = [e for e in real if e.get("tracer")]
    check(sorted(e["id"] for e in tracer) == ["creator/stats/overview", "home", "messages/thread",
                                              "messages/thread/state-menu", "profile", "settings/account"],
          f"tracer marks: {[e['id'] for e in tracer]}", fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30)
    check(p.returncode == 0, f"gate.py plan --check exits 0: {p.returncode} {p.stdout[-300:]}", fails)
    print("check_plan: broken plans fail, the real plan covers ticket 01")
    fv_req = {"routes": list(sites.FANVUE.required_routes), "states": list(sites.FANVUE.required_states)}
    fv_plan = mirror.load_plan(sites.FANVUE.plan_path)
    check(sites.FANSLY.plan_path.name == "mirror_plan.json" and sites.FANVUE.plan_path != sites.FANSLY.plan_path,
          "each site has its own plan file, Fansly keeps mirror_plan.json", fails)
    with patch.object(mirror, "PLACEHOLDERS", sites.FANVUE.placeholders):
        errs = mirror.check_plan(fv_plan, fv_req)
        check(not errs, f"the Fanvue plan passes its required list: {errs}", fails)
        short = [e for e in fv_plan if e["id"] not in ("mass-messages", "insights/state-date-custom")]
        errs = mirror.check_plan(short, fv_req)
        check(any("/mass-messages" in e for e in errs) and any("state-date-custom" in e for e in errs),
              f"a Fanvue plan short of a route and State fails: {errs}", fails)
    with patch.object(mirror, "PLACEHOLDERS", sites.FANSLY.placeholders):
        errs = mirror.check_plan(fv_plan, None)
        check(any("placeholder" in e for e in errs), "Fanvue placeholders are not Fansly's", fails)
    page_urls = {e["url"] for e in fv_plan if e["kind"] == "page"}
    check(page_urls == set(fv_req["routes"]), "every Fanvue page url is required, nothing extra", fails)
    check(not any(e["url"].count("?") for e in fv_plan) and all("?" in e["nav"] for e in fv_plan if "nav" in e),
          "Fanvue plan urls are paths; query views go in nav", fails)
    for site, pid, want in ((sites.FANSLY, "creator", True), (sites.FANSLY, "creator/vault", False),
                            (sites.FANSLY, "settings/account", True), (sites.FANSLY, "home", False),
                            (sites.FANVUE, "home", True), (sites.FANVUE, "settings", True),
                            (sites.FANVUE, "settings/payouts/history", True), (sites.FANVUE, "home/state-x", False),
                            (sites.FANVUE, "creator", False)):
        check(site.harvests_links(pid) is want, f"{site.key} harvests links on {pid}: != {want}", fails)
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "plan", "--check"],
                       capture_output=True, text=True, timeout=30,
                       env={**{k: v for k, v in os.environ.items() if k != "CAPTURE_SITE"}, "CAPTURE_SITE": "fanvue"})
    check(p.returncode == 0 and "139 pages, 125 states" in p.stdout,
          f"CAPTURE_SITE=fanvue gate.py plan --check exits 0: {p.returncode} {p.stdout[-300:]}", fails)
    print("check_plan: the Fanvue plan loads per site and covers its required list")


def main(argv) -> int:
    fails: list[str] = []
    check(gate.decide("POST", WAF_ORIGIN + WAF_PATH, "XHR", False, API).halt,
          "unconfigured WAF endpoint halts", fails)
    with patch.object(policy, "WAF_ENDPOINTS", {(WAF_ORIGIN, WAF_PATH)}):
        decide_table(fails)
    on_open_table(fails)
    redact_table(fails)
    stale_table(fails)
    binds_table(fails)
    fanvue_table(fails)
    mym_table(fails)
    loyalfans_table(fails)
    read_post_table(fails)
    never_list_table(fails)
    evidence_table(fails)
    privacy_table(fails)
    log_line_table(fails)
    blank_table(fails)
    service_worker_table(fails)
    halt_race_table(fails)
    stop_table(fails)
    with patch.object(policy, "WAF_ENDPOINTS", {(WAF_ORIGIN, WAF_PATH)}):
        audit_table(fails)
    unread_parse_table(fails)
    key_shape_table(fails)
    mask_table(fails)
    shapes_gate_table(fails)
    privacy_readers_table(fails)
    loyalfans_identity_table(fails)
    loyalfans_session_table(fails)
    loyalfans_own_fan_table(fails)
    loyalfans_own_profile_table(fails)
    loyalfans_profile_session(fails)
    loyalfans_inbox_table(fails)
    cli_table(fails)
    plan_table(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all capture gate checks passed")
    return 0


def test_capture_gate():
    assert main([]) == 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
