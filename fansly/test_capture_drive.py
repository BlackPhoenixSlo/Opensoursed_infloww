from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "capture"))
os.environ.pop("CAPTURE_SITE", None)

import drive  # noqa: E402
import mirror  # noqa: E402
import record  # noqa: E402
import sites  # noqa: E402
import store  # noqa: E402
from test_capture_gate import GOOD_PLAN, USERNAME  # noqa: E402

NOW = 1000.0
PORT = 9241
LF_WEB = sites.LOYALFANS.web_origin
LF_CDN = "https://cdn-static.loyalfans.com/"
TMP = tempfile.TemporaryDirectory()


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def make_root(armed=True, beat=NOW - 0.5, files=(), ports=True, port=PORT):
    root = Path(tempfile.mkdtemp(dir=TMP.name))
    sid = "s1"
    sdir = root / "sessions" / sid
    sdir.mkdir(parents=True)
    if ports:
        (root / "ports").mkdir()
        (root / "ports" / f"{port}.json").write_text(json.dumps(
            {"session": sid, "armed": armed, "capture_target_id": "T1", "browser_id": "b"}))
    if beat is not None:
        (sdir / "heartbeat").write_text(json.dumps({"ts": beat}))
    for name in files:
        (sdir / name).write_text("reason\n")
    return root


def guard_table(fails):
    rows = [
        ("no port", None, "list", {}, "PORT"),
        ("9222", 9222, "list", {}, "9222"),
        ("not armed", PORT, "nav", {"armed": False}, "not armed"),
        ("stale heartbeat", PORT, "nav", {"beat": NOW - 5}, "stale"),
        ("no heartbeat", PORT, "list", {"beat": None}, "stale"),
        ("watchdog trip", PORT, "nav", {"files": ("WATCHDOG_TRIP",)}, "watchdog"),
        ("halt", PORT, "tclick", {"files": ("HALT",)}, "halted"),
        ("mirror verb, no gate", PORT, "save", {"ports": False}, "no armed gate"),
        ("skip, no gate", PORT, "skip", {"ports": False}, "no armed gate"),
        ("key, no gate", PORT, "key", {"ports": False}, "no armed gate"),
        ("wait, no gate", PORT, "wait", {"ports": False}, "no armed gate"),
        ("assets, no gate", PORT, "assets", {"ports": False}, "no armed gate"),
        ("legacy verb, no session file", PORT, "nav", {"ports": False}, None),
        ("legacy list, no session file", PORT, "list", {"ports": False}, None),
        ("legacy eval, no session file", PORT, "eval", {"ports": False}, None),
        ("9231 list, no session file", 9231, "list", {"ports": False, "port": 9231}, "no armed gate"),
        ("9231 nav, no session file", 9231, "nav", {"ports": False, "port": 9231}, "no armed gate"),
        ("9231 eval, no session file", 9231, "eval", {"ports": False, "port": 9231}, "no armed gate"),
        ("9231 nav, stale gate", 9231, "nav", {"port": 9231, "beat": NOW - 5}, "stale"),
        ("9231 nav, armed and fresh", 9231, "nav", {"port": 9231}, None),
        ("armed and fresh, mirror verb", PORT, "save", {}, None),
        ("armed and fresh, read verb", PORT, "nav", {}, None),
        ("armed and fresh, probe", 9231, "probe", {"port": 9231}, None),
        ("armed and fresh, eval", PORT, "eval", {}, "eval is refused"),
        ("armed and fresh, click", PORT, "click", {}, "click is refused"),
        ("armed and fresh, focus", PORT, "focus", {}, "focus is refused"),
        ("armed and fresh, type", PORT, "type", {}, "type is refused"),
        ("armed and fresh, insert", PORT, "insert", {}, "insert is refused"),
        ("armed and fresh, unknown verb", PORT, "submit", {}, "submit is refused"),
        ("not armed, eval", PORT, "eval", {"armed": False}, "refused"),
    ]
    for name, port, verb, kw, want in rows:
        root = make_root(**kw)
        got, ports = drive.guard(port, verb, root, NOW)
        if want is None:
            check(got is None, f"guard {name}: refused {got!r}", fails)
            on_file = kw.get("ports", True)
            check((ports or {}).get("session") == "s1" if on_file else ports is None,
                  f"guard {name}: returned ports {ports!r}", fails)
        else:
            check(got is not None and want in got, f"guard {name}: {got!r} lacks {want!r}", fails)
            check(ports is None, f"guard {name}: a refusal returns no ports", fails)
    print("guard: port rule, gate state and session verb allowlist table")
    with patch.object(drive.gate, "SITE", sites.FANVUE):
        for name, port, verb, kw, want in (
                ("9261 list, no session file", 9261, "list", {"ports": False, "port": 9261}, "no armed gate"),
                ("9261 eval, no session file", 9261, "eval", {"ports": False, "port": 9261}, "no armed gate"),
                ("9261 nav, armed and fresh", 9261, "nav", {"port": 9261}, None),
                ("9231 is reserved for Fansly", 9231, "list", {"ports": False, "port": 9231}, "reserved for")):
            got, _ = drive.guard(port, verb, make_root(**kw), NOW)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"fanvue guard {name}: {got!r} vs {want!r}", fails)
    print("guard: under CAPTURE_SITE=fanvue every verb on :9261 needs the gate")
    verbs = ("list", "nav", "shot", "links", "text", "probe", "eval", "click", "focus", "type", "insert",
             "tclick", "key", "wait", "save", "assets", "skip", "submit")
    with patch.object(drive.gate, "SITE", sites.PRIVACY):
        for verb in verbs:
            for name, port, kw, want in (
                    ("other port, no session file", PORT, {"ports": False}, "no armed gate"),
                    ("9265, no session file", 9265, {"ports": False, "port": 9265}, "no armed gate"),
                    ("other port, not armed", PORT, {"armed": False}, "refused" if verb not in
                     drive.SESSION_VERBS else "not armed")):
                got, _ = drive.guard(port, verb, make_root(**kw), NOW)
                check(got is not None and want in got, f"privacy guard {verb} {name}: {got!r} lacks {want!r}", fails)
        for name, port, verb, kw in (("nav, armed and fresh", PORT, "nav", {}),
                                     ("tclick, armed and fresh", 9265, "tclick", {"port": 9265})):
            got, _ = drive.guard(port, verb, make_root(**kw), NOW)
            check(got is None, f"privacy guard {name}: refused {got!r}", fails)
    print("guard: under CAPTURE_SITE=privacy every drive command on any port needs an armed gate")


def recorder_port_table(fails):
    for site, port in ((sites.FANVUE, 9222), (sites.MYM, 9231), (sites.FANVUE, 9263)):
        with tempfile.TemporaryDirectory() as root, patch.object(record, "HERE", Path(root)), \
                patch.object(record, "SITE", site), patch.object(sys, "argv", ["record.py", "--port", str(port)]), \
                patch.object(record, "browser_ws_url", side_effect=RuntimeError("test CDP stub")) as cdp, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            rc = asyncio.run(record.main())
            check(rc == 2 and "reserved for" in stderr.getvalue() and not cdp.called and not list(Path(root).iterdir()),
                  f"recorder {site.key} :{port} must refuse before CDP or output", fails)


def nav_table(fails):
    obs = [{"ts": 1, "groups": {"111": 0, "222": 3}}]
    rows = [
        ("thread at zero", "https://fansly.com/messages/111", None),
        ("thread unread", "https://fansly.com/messages/222", "zero unread"),
        ("thread unknown", "https://fansly.com/messages/333", "zero unread"),
        ("deeper path under an unread thread", "https://fansly.com/messages/222/media", "zero unread"),
        ("trailing slash and query", "https://fansly.com/messages/222/?x=1", "zero unread"),
        ("case folded", "https://fansly.com/Messages/222", "zero unread"),
        ("percent-encoded segment", "https://fansly.com/%6Dessages/222", "zero unread"),
        ("dot segment", "https://fansly.com/./x/../messages/222", "zero unread"),
        ("backslash", "https://fansly.com/messages\\222", "zero unread"),
        ("inbox", "https://fansly.com/messages", None),
        ("inbox, trailing slash", "https://fansly.com/messages/", None),
        ("other page", "https://fansly.com/creator/stats/overview", None),
        ("encoded dot-dot-slash after an unread thread", "https://fansly.com/messages/222/%2e%2e%2f%2e%2e",
         "plain path"),
        ("double-encoded dot-dot-slash after an unread thread",
         "https://fansly.com/messages/222/%252e%252e%252f%252e%252e", "plain path"),
        ("encoded backslash", "https://fansly.com/messages%5C222", "plain path"),
        ("dot segment off the thread root", "https://fansly.com/x/../creator", "plain path"),
        ("http scheme", "http://fansly.com/messages/222", "https://fansly.com only"),
        ("www host", "https://www.fansly.com/messages/222", "https://fansly.com only"),
        ("explicit port", "https://fansly.com:443/home", "https://fansly.com only"),
        ("userinfo", "https://x" + "@fansly.com/home", "https://fansly.com only"),
        ("other origin", "https://evil.example/home", "https://fansly.com only"),
        ("javascript url", "javascript:alert(1)", "https://fansly.com only"),
    ]
    for name, url, want in rows:
        got = drive.nav_refusal(url, obs)
        if want is None:
            check(got is None, f"nav_refusal {name}: refused {got!r}", fails)
        else:
            check(got is not None and want in got, f"nav_refusal {name}: {got!r} lacks {want!r}", fails)
    print("nav_refusal: Fansly origin only, any /messages/<seg> path needs zero unread")
    rows = [
        ("fanvue page", "https://www.fanvue.com/home", None),
        ("fanvue bare host", "https://fanvue.com/home", "https://www.fanvue.com only"),
        ("fansly under fanvue", "https://fansly.com/home", "https://www.fanvue.com only"),
    ]
    with patch.object(drive.gate, "SITE", sites.FANVUE):
        for name, url, want in rows:
            got = drive.nav_refusal(url, obs)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"nav_refusal {name}: {got!r} vs {want!r}", fails)
    print("nav_refusal: Fanvue web origin only under CAPTURE_SITE=fanvue")
    rows = [
        ("mass composer is not a chat", "https://www.fanvue.com/messages/new", obs, None),
        ("old thread path is not a chat", "https://www.fanvue.com/messages/222", obs, None),
        ("inbox", "https://www.fanvue.com/messages", obs, None),
        ("chat at zero", "https://www.fanvue.com/messages?chat=111", obs, None),
        ("chat unread", "https://www.fanvue.com/messages?chat=222", obs, "zero unread"),
        ("chat unknown", "https://www.fanvue.com/messages?chat=999", obs, "zero unread"),
        ("one of two unread", "https://www.fanvue.com/messages?chat=111&chat=222", obs, "zero unread"),
        ("case-folded inbox", "https://www.fanvue.com/Messages/?chat=222", obs, "zero unread"),
        ("no observation yet", "https://www.fanvue.com/messages?chat=111", [], "zero unread"),
        ("chat key elsewhere", "https://www.fanvue.com/insights?chat=222", obs, None),
    ]
    with patch.object(drive.gate, "SITE", sites.FANVUE):
        for name, url, o, want in rows:
            got = drive.nav_refusal(url, o)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"nav_refusal fanvue {name}: {got!r} vs {want!r}", fails)
    print("nav_refusal: a Fanvue chat is ?chat=<id> on /messages and needs zero unread")
    rows = [
        ("mym thread", "https://creators.mym.fans/app/chat/111", "chat navigation is refused"),
        ("mym creator page", "https://creators.mym.fans/app/chat", None),
        ("mym bare host", "https://mym.fans/app/feed", "https://creators.mym.fans only"),
        ("mym api host", "https://styx.mym.fans/v1/chats", "https://creators.mym.fans only"),
        ("mym http scheme", "http://creators.mym.fans/app/chat", "https://creators.mym.fans only"),
        ("fansly under mym", "https://fansly.com/home", "https://creators.mym.fans only"),
        ("fanvue under mym", "https://www.fanvue.com/home", "https://creators.mym.fans only"),
    ]
    with patch.object(drive.gate, "SITE", sites.MYM):
        for name, url, want in rows:
            got = drive.nav_refusal(url, obs)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"nav_refusal {name}: {got!r} vs {want!r}", fails)
    print("nav_refusal: MYM creator web origin only under CAPTURE_SITE=mym")
    rows = [
        ("loyalfans thread", "https://www.loyalfans.com/messages/w/abc", "only our own fan's chat"),
        ("loyalfans phone thread", "https://www.loyalfans.com/messages/m/w/abc", "only our own fan's chat"),
        ("loyalfans inbox", "https://www.loyalfans.com/messages", None),
        ("loyalfans message settings", "https://www.loyalfans.com/settings/messages/messages-prices", None),
        ("loyalfans bare host", "https://loyalfans.com/messages", "https://www.loyalfans.com only"),
        ("loyalfans socket host", "https://interact.loyalfans.com/x", "https://www.loyalfans.com only"),
        ("mym under loyalfans", "https://creators.mym.fans/app/chat", "https://www.loyalfans.com only"),
    ]
    with patch.object(drive.gate, "SITE", sites.LOYALFANS):
        for name, url, want in rows:
            got = drive.nav_refusal(url, obs)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"nav_refusal {name}: {got!r} vs {want!r}", fails)
    print("nav_refusal: LoyalFans threads refused in desktop and phone form")


def privacy_nav_table(fails):
    obs = [{"ts": 1, "groups": {"111": 0, "222": 3}}]
    rows = [
        ("privacy page", "https://privacy.com.br/myprivacy", obs, None),
        ("privacy inbox", "https://privacy.com.br/chat", obs, None),
        ("privacy inbox, trailing slash", "https://privacy.com.br/chat/", obs, None),
        ("privacy /chat/<id> at zero (nav redirects to /chat, measured; rule stays conservative)",
         "https://privacy.com.br/chat/111", [{"ts": 1, "groups": {"111": 0}, "dropped": 0, "complete": True}], None),
        ("privacy /chat/<id> unread (nav redirects to /chat, measured; rule stays conservative)",
         "https://privacy.com.br/chat/222", obs, "zero unread"),
        ("privacy chat thread unknown", "https://privacy.com.br/chat/333", obs, "zero unread"),
        ("privacy chat thread, no observation yet", "https://privacy.com.br/chat/111", [], "zero unread"),
        ("privacy chat thread, empty observation", "https://privacy.com.br/chat/111", [{"ts": 1}], "zero unread"),
        ("privacy case folded", "https://privacy.com.br/Chat/222", obs, "zero unread"),
        ("privacy upper case", "https://privacy.com.br/CHAT/222", obs, "zero unread"),
        ("privacy percent-encoded root", "https://privacy.com.br/%63hat/222", obs, "zero unread"),
        ("privacy percent-encoded slash", "https://privacy.com.br/chat%2F222", obs, "zero unread"),
        ("privacy trailing slash", "https://privacy.com.br/chat/222/", obs, "zero unread"),
        ("privacy trailing slash and query", "https://privacy.com.br/chat/222/?x=1", obs, "zero unread"),
        ("privacy dot-dot segment", "https://privacy.com.br/x/../chat/222", obs, "zero unread"),
        ("privacy encoded dot-dot", "https://privacy.com.br/x/%2E%2E/chat/222", obs, "zero unread"),
        ("privacy double slash", "https://privacy.com.br//chat/222", obs, "zero unread"),
        ("privacy backslash", "https://privacy.com.br/chat\\222", obs, "zero unread"),
        ("privacy deeper path under an unread chat", "https://privacy.com.br/chat/222/media", obs, "zero unread"),
        ("privacy encoded dot-dot-slash after an unread chat", "https://privacy.com.br/chat/222/%2e%2e%2f%2e%2e",
         obs, "plain path"),
        ("privacy encoded dot-dot-slash after a chat at zero", "https://privacy.com.br/chat/111/%2E%2E%2F%2E%2E",
         obs, "plain path"),
        ("privacy double-encoded dot-dot-slash", "https://privacy.com.br/chat/222/%252e%252e%252f%252e%252e", obs,
         "plain path"),
        ("privacy triple-encoded slash", "https://privacy.com.br/chat%25252f222", obs, "plain path"),
        ("privacy encoded backslash", "https://privacy.com.br/chat%5c222", obs, "plain path"),
        ("privacy dot segment off the thread root", "https://privacy.com.br/x/../myprivacy", obs, "plain path"),
        ("privacy single dot segment", "https://privacy.com.br/./myprivacy", obs, "plain path"),
        ("privacy /messages is not its thread root", "https://privacy.com.br/messages/222", obs, None),
        ("privacy www host", "https://www.privacy.com.br/chat", obs, "https://privacy.com.br only"),
        ("privacy service host", "https://service.privacy.com.br/ping", obs, "https://privacy.com.br only"),
        ("privacy.com lookalike", "https://privacy.com/chat", obs, "https://privacy.com.br only"),
        ("fansly under privacy", "https://fansly.com/home", obs, "https://privacy.com.br only"),
    ]
    with patch.object(drive.gate, "SITE", sites.PRIVACY):
        for name, url, o, want in rows:
            got = drive.nav_refusal(url, o)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"nav_refusal {name}: {got!r} vs {want!r}", fails)
    print("nav_refusal: Privacy web origin only under CAPTURE_SITE=privacy; /chat/<id> needs zero unread")
    shut = [{"ts": 1, "groups": {"111": 0}, "dropped": 0, "complete": False}]
    clean = [{"ts": 1, "groups": {"111": 0}, "dropped": 0, "complete": True}]
    with patch.object(drive.gate, "SITE", sites.PRIVACY):
        for name, o, ok in (("fence shut", shut, False), ("fence open", clean, True),
                            ("fence open but dropped", [{**clean[0], "dropped": 1}], False)):
            got = drive.nav_refusal("https://privacy.com.br/chat/111", o)
            check((got is None) == ok, f"nav_refusal privacy chat at zero, {name}: {got!r}", fails)
        for url, want in (("https://privacy.com.br/chat/111", "2 malformed unread.jsonl line(s): this session can't "
                                                              "open threads; stop and start a new session"),
                          ("https://privacy.com.br/myprivacy", None)):
            got = drive.nav_refusal(url, [], 2)
            check(got == want, f"nav_refusal privacy {url} with a malformed unread log: {got!r}", fails)
    print("nav_refusal: under the fail-closed site a chat at zero opens only while the click fence is open")

    reset_click = save_args("--reset-click", "button.close", "--reset-gone", ".cdk-overlay-pane")
    reset_key = save_args("--reset-key", "Escape", "--reset-gone", ".cdk-overlay-pane")
    rows = [
        ("tclick", "tclick", None, "tclick"),
        ("key", "key", None, "key"),
        ("save with --reset-click", "save", reset_click, "tclick"),
        ("save with --reset-key", "save", reset_key, "key"),
        ("save of a page, no reset", "save", save_args(), None),
        ("wait", "wait", None, None),
        ("nav", "nav", None, None),
    ]
    with patch.object(drive.gate, "SITE", sites.PRIVACY):
        for name, cmd, a, want in rows:
            got = drive.click_verb(cmd, a)
            check(got == want, f"click_verb privacy {name}: {got!r} != {want!r}", fails)
    for name, cmd, a in (("fansly tclick", "tclick", None), ("fansly save with --reset-click", "save", reset_click)):
        got = drive.click_verb(cmd, a)
        check(got is None, f"click_verb {name}: {got!r}, Fansly pays no click check", fails)
    print("click_verb: under CAPTURE_SITE=privacy tclick, key and save's reset click or key share one check")
    clear = [{"ts": 1, "groups": {"111": 2}, "dropped": 0},
             {"ts": 2, "groups": {"111": 0, "222": 0}, "dropped": 0, "complete": True}]
    rows = [
        ("tclick on the chat inbox, every chat at zero", "tclick", "https://privacy.com.br/chat", clear, None),
        ("key in a chat, every chat at zero", "key", "https://privacy.com.br/chat/111", clear, None),
        ("tclick on the chat inbox, one chat unread", "tclick", "https://privacy.com.br/chat", obs, "unread"),
        ("key on the chat inbox, one chat unread", "key", "https://privacy.com.br/chat/", obs, "unread"),
        ("tclick in a chat at zero, another unread", "tclick", "https://privacy.com.br/chat/111", obs, "unread"),
        ("tclick on the chat inbox, no observation", "tclick", "https://privacy.com.br/chat", [], "unread"),
        ("tclick on the chat inbox, empty observation", "tclick", "https://privacy.com.br/chat", [{"ts": 1}],
         "unread"),
        ("tclick, older observation clear, latest unread", "tclick", "https://privacy.com.br/chat",
         clear + obs, "unread"),
        ("tclick, case folded", "tclick", "https://privacy.com.br/Chat/111", obs, "unread"),
        ("tclick, percent-encoded root", "tclick", "https://privacy.com.br/%63hat?x=1", obs, "unread"),
        ("tclick, double-encoded root", "tclick", "https://privacy.com.br/%2563hat", obs, "unread"),
        ("tclick, dot-dot into the root", "tclick", "https://privacy.com.br/x/../chat/111", obs, "unread"),
        ("tclick, backslash", "tclick", "https://privacy.com.br/chat\\111", obs, "unread"),
        ("tclick, every kept chat at zero but a row dropped", "tclick", "https://privacy.com.br/chat",
         [{"ts": 1, "groups": {"111": 0}, "dropped": 1}], "unread"),
        ("tclick, every chat at zero but no dropped count", "tclick", "https://privacy.com.br/chat",
         [{"ts": 1, "groups": {"111": 0}, "complete": True}], "unread"),
        ("tclick, latest page at zero but not the whole list, an earlier chat unread", "tclick",
         "https://privacy.com.br/chat", [{"ts": 1, "groups": {"222": 3}, "dropped": 0},
                                         {"ts": 2, "groups": {"111": 0}, "dropped": 0}], "unread"),
        ("key, every chat at zero but complete false", "key", "https://privacy.com.br/chat",
         [{"ts": 1, "groups": {"111": 0}, "dropped": 0, "complete": False}], "unread"),
        ("tclick, complete as a truthy string", "tclick", "https://privacy.com.br/chat",
         [{"ts": 1, "groups": {"111": 0}, "dropped": 0, "complete": "yes"}], "unread"),
        ("tclick, tab on encoded dot-dot-slash after an unread chat", "tclick",
         "https://privacy.com.br/chat/222/%2e%2e%2f%2e%2e", obs, "plain path"),
        ("tclick, tab on encoded dot-dot-slash, every chat at zero", "tclick",
         "https://privacy.com.br/chat/222/%2e%2e%2f%2e%2e", clear, "plain path"),
        ("key, tab on encoded slash off the root", "key", "https://privacy.com.br/myprivacy%2Fx", obs, "plain path"),
        ("tclick, tab url unread", "tclick", None, clear, "tab url"),
        ("tclick, tab url an eval error", "tclick", {"error": "x"}, clear, "tab url"),
        ("tclick on another page, one chat unread", "tclick", "https://privacy.com.br/myprivacy", obs, None),
        ("key on another page, no observation", "key", "https://privacy.com.br/settings", [], None),
        ("tclick on /messages", "tclick", "https://privacy.com.br/messages/111", obs, None),
        ("tclick on a page named like the root", "tclick", "https://privacy.com.br/chatter", obs, None),
    ]
    with patch.object(drive.gate, "SITE", sites.PRIVACY):
        for name, verb, url, o, want in rows:
            got = drive.click_refusal(verb, url, o)
            ok = got is None if want is None else got is not None and want in got
            check(ok, f"click_refusal privacy {name}: {got!r} vs {want!r}", fails)
    print("click_refusal: under the thread root a click or key needs every chat at zero unread")
    reset_table(fails, obs, clear)


def reset_table(fails, obs, clear):
    rows = [
        ("reset key, tab moved under the root, one chat unread", ("--reset-key", "Escape"),
         "https://privacy.com.br/chat/111", obs, "refused"),
        ("reset click, tab under the root, unread log turned nonzero", ("--reset-click", "button.close"),
         "https://privacy.com.br/chat", clear + obs, "refused"),
        ("reset key, tab under the root, no observation", ("--reset-key", "Escape"),
         "https://privacy.com.br/chat", [], "refused"),
        ("reset key, tab on encoded dot-dot-slash", ("--reset-key", "Escape"),
         "https://privacy.com.br/chat/222/%2e%2e%2f%2e%2e", clear, "refused"),
        ("reset key, tab under the root, every chat at zero", ("--reset-key", "Escape"),
         "https://privacy.com.br/chat/111", clear, None),
        ("reset click, tab under the root, every chat at zero", ("--reset-click", "button.close"),
         "https://privacy.com.br/chat", clear, None),
        ("reset key, tab off the root, one chat unread", ("--reset-key", "Escape"),
         "https://privacy.com.br/myprivacy", obs, None),
        ("reset key, tab under the root, newest unread line malformed", ("--reset-key", "Escape"),
         "https://privacy.com.br/chat/111", clear + ['{"ts": 9, "groups": {"111": 3'],
         "refused: reset 1 malformed unread.jsonl line(s): this session can't open threads; stop and start a new session"),
    ]
    for name, reset, href, o, want in rows:
        sdir = Path(tempfile.mkdtemp(dir=TMP.name))
        (sdir / "unread.jsonl").write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in o))

        def routes(method, p, href=href):
            if method == "Runtime.evaluate":
                e = p["expression"]
                value = href if e == "location.href" else False if e == drive.wait_js(".cdk-overlay-pane") else \
                    {"x": 1, "y": 2, "hit": True, "label": "close"}
                return {"result": {"value": value}}
            return {}

        ws = FakeCDP(routes)
        a = save_args(*reset, "--reset-gone", ".cdk-overlay-pane", "--timeout", "0")
        err = io.StringIO()
        with patch.object(drive.gate, "SITE", sites.PRIVACY), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            got = asyncio.run(drive.reset_state(ws, a, sdir))
        sent = [m["method"] for m in ws.sent if m["method"].startswith("Input.")]
        check(got is (want is None) and bool(sent) is (want is None), f"reset_state {name}: {got!r}, input sent {sent}", fails)
        if want:
            check(want in err.getvalue(), f"reset_state {name}: {want!r} not printed {err.getvalue()!r}", fails)
    print("reset_state: a save's reset click or key rechecks the tab and the latest unread log right before input")


def thread_table(fails):
    obs = [{"ts": 1, "groups": {"g1": 2, "g2": 0}}, {"ts": 2, "groups": {"g1": 0, "g2": 1}}]
    check(drive.thread_allowed("g1", obs) is True, "thread zero in latest allowed", fails)
    check(drive.thread_allowed("g2", obs) is False, "thread unread in latest refused", fails)
    check(drive.thread_allowed("g3", obs) is False, "thread missing from latest refused", fails)
    check(drive.thread_allowed("g1", []) is False, "no observation refused", fails)
    print("thread_allowed: latest observation at zero unread")


def bundle_hash_table(fails):
    pv = "https://privacy.com.br"
    rows = [
        (["https://fansly.com/main.3f9a2c1d.js", "https://fansly.com/a.js?v=9"], "https://fansly.com", "3f9a2c1d"),
        (["https://privacy.com.br/_next/static/chunks/a.js?v=1764000000",
          "https://privacy.com.br/b.css?v=1764000000", "https://privacy.com.br/c.js"], pv, "1764000000"),
        (["https://modules.privacy.com.br/w.umd.js?v=55", "https://privacy.com.br/c.js"], pv, ""),
        (["https://example.org/a.js?next=/main-abcdef12", "https://privacy.com.br/a.js?v=7"], pv, "7"),
        (["https://privacy.com.br/main-abcdefzz.js?v=7"], pv, "7"),
        (["https://fansly.com/static/main-3f9a2c1d.chunk.js"], "https://fansly.com", "3f9a2c1d"),
        (["https://privacy.com.br/a.js?v=1", "https://privacy.com.br/b.js?v=2"], pv, ""),
        (["https://evil.example/privacy.com.br/a.js?v=1"], pv, ""),
        (["https://privacy.com.br/a.js?z=1"], pv, ""),
        ([LF_CDN + "polyfills-BEL3V67P.js", LF_CDN + "scripts-MY4NXXN6.js", LF_CDN + "main-QCYOUW2H.js",
          LF_CDN + "styles-4HQ54RDL.css"], LF_WEB, "QCYOUW2H"),
        ([LF_CDN + "main-qcyouw2h.js", LF_CDN + "main-QCYOUW2.js", LF_CDN + "main-QCYOUW21.js",
          LF_CDN + "domain-QCYOUW2H.js", LF_CDN + "polyfills-BEL3V67P.js"], LF_WEB, ""),
        ([], pv, ""),
    ]
    for assets, origin, want in rows:
        got = drive.bundle_hash(assets, origin)
        check(got == want, f"bundle_hash {assets}: {got!r} != {want!r}", fails)
    snap = SNAP | {"bundle_hash": drive.bundle_hash(rows[1][0], pv)}
    m = drive.save_meta({"id": "home", "kind": "page", "url": "/"}, save_args(), pv + "/", None, snap, "s1", 5.0)
    check(m["bundle_hash"] == "1764000000", "a ?v= build reaches the save meta", fails)
    pages = ("home", "home/state-menu", "creator", "settings/account")
    r = ManifestRoot(drop=pages)
    for pid in pages:
        r.save(pid, "page" if "/state-" not in pid else "menu", "https://fansly.com/" + pid, "<html></html>", "s1",
               bundle=snap["bundle_hash"])
    check(r.build()["bundle_hash"] == "1764000000", "a ?v= build is the manifest's bundle_hash", fails)
    print("bundle_hash: main-<hash> first, else one ?v= build on the web host, never a guess")


def save_table(fails):
    entry = {"id": "creator/stats/overview", "kind": "page", "url": "/creator/stats/overview"}
    thread = {"id": "messages/thread", "kind": "page", "url": "/messages/{groupId}"}
    rows = [
        ("not in plan", None, "https://fansly.com/home", None, "plan"),
        ("url mismatch", entry, "https://fansly.com/creator/stats/content", None, "/creator/stats/content"),
        ("other origin", entry, "https://evil.example/creator/stats/overview", None, "evil.example"),
        ("match", entry, "https://fansly.com/creator/stats/overview", None, None),
        ("match, trailing slash and query", entry, "https://fansly.com/creator/stats/overview/?a=1", None, None),
        ("placeholder segment", thread, "https://fansly.com/messages/900000000000000002", None, None),
        ("placeholder is one segment", thread, "https://fansly.com/messages/1/2", None, "/messages/1/2"),
        ("redirect recorded as final_url", entry, "https://fansly.com/creator/earnings-new",
         {"url": "https://fansly.com/creator/stats/overview",
          "final_url": "https://fansly.com/creator/earnings-new"}, None),
        ("redirect from another nav", entry, "https://fansly.com/creator/earnings-new",
         {"url": "https://fansly.com/home", "final_url": "https://fansly.com/creator/earnings-new"}, "earnings-new"),
        ("nav landed on a chrome error page", entry, "chrome-error://chromewebdata/",
         {"url": "https://fansly.com/creator/stats/overview", "final_url": "chrome-error://chromewebdata/"},
         "chromewebdata"),
        ("redirect to another host", entry, "https://evil.example/x",
         {"url": "https://fansly.com/creator/stats/overview", "final_url": "https://evil.example/x"}, "evil.example"),
        ("same-host redirect to an out route", entry, "https://fansly.com/explore/x",
         {"url": "https://fansly.com/creator/stats/overview", "final_url": "https://fansly.com/explore/x"},
         "/explore"),
    ]
    for name, e, tab, last, want in rows:
        got = drive.save_allowed(e, tab, last)
        if want is None:
            check(got is None, f"save_allowed {name}: refused {got!r}", fails)
        else:
            check(got is not None and want in got, f"save_allowed {name}: {got!r} lacks {want!r}", fails)
    entry = next(e for e in drive.load_plan(sites.FANVUE.plan_path) if e["id"] == "messages/thread")
    inbox = sites.FANVUE.web_origin + "/messages"
    for tab, last, want in (
            (inbox, None, False),
            (inbox, {"url": inbox + "?chat=123", "final_url": inbox}, False),
            (inbox + "?chat=", None, False),
            (inbox + "?chat=123", None, True)):
        with patch.object(drive.gate, "SITE", sites.FANVUE), patch.object(mirror, "WEB_ORIGIN", sites.FANVUE.web_origin):
            check((drive.save_allowed(entry, tab, last) is None) is want, f"Fanvue thread save on {tab}", fails)
    with patch.object(drive.gate, "SITE", sites.FANVUE), patch.object(mirror, "WEB_ORIGIN", sites.FANVUE.web_origin), \
            patch.object(drive, "load_plan", return_value=drive.load_plan(sites.FANVUE.plan_path)):
        state = drive._plan_entry("messages/thread/state-menu", make_root())
        check(drive.save_allowed(state, inbox, None) is not None, "Fanvue thread state requires a thread too", fails)
    home = {"id": "home", "kind": "page", "url": "/home"}
    for site in (sites.FANSLY, sites.FANVUE, sites.LOYALFANS):
        web = site.web_origin
        for path, last, want in (
                ("/login", "/login", "/login"),
                ("/Login/", "/Login/", "/login"),
                ("/signin", "/signin", "/signin"),
                ("/login?next=/home", None, "/login"),
                ("/home", "/home", None),
                ("/home/", "/home/", None)):
            nav = last and {"url": web + "/home", "final_url": web + last}
            with patch.object(drive.gate, "SITE", site), patch.object(mirror, "WEB_ORIGIN", web):
                got = drive.save_allowed(home, web + path, nav)
            check(got is None if want is None else got is not None and want in got,
                  f"{site.key} save of /home on {path}, last nav {last}: {got!r}", fails)
    check(drive.theme_refusal("light") is None, "light theme allowed", fails)
    for theme in ("dark", "unknown", ""):
        got = drive.theme_refusal(theme)
        check(got is not None and "light" in got, f"theme {theme!r} refused: {got!r}", fails)
    print("save_allowed: plan id, URL template, recorded redirect, never an out route, theme")


def key_table(fails):
    for k in ("Escape", "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"):
        check(drive.key_refusal(k) is None, f"key {k} allowed", fails)
    for k in ("Enter", "Return", " ", "a", "NumpadEnter", "escape"):
        check(drive.key_refusal(k) is not None, f"key {k!r} refused", fails)
    print("key: Escape, Tab and arrows only")


def asset_table(fails):
    rows = [
        ("https://assets.fansly.com/styles.abc.css", "Stylesheet", "text/css", True),
        ("https://assets.fansly.com/f/x.woff2", "Font", "font/woff2", True),
        ("https://assets.fansly.com/i/logo.svg", "Image", "image/svg+xml", True),
        ("https://assets.fansly.com/i/logo.png", "Image", "image/png", False),
        ("https://cdn3.fansly.com/x/a.svg", "Image", "image/svg+xml", False),
        ("https://mediav2.fansly.com/x/a.css", "Stylesheet", "text/css", False),
        ("https://assets.fansly.com/main.js", "Script", "text/javascript", False),
        ("data:text/css,x", "Stylesheet", "text/css", False),
    ]
    for url, rtype, mime, want in rows:
        check(drive.asset_wanted(url, rtype, mime) is want, f"asset_wanted {url}: != {want}", fails)
    f = drive.asset_file("https://assets.fansly.com/a/../../b/c.css?v=1")
    check(f.startswith("static/assets.fansly.com/") and ".." not in f, f"asset_file stays in static/: {f}", fails)
    names = [drive.asset_file(u) for u in (
        "https://assets.fansly.com/a_b.css", "https://assets.fansly.com/a+b.css", "https://assets.fansly.com/a b.css",
        "https://assets.fansly.com/A_b.css", "https://assets.fansly.com:8443/a_b.css", "http://assets.fansly.com/a_b.css",
        "https://assets.fansly.com/a_b.css?v=1", "https://assets.fansly.com/a_b.css/", "https://ASSETS.fansly.com/a_b.css")]
    check(len(set(names)) == len(names) and len({n.lower() for n in names}) == len(names),
          f"distinct asset urls never share a file, even on a case-blind disk: {names}", fails)
    check(drive.asset_file("https://assets.fansly.com/x/a.css") == "static/assets.fansly.com/x/a.css",
          "a plain lowercase asset path keeps its name", fails)
    print("assets: CSS, fonts, SVG; never cdn3/mediav2")
    rows = [
        ("https://www.fanvue.com/_next/static/css/1c25595fd942d01b.css", "Stylesheet", "text/css", True),
        ("https://www.fanvue.com/_next/static/media/x.woff2", "Font", "font/woff2", True),
        ("https://media.fanvue.com/private/a.svg", "Image", "image/svg+xml", False),
        ("https://media.fanvue.com/a.css", "Stylesheet", "text/css", False),
        ("https://cdn3.fansly.com/x/a.svg", "Image", "image/svg+xml", True),
    ]
    with patch.object(drive.gate, "SITE", sites.FANVUE):
        for url, rtype, mime, want in rows:
            check(drive.asset_wanted(url, rtype, mime) is want, f"fanvue asset_wanted {url}: != {want}", fails)
    print("assets: never media.fanvue.com under CAPTURE_SITE=fanvue")
    rows = [
        (LF_CDN + "styles-4HQ54RDL.css", "Stylesheet", "text/css", True),
        ("https://fonts.gstatic.com/s/roboto/v1/a.woff2", "Font", "font/woff2", True),
        *[(f"https://{h}.loyalfans.com/a.svg", "Image", "image/svg+xml", False) for h in ("public-cdn2", "lcm-cdn2", "cdn2")],
        (LF_CDN + "assets/logo.svg", "Image", "image/svg+xml", True),
        (LF_CDN + "main-QCYOUW2H.js", "Script", "text/javascript", False),
    ]
    with patch.object(drive.gate, "SITE", sites.LOYALFANS):
        for url, rtype, mime, want in rows:
            check(drive.asset_wanted(url, rtype, mime) is want, f"loyalfans asset_wanted {url}: != {want}", fails)
    for labels, want in ((None, False), (frozenset(), True)):
        with patch.object(drive.gate, "SITE", replace(sites.MYM, user_media_labels=labels)):
            url = sites.MYM.web_origin + "/site.css"
            check(drive.asset_wanted(url, "Stylesheet", "text/css") is want,
                  f"asset policy with user media labels {labels!r}", fails)


SNAP = {"html": "<html></html>", "theme": "light", "bundle_hash": "abc", "canvases": 2, "shadow_roots": 1,
        "iframes": 3}


def transfer_replies(snap: dict, href: str = "https://fansly.com/home") -> dict:
    data = snap["html"].encode()
    head = {k: v for k, v in snap.items() if k != "html"} | {"length": len(data), "href": href,
                                                             "sha256": hashlib.sha256(data).hexdigest()}
    return {drive.SAVE_HEAD_JS: head, drive.CLEAR_JS: True,
            **{drive.slice_js(o): {"offset": o, "data": base64.b64encode(data[o:o + drive.SLICE_BYTES]).decode()}
               for o in range(0, len(data), drive.SLICE_BYTES)}}


def save_args(*extra):
    return drive._verb_args("save", ["messages/thread/state-menu", "--state", "menu", "--opener", "button.more",
                                     "--settled", ".cdk-overlay-pane", *extra])


def meta_table(fails):
    a = save_args("--reset-key", "Escape", "--reset-gone", ".cdk-overlay-pane")
    entry = {"id": "messages/thread/state-menu", "kind": "state", "url": "/messages/{groupId}"}
    tab = "https://fansly.com/messages/111"
    m = drive.save_meta(entry, a, tab, None, SNAP | {"sheets": ["x"]}, "s1", 5.0)
    want = {"id": "messages/thread/state-menu", "kind": "state", "url": tab, "final_url": tab, "state": "menu",
            "opener": "button.more", "settled_selector": ".cdk-overlay-pane",
            "reset": {"key": "Escape", "gone": ".cdk-overlay-pane"}, "bundle_hash": "abc", "theme": "light",
            "session": "s1", "canvases": 2, "shadow_roots": 1, "iframes": 3, "saved_at": 5.0}
    check(m == want, f"meta of a State save: {m}", fails)
    redirect = {"url": "https://fansly.com/creator/stats/overview", "final_url": "https://fansly.com/creator/x"}
    m = drive.save_meta({"id": "creator/stats/overview", "kind": "page", "url": "/creator/stats/overview"},
                        save_args(), "https://fansly.com/creator/x", redirect, SNAP, "s1", 5.0)
    check(m["url"] == "https://fansly.com/creator/stats/overview" and m["final_url"] == "https://fansly.com/creator/x"
          and m["reset"] is None and m["kind"] == "page",
          f"a redirected page stores the nav URL as url and the tab as final_url: {m}", fails)
    m = drive.save_meta(entry, a, tab, {"url": "https://fansly.com/home", "final_url": "https://fansly.com/home"},
                        SNAP, "s1", 5.0)
    check(m["url"] == tab, f"an older nav to another page is not taken as a redirect: {m['url']}", fails)
    m = drive.save_meta(entry, save_args("--reset-click", "button.more", "--reset-gone", ".open"), tab, None,
                        SNAP, "s1", 5.0)
    check(m["reset"] == {"click": "button.more", "gone": ".open"}, f"meta of a click-reset State: {m['reset']}", fails)
    check(drive.save_args_refusal({"kind": "state"}, save_args("--reset-click", "button.more", "--reset-gone", ".open"))
          is None, "a click-reset State is allowed", fails)
    for extra in (["--reset-key", "Escape"], ["--reset-gone", ".x"], ["--reset-click", ".x"],
                  ["--reset-key", "Escape", "--reset-click", ".x", "--reset-gone", ".y"]):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                save_args(*extra)
            ok = False
        except SystemExit:
            ok = True
        check(ok, f"save {' '.join(extra)} alone is refused when parsing", fails)
    check(drive.save_args_refusal({"kind": "state"}, save_args()) is not None, "a State needs the reset flags", fails)
    check(drive.save_args_refusal({"kind": "page"}, save_args()) is None, "a page needs no reset", fails)
    got = drive.save_args_refusal({"kind": "state"}, save_args("--reset-key", "Enter", "--reset-gone", ".x"))
    check(got is not None and "Enter" in got, f"reset key Enter refused: {got!r}", fails)
    print("save_meta: every field, redirect, reset flags both or neither")


def save_roundtrip(fails):
    root = Path(tempfile.mkdtemp(dir=TMP.name))
    pages = root / "pages" / "messages" / "thread"
    entry = {"id": "messages/thread/state-menu", "kind": "state", "url": "/messages/{groupId}"}
    meta = drive.save_meta(entry, save_args("--reset-key", "Escape", "--reset-gone", ".cdk-overlay-pane"),
                           "https://fansly.com/messages/111", None, SNAP, "s1", 5.0)
    calls = []

    def closer(result):
        async def close():
            calls.append(result)
            check(not (pages / "state-menu.meta.json").exists(), "no meta before the State closed", fails)
            if isinstance(result, Exception):
                raise result
            return result
        return close

    def files():
        return sorted(p.name for p in pages.iterdir()) if pages.exists() else []

    for result in (False, None, RuntimeError("ws gone")):
        try:
            kept = asyncio.run(drive.finish_save(root, meta["id"], "<html></html>", b"png", meta, closer(result)))
        except RuntimeError:
            kept = "raised"
        check(kept in (False, "raised") and files() == [], f"failed reset {result!r} leaves no entry: {files()}", fails)
    kept = asyncio.run(drive.finish_save(root, meta["id"], "<html>1</html>", b"png", meta, closer(True)))
    check(kept is True and files() == ["state-menu.html", "state-menu.meta.json", "state-menu.png"],
          f"closed State kept, no temp files: {files()}", fails)
    got = json.loads((pages / "state-menu.meta.json").read_text())
    check(got.pop("sha256", None) is not None and got == meta, "meta keeps source fields and digests", fails)
    check((pages / "state-menu.png").read_bytes() == b"png", "png kept", fails)
    n = len(calls)
    page_meta = {**meta, "reset": None, "session": "s2"}
    kept = asyncio.run(drive.finish_save(root, meta["id"], "<html>2</html>", b"png2", page_meta, closer(False)))
    check(kept is True and len(calls) == n, "a save with no reset keeps its files without a reset", fails)
    got = json.loads((pages / "state-menu.meta.json").read_text())
    check(got["session"] == "s2" and (pages / "state-menu.html").read_text() == "<html>2</html>",
          "re-save replaces the entry", fails)
    print("save: kept only once the State closed, re-save replaces")


FA_CSS = "https://assets.fansly.com/fonts/fontawesome-pro-plus-7.2/css/all.min.css"
FA_FONTS = "https://assets.fansly.com/fonts/fontawesome-pro-plus-7.2/webfonts/"


def transfer_table(fails):
    data = "<html>naïve 😀 page</html>".encode()
    digest = hashlib.sha256(data).hexdigest()
    head = {"length": len(data), "sha256": digest}

    def sl(o, b):
        return {"offset": o, "data": base64.b64encode(b).decode()}
    good = [sl(0, data[:7]), sl(7, data[7:14]), sl(14, data[14:])]
    check(drive.reassemble(head, good) == data.decode(), "ordered slices reassemble to the page's bytes", fails)
    check(drive.reassemble({"length": 0, "sha256": hashlib.sha256(b"").hexdigest()}, []) == "", "empty", fails)
    rows = [
        ("short", head, good[:2], "read 14 of"),
        ("reordered", head, [good[1], good[0], good[2]], "out of order"),
        ("reordered, offsets relabelled", head,
         [sl(0, data[7:14]), sl(7, data[:7]), good[2]], "sha256"),
        ("hash mismatch", head | {"sha256": "0" * 64}, good, "sha256"),
        ("corrupted byte", head, [good[0], sl(7, b"X" + data[8:14]), good[2]], "sha256"),
        ("one byte over", head, [*good, sl(len(data), b"x")], "read"),
        ("slice read failed", head, [good[0], {"error": "gone"}, good[2]], "out of order"),
        ("slice not base64", head, [good[0], {"offset": 7, "data": "**"}, good[2]], "base64"),
        ("no length", {"sha256": digest}, good, "length"),
        ("bool length", {"length": True, "sha256": digest}, good, "length"),
        ("no sha256", {"length": len(data)}, good, "sha256"),
        ("not utf-8", {"length": 2, "sha256": hashlib.sha256(b"\xff\xfe").hexdigest()}, [sl(0, b"\xff\xfe")],
         "UTF-8"),
    ]
    for name, h, slices, want in rows:
        try:
            drive.reassemble(h, slices)
            got = None
        except drive.TransferRefused as e:
            got = str(e)
        check(got is not None and want in got, f"reassemble {name}: {got!r} lacks {want!r}", fails)

    entry = {"id": "home", "kind": "page", "url": "/home"}
    html = "<html><body>" + "x" * 40 + "</body></html>"
    png = base64.b64encode(b"png").decode()

    def run(tamper):
        root = make_root()
        with patch.object(drive, "SLICE_BYTES", 16):
            replies = transfer_replies(SNAP | {"html": html, "assets": []})
            tamper(replies)

            def routes(method, p):
                if method == "Runtime.evaluate":
                    e = p["expression"]
                    value = "https://fansly.com/home" if e == "location.href" else replies.get(e, True)
                    return {"result": {"value": value}}
                if method == "DOM.getDocument":
                    return {"root": {}}
                if method == "Page.captureScreenshot":
                    return {"data": png}
                return {}
            ws = FakeCDP(routes)
            a = drive._verb_args("save", ["home", "--state", "page", "--opener", "-", "--settled", "main",
                                          "--no-settle"])
            err = io.StringIO()
            with patch.object(drive, "_plan_entry", lambda i, r: entry), contextlib.redirect_stderr(err), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(drive.cmd_save(ws, a, root, "s1"))
        exprs = [m["params"]["expression"] for m in ws.sent if m["method"] == "Runtime.evaluate"]
        return rc, root, err.getvalue(), exprs

    rc, root, err, exprs = run(lambda r: None)
    slices = [e for e in exprs if e.startswith(drive.slice_js(0)[:20])]
    check(rc == 0 and (root / "pages" / "home.html").read_text() == html and len(slices) == 5
          and exprs.index(drive.SAVE_HEAD_JS) < exprs.index(slices[0])
          and exprs[exprs.index(slices[-1]) + 1] == drive.CLEAR_JS
          and slices == [drive.slice_js(o, 16) for o in range(0, 66, 16)],
          f"sliced save writes the reassembled page: {rc} {err!r} {len(slices)}", fails)

    def short(r):
        del r[drive.slice_js(48, 16)]

    def swap(r):
        a, b = drive.slice_js(0, 16), drive.slice_js(16, 16)
        r[a], r[b] = {**r[b], "offset": 0}, {**r[a], "offset": 16}

    def wrong_hash(r):
        r[drive.SAVE_HEAD_JS] = r[drive.SAVE_HEAD_JS] | {"sha256": "f" * 64}
    for name, tamper in (("short", short), ("reordered", swap), ("hash mismatch", wrong_hash)):
        rc, root, err, exprs = run(tamper)
        check(rc == 2 and "nothing written" in err and not (root / "pages").exists() and exprs[-1] == drive.CLEAR_JS,
              f"sliced save {name} is refused and writes nothing: {rc} {err!r}", fails)
    print("save transfer: ordered slices after an in-page length and sha256; a short, reordered or "
          "mismatched read writes nothing")


def save_url_recheck(fails):
    entry = {"id": "home", "kind": "page", "url": "/home"}
    home, login = "https://fansly.com/home", "https://fansly.com/login"

    def run(snap_href, hrefs):
        root = make_root()
        replies = transfer_replies(SNAP | {"assets": []}, href=snap_href)
        seq = iter(hrefs)

        def routes(method, p):
            if method == "Runtime.evaluate":
                e = p["expression"]
                return {"result": {"value": next(seq) if e == "location.href" else replies.get(e, True)}}
            if method == "DOM.getDocument":
                return {"root": {}}
            if method == "Page.captureScreenshot":
                return {"data": base64.b64encode(b"png").decode()}
            return {}
        a = drive._verb_args("save", ["home", "--state", "page", "--opener", "-", "--settled", "main", "--no-settle"])
        err = io.StringIO()
        with patch.object(drive, "_plan_entry", lambda i, r: entry), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = asyncio.run(drive.cmd_save(FakeCDP(routes), a, root, "s1"))
        return rc, root, err.getvalue()

    rc, root, err = run(home, [home] * 3)
    check(rc == 0 and (root / "pages" / "home.html").exists(), f"same URL throughout saves: {rc} {err!r}", fails)
    for name, snap_href, hrefs in (
            ("redirected to /login before the snapshot", login, [home, home, login]),
            ("redirected to /login before the screenshot", home, [home, home, login]),
            ("redirected away and back during the snapshot", login, [home, home, home])):
        rc, root, err = run(snap_href, hrefs)
        check(rc == 2 and "moved" in err and "nothing written" in err and not (root / "pages").exists(),
              f"save {name} is refused and writes nothing: {rc} {err!r}", fails)
    print("save: the URL read with the document and after the screenshot must be the checked URL")


def font_url_table(fails):
    rows = [
        ("double quoted", 'src:url("../webfonts/a.woff2") format("woff2")', [FA_FONTS + "a.woff2"]),
        ("single quoted", "src:url('../webfonts/a.woff2')", [FA_FONTS + "a.woff2"]),
        ("unquoted, spaces", "src:url( ../webfonts/a.woff2 )", [FA_FONTS + "a.woff2"]),
        ("absolute", "src:url(https://assets.fansly.com/f/b.woff2)", ["https://assets.fansly.com/f/b.woff2"]),
        ("protocol relative", "src:url(//assets.fansly.com/f/b.woff2)", ["https://assets.fansly.com/f/b.woff2"]),
        ("query kept, fragment dropped", "src:url(../webfonts/a.woff2?v=7#x)", [FA_FONTS + "a.woff2?v=7"]),
        ("upper case extension", "src:url(../webfonts/A.WOFF2)", [FA_FONTS + "A.WOFF2"]),
        ("woff, ttf, otf kept; eot and svg dropped",
         "src:url(a.woff) format('woff'),url(a.ttf),url(a.eot?#iefix),url(a.svg#fa),url(b.OTF)",
         [FA_CSS.rsplit("/", 1)[0] + "/" + f for f in ("a.woff", "a.ttf", "b.OTF")]),
        ("root-relative ttf", "@font-face{src:url(/fonts/Inter.ttf) format('truetype')}",
         ["https://assets.fansly.com/fonts/Inter.ttf"]),
        ("data uri ignored", "src:url(data:font/woff2;base64,AAAA) format('woff2')", []),
        ("quoted data uri ignored", 'src:url("data:font/woff2;base64,d09GMg==")', []),
        ("duplicates once", "src:url(../webfonts/a.woff2);src:url('../webfonts/a.woff2')", [FA_FONTS + "a.woff2"]),
        ("order kept", "url(../webfonts/b.woff2) url(../webfonts/a.woff2)", [FA_FONTS + "b.woff2", FA_FONTS + "a.woff2"]),
        ("non-http resolution dropped", "src:url(javascript:x.woff2)", []),
        ("none", "a{color:red}", []),
    ]
    for name, css, want in rows:
        got = drive.css_font_urls(css, FA_CSS)
        check(got == want, f"css_font_urls {name}: {got}", fails)
    print("css_font_urls: url() refs resolved against the stylesheet, woff2/woff/ttf/otf, no data:")


class FakeCDP:
    def __init__(self, routes):
        self.routes, self.sent, self.inbox = routes, [], []

    async def send(self, raw):
        m = json.loads(raw)
        self.sent.append(m)
        got = self.routes(m["method"], m.get("params") or {})
        reply = {"id": m["id"], "error": got["error"]} if "error" in got else {"id": m["id"], "result": got}
        self.inbox.append(json.dumps(reply))

    async def recv(self):
        return self.inbox.pop(0)


def save_after_navigation(fails):
    entry = {"id": "messages/thread/state-menu", "kind": "state", "url": "/messages/{groupId}"}
    urls = iter(("https://fansly.com/messages/111", "https://fansly.com/home"))

    def routes(method, params):
        expr = params["expression"]
        if expr == "location.href":
            value = next(urls)
        elif expr == drive.SNAPSHOT_JS:
            value = {**SNAP, "theme": "dark"}
        else:
            value = True
        return {"result": {"value": value}}

    ws = FakeCDP(routes)
    err = io.StringIO()
    with patch.object(drive, "load_plan", return_value=[entry]), contextlib.redirect_stderr(err):
        result = asyncio.run(drive.cmd_save(ws, save_args("--reset-key", "Escape", "--reset-gone", ".menu", "--no-settle"),
                                            make_root(), "s1"))
    check(result == 2 and "the tab is on fansly.com/home" in err.getvalue(),
          f"save refuses navigation while settling: {err.getvalue()}", fails)


def assets_roundtrip(fails):
    import base64
    root = Path(tempfile.mkdtemp(dir=TMP.name))
    old_css = "https://assets.fansly.com/old/site.css"
    old_rel = drive.asset_file(old_css)
    (root / old_rel).parent.mkdir(parents=True)
    (root / old_rel).write_text("@font-face{src:url(fonts/old.woff2)}@font-face{src:url(fonts/have.woff2)}")
    have = "https://assets.fansly.com/old/fonts/have.woff2"
    (root / drive.asset_file(have)).parent.mkdir(parents=True, exist_ok=True)
    (root / drive.asset_file(have)).write_bytes(b"HAVE")
    for sid, passed in (("s0", True), ("sx", False)):
        (root / "sessions" / sid).mkdir(parents=True)
        (root / "sessions" / sid / "audit.json").write_text(
            json.dumps({"session": sid, "site": "fansly", "passed": passed}))
    (root / drive.asset_file(FA_CSS)).parent.mkdir(parents=True, exist_ok=True)
    (root / drive.asset_file(FA_CSS)).write_text("failed-session bytes")
    (root / "assets.json").write_text(json.dumps([
        {"url": old_css, "file": old_rel, "session": "s0"},
        {"url": have, "file": drive.asset_file(have), "session": "s0"},
        {"url": FA_CSS, "file": drive.asset_file(FA_CSS), "session": "sx"},
    ]))
    fa = ("@font-face{src:url(../webfonts/fa-solid-900.woff2) format('woff2'),url(../webfonts/fa-solid-900.ttf)}"
          "@font-face{src:url('../webfonts/fa-gone.woff2')}@font-face{src:url(../webfonts/fa-404.woff2)}"
          "@font-face{src:url(https://cdn3.fansly.com/x/user.woff2)}")
    tree = {"frameTree": {"frame": {"id": "F1"}, "resources": [
        {"url": FA_CSS, "type": "Stylesheet", "mimeType": "text/css"},
        {"url": "https://assets.fansly.com/broken.css", "type": "Stylesheet", "mimeType": "text/css"},
    ]}}
    streams = {"s1": [{"data": base64.b64encode(b"wOF2").decode(), "base64Encoded": True, "eof": False},
                      {"data": "xyz", "eof": True}],
               "s2": [{"data": base64.b64encode(b"OLD").decode(), "base64Encoded": True, "eof": True}],
               "s4": [{"data": "TTF", "eof": True}]}
    by_url = {FA_FONTS + "fa-solid-900.woff2": "s1", "https://assets.fansly.com/old/fonts/old.woff2": "s2",
              FA_FONTS + "fa-solid-900.ttf": "s4"}

    def routes(method, p):
        if method == "Page.getResourceTree":
            return tree
        if method == "Page.getResourceContent":
            if p["url"] == FA_CSS:
                return {"content": fa, "base64Encoded": False}
            return {"error": {"code": -32000, "message": "No resource with given URL found"}}
        if method == "Network.loadNetworkResource":
            if p["url"] == FA_FONTS + "fa-404.woff2":
                return {"resource": {"success": True, "httpStatusCode": 404, "stream": "s3"}}
            if p["url"] in by_url:
                return {"resource": {"success": True, "httpStatusCode": 200, "stream": by_url[p["url"]]}}
            return {"resource": {"success": False, "netError": -6, "netErrorName": "net::ERR_FILE_NOT_FOUND"}}
        if method == "IO.read":
            return streams[p["handle"]].pop(0)
        if method == "IO.close":
            return {}
        return {"error": {"code": -32601, "message": f"unexpected {method}"}}

    ws = FakeCDP(routes)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(ws, root, "s1"))
    check(rc == 1, f"assets exits non-zero when a wanted asset failed: {rc}", fails)
    check(out.getvalue().strip() == "assets: 4 new, 6 total, 3 failed", f"assets summary: {out.getvalue()!r}", fails)
    rows = json.loads((root / "assets.json").read_text())
    urls = [r["url"] for r in rows]
    check(urls == [old_css, have, FA_CSS, "https://assets.fansly.com/old/fonts/old.woff2",
                   FA_FONTS + "fa-solid-900.woff2", FA_FONTS + "fa-solid-900.ttf"], f"assets rows: {urls}", fails)
    check(all(r["session"] == "s1" and r["file"] == drive.asset_file(r["url"]) for r in rows[2:]),
          f"new rows carry session and file: {rows[2:]}", fails)
    check((root / drive.asset_file(FA_CSS)).read_text() == fa,
          "a stylesheet first seen in a failed session is re-recorded and its bytes replaced", fails)
    check((root / drive.asset_file(FA_FONTS + "fa-solid-900.woff2")).read_bytes() == b"wOF2xyz",
          "font stream read to eof, base64 and text chunks", fails)
    check((root / drive.asset_file("https://assets.fansly.com/old/fonts/old.woff2")).read_bytes() == b"OLD",
          "font of a stylesheet already on disk fetched", fails)
    loads = [m["params"] for m in ws.sent if m["method"] == "Network.loadNetworkResource"]
    check([x["url"] for x in loads] == ["https://assets.fansly.com/broken.css",
                                        "https://assets.fansly.com/old/fonts/old.woff2", FA_FONTS + "fa-solid-900.woff2", FA_FONTS + "fa-solid-900.ttf",
                                        FA_FONTS + "fa-gone.woff2", FA_FONTS + "fa-404.woff2"],
          f"fonts fetched: no user media, none already saved: {[x['url'] for x in loads]}", fails)
    check(all(x["frameId"] == "F1" and x["options"] == {"disableCache": False, "includeCredentials": False}
              for x in loads), f"loadNetworkResource on the main frame without credentials: {loads}", fails)
    closed = [m["params"]["handle"] for m in ws.sent if m["method"] == "IO.close"]
    check(closed == ["s2", "s1", "s4", "s3"], f"every stream closed: {closed}", fails)
    lines = err.getvalue().splitlines()
    check(len(lines) == 3 and "broken.css" in lines[0] and "ERR_FILE_NOT_FOUND" in lines[1] and "404" in lines[2],
          f"each failure printed: {lines}", fails)
    clean = Path(tempfile.mkdtemp(dir=TMP.name))
    one = {"frameTree": {"frame": {"id": "F1"}, "resources": [
        {"url": "https://assets.fansly.com/ok.css", "type": "Stylesheet", "mimeType": "text/css"}]}}
    ws = FakeCDP(lambda method, p: one if method == "Page.getResourceTree" else {"content": "a{}"})
    with contextlib.redirect_stdout(io.StringIO()):
        rc = asyncio.run(drive.cmd_assets(ws, clean, "s1"))
    check(rc == 0, f"assets with no failure exits 0: {rc}", fails)
    late = Path(tempfile.mkdtemp(dir=TMP.name))
    font = FA_FONTS + "late.woff2"
    two = {"frameTree": {"frame": {"id": "F1"}, "resources": [
        {"url": font, "type": "Font", "mimeType": "font/woff2"},
        {"url": FA_CSS, "type": "Stylesheet", "mimeType": "text/css"}]}}

    def late_routes(method, p):
        if method == "Page.getResourceTree":
            return two
        if method == "Page.getResourceContent":
            return ({"content": "a{}"} if p["url"] == FA_CSS else
                    {"error": {"code": -32000, "message": "No resource with given URL found"}})
        if method == "Network.loadNetworkResource":
            return {"resource": {"success": True, "httpStatusCode": 200, "stream": "l"}}
        return {"data": "LATE", "eof": True} if method == "IO.read" else {}
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(FakeCDP(late_routes), late, "s1"))
    check(rc == 0 and out.getvalue().strip() == "assets: 2 new, 2 total, 0 failed" and not err.getvalue()
          and (late / drive.asset_file(font)).read_bytes() == b"LATE",
          f"a font the tree could not give and no stylesheet names is fetched, no failure: {rc} {out.getvalue()!r}",
          fails)
    cleared = Path(tempfile.mkdtemp(dir=TMP.name))
    two["frameTree"]["resources"][0]["failed"] = True

    def cleared_routes(method, p):
        return ({"content": "@font-face{src:url(../webfonts/late.woff2)}"} if method == "Page.getResourceContent"
                else late_routes(method, p))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(FakeCDP(cleared_routes), cleared, "s1"))
    check(rc == 0 and out.getvalue().strip() == "assets: 2 new, 2 total, 0 failed" and not err.getvalue(),
          f"a font whose load failed but its stylesheet's fetch did not is no failure: {rc} {out.getvalue()!r}", fails)
    print("assets: stylesheet fonts fetched over the network, failures counted and exit non-zero")


def assets_failures(fails):
    root = make_root()
    base = "https://assets.fansly.com/f/"
    secret, sig = "test-only-1234567890abcdef", "sigvalue0123456789abcdef"
    css = "https://assets.fansly.com/f/site.css"
    gone = base + "gone.woff2"
    (root / "sessions" / "s1" / "audit.json").write_text(json.dumps({"session": "s1", "site": "fansly", "passed": True}))
    (root / "assets.json").write_text(json.dumps([{"url": gone, "file": drive.asset_file(gone), "session": "s1"}]))
    sheet = (f"@font-face{{src:url(gone.woff2)}}@font-face{{src:url(empty.woff2)}}"
             f"@font-face{{src:url(tok.ttf?token={secret}&sig={sig})}}")
    tree = {"frameTree": {"frame": {"id": "F1"}, "resources": [
        {"url": css, "type": "Stylesheet", "mimeType": "text/css"},
        {"url": base + "failed.ttf", "type": "Font", "mimeType": "font/ttf", "failed": True},
        {"url": base + "canceled.woff2", "type": "Font", "mimeType": "font/woff2", "canceled": True},
        {"url": base + "zero.otf", "type": "Font", "mimeType": "font/otf"},
        {"url": base + f"err.woff?sig={sig}", "type": "Font", "mimeType": "font/woff"},
    ]}}
    streams = {"g": [{"data": "GONE", "eof": True}], "e": [{"data": "", "eof": True}]}

    def routes(method, p):
        if method == "Page.getResourceTree":
            return tree
        if method == "Page.getResourceContent":
            if p["url"] == css:
                return {"content": sheet}
            if p["url"].startswith(base + "err.woff"):
                return {"error": {"code": -32000, "message": f"failed {p['url']} Bearer {secret}"}}
            return {"content": "", "base64Encoded": True}
        if method == "Network.loadNetworkResource":
            if p["url"] == gone:
                return {"resource": {"success": True, "httpStatusCode": 200, "stream": "g"}}
            if p["url"] == base + "empty.woff2":
                return {"resource": {"success": True, "httpStatusCode": 200, "stream": "e"}}
            return {"resource": {"success": True, "httpStatusCode": 403}}
        if method == "IO.read":
            return streams[p["handle"]].pop(0)
        return {}

    ws = FakeCDP(routes)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(ws, root, "s1"))
    rows = [r["url"] for r in json.loads((root / "assets.json").read_text())]
    check(rc == 1 and out.getvalue().strip() == "assets: 2 new, 2 total, 6 failed",
          f"failed, canceled, empty and erroring fonts fail the step: {rc} {out.getvalue()!r}", fails)
    check(rows == [css, gone] and (root / drive.asset_file(gone)).read_bytes() == b"GONE",
          f"an indexed font missing on disk is fetched again, its stale row replaced; no empty font kept: {rows}",
          fails)
    for name in ("failed.ttf", "canceled.woff2", "zero.otf", "empty.woff2"):
        check(not (root / drive.asset_file(base + name)).exists(), f"{name} not written", fails)
    asked = [m["params"]["url"] for m in ws.sent if m["method"] == "Page.getResourceContent"]
    check(base + "failed.ttf" not in asked and base + "canceled.woff2" not in asked,
          f"a failed or canceled resource is not read: {asked}", fails)
    loads = [m["params"]["url"] for m in ws.sent if m["method"] == "Network.loadNetworkResource"]
    check(not any("err.woff" in u for u in loads), f"only a resource the page lost is fetched, not one that failed to read: {loads}", fails)
    log = err.getvalue()
    said = next((ln for ln in log.splitlines() if "err.woff" in ln), "")
    check("-32000" in said and "Bearer" in said, f"the read error itself is printed: {said!r}", fails)
    check(len(log.splitlines()) == 6 and secret not in log and sig not in log and "tok.ttf" in log
          and "err.woff" in log, f"failure lines name the file, never a query value or token: {log!r}", fails)
    check(drive.log_url(f"https://u:pw@a.example/x.ttf?token={secret}#f") == "https://a.example/x.ttf?{query}",
          f"log_url drops credentials, query and fragment: {drive.log_url('https://u:pw@a.example/x.ttf?q=1')}", fails)
    print("assets: failed, canceled or empty fonts fail; a missing indexed file is refetched; logs carry no query")


def error_page_table(fails):
    url, page = FA_FONTS + "late.woff2", "<!DOCTYPE html><html><body>Sign in</body></html>"
    svg = '<?xml version="1.0"?><!DOCTYPE svg PUBLIC "x" "y"><svg><title>t</title></svg>'
    for name, headers, body, ok in (
            ("an html type", {"Content-Type": "text/html; charset=utf-8"}, "wOF2", False), ("an html type in capitals", {"content-type": "TEXT/HTML"}, "wOF2", False),
            ("a json type", {"content-type": "application/json"}, "wOF2", False), ("a page typed as a font", {"content-type": "font/woff2"}, page, False),
            ("a page, no headers", None, page, False), ("a page after a BOM and space", None, "\ufeff\n " + page.lower(), False),
            ("a page after a comment", None, "<!-- edge --><html lang='en'>", False), ("xhtml", None, '<?xml version="1.0"?>\n<html>', False),
            ("a json error", None, ' {"error": "denied"}', False),
            ("a font", {"content-type": "font/woff2"}, "wOF2", True), ("a font, no headers", None, "wOF2", True), ("an svg", None, svg, True),
            ("css naming html", {"content-type": "text/css"}, "html{color:red}", True), ("css on an attribute", None, "[hidden]{color:red}", True)):
        closed = []

        def routes(method, p):
            if method == "Network.loadNetworkResource":
                return {"resource": {"success": True, "httpStatusCode": 200, "stream": "x", **({"headers": headers} if headers else {})}}
            if method == "IO.close":
                closed.append(p["handle"])
            return {"data": body, "eof": True} if method == "IO.read" else {}
        try:
            got = asyncio.run(drive.fetch_resource(FakeCDP(routes), "F1", url)) == body.encode()
        except RuntimeError as e:
            got = False if "not an asset" in str(e) else e
        check(got is ok and closed == ["x"], f"fetched asset, {name}: {got} {closed}", fails)
    root = make_root()
    tree = {"frameTree": {"frame": {"id": "F1"}, "resources": [{"url": url, "type": "Font", "mimeType": "font/woff2"}]}}
    lost = {"error": {"code": -32000, "message": "No resource with given URL found"}}
    ws = FakeCDP(lambda m, p: {"Page.getResourceTree": tree, "Page.getResourceContent": lost, "IO.read": {"data": page, "eof": True},
                               "Network.loadNetworkResource": {"resource": {"success": True, "httpStatusCode": 200, "stream": "x"}}}.get(m, {}))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(ws, root, "s1"))
    check(rc == 1 and "not an asset" in err.getvalue() and not (root / drive.asset_file(url)).exists(),
          f"an error page is a failed asset, never kept: {rc} {out.getvalue()!r} {err.getvalue()!r}", fails)
    print("assets: an html or json answer is refused on its type or body")


def assets_stale_and_cached(fails):
    root = make_root()
    base = "https://assets.fansly.com/f/"
    a, c, z, e = base + "a.woff2", base + "c.woff2", base + "z.woff2", base + "e.css"
    (root / "sessions" / "s0").mkdir()
    (root / "sessions" / "s0" / "audit.json").write_text(json.dumps({"session": "s0", "site": "fansly", "passed": True}))
    for url, data in ((c, b"CACHED"), (z, b"")):
        (root / drive.asset_file(url)).parent.mkdir(parents=True, exist_ok=True)
        (root / drive.asset_file(url)).write_bytes(data)
    (root / "assets.json").write_text(json.dumps([{"url": u, "file": drive.asset_file(u), "session": "s0"}
                                                  for u in (a, c, z)]))
    tree = {"frameTree": {"frame": {"id": "F1"}, "resources": [
        {"url": a, "type": "Font", "mimeType": "font/woff2"},
        {"url": c, "type": "Font", "mimeType": "font/woff2", "failed": True},
        {"url": z, "type": "Font", "mimeType": "font/woff2"},
        {"url": e, "type": "Stylesheet", "mimeType": "text/css"}]}}
    content = {a: "A", z: "Z", e: ""}

    def routes(method, p):
        return tree if method == "Page.getResourceTree" else {"content": content[p["url"]]}
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.cmd_assets(FakeCDP(routes), root, "s2"))
    rows = [(r["url"], r["session"]) for r in json.loads((root / "assets.json").read_text())]
    check(rc == 1 and out.getvalue().strip() == "assets: 2 new, 3 total, 1 failed" and "c.woff2" not in err.getvalue()
          and "e.css" in err.getvalue(),
          f"an empty stylesheet fails the step; a cached font cancelled in this page does not: {rc} "
          f"{out.getvalue()!r} {err.getvalue()!r}", fails)
    check(rows == [(c, "s0"), (a, "s2"), (z, "s2")] and (root / drive.asset_file(z)).read_bytes() == b"Z"
          and not (root / drive.asset_file(e)).exists(),
          f"a refetched or zero-byte cached asset replaces its stale row; no empty stylesheet kept: {rows}", fails)
    (root / "sessions" / "s2").mkdir(exist_ok=True)
    (root / "sessions" / "s2" / "audit.json").write_text(
        json.dumps({"session": "s2", "site": "fansly", "passed": False}))
    got = [x["url"] for x in mirror.build_manifest(root, GOOD_PLAN, mirror.read_audits(root))["assets"]]
    check(got == [c], f"bytes refetched in a failed session never pass as a passed session's asset: {got}", fails)
    print("assets: refetch replaces stale provenance; cached failed, zero-byte or empty assets never pass")


def log_redaction_table(fails):
    handle, uuid = "testcreator", "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
    ids = [{"role": "creator", "username": handle, "displayName": "T", "accountId": uuid.upper()}]
    fv = sites.FANVUE.web_origin
    for name, url, want in (
            ("bare encoded query key", fv + "/home?%40testcreator%0aevil%3dvalue", fv + "/home?{other:23}=*"),
            ("known username as query key", fv + "/home?testcreator=1&tab=x", fv + "/home?tab=*&{username}=*"),
            ("known UUID account id in the path", fv + f"/messages/creator/{uuid}", fv + "/messages/creator/{id}"),
            ("/@handle and userinfo", fv.replace("://", "://u:pw@") + "/@testcreator", fv + "/@{username}"),
            ("not a web url", "about:blank", "about:blank")):
        got = drive.nav_line(url, ids)
        check(got == want and "\n" not in got, f"nav_line {name}: {got!r} != {want!r}", fails)
    for url, want in (("https://static.fanvue.com/@testcreator/logo.svg?sig=abc", "https://static.fanvue.com/@{username}/logo.svg?{query}"),
                      (f"https://static.fanvue.com/u/{uuid}/a.css", "https://static.fanvue.com/u/{id}/a.css"),
                      ("https://static.fanvue.com/testcreator/a.css", "https://static.fanvue.com/{username}/a.css")):
        got = drive.log_url(url, ids)
        check(got == want, f"log_url {url}: {got!r} != {want!r}", fails)
    err = drive.log_error(RuntimeError("failed https://static.fanvue.com/@testcreator/x.woff2?sig=1"), ids)
    check(handle not in err and "sig=1" not in err, f"log_error redacts embedded URLs: {err!r}", fails)

    root = make_root()
    (root / "sessions" / "s1" / "identities.json").write_text(json.dumps(ids))
    plan = [{"id": "profile", "kind": "page", "url": "/@{username}"}]
    with patch.object(drive.gate, "SITE", sites.FANVUE), patch.object(mirror, "WEB_ORIGIN", fv), \
            patch.object(drive, "load_plan", return_value=plan):
        entry = drive._plan_entry("profile", root)
        for name, tab in (("redirected to /login", fv + "/login"),
                          ("wrong page under the handle", fv + "/@testcreator/posts"),
                          ("wrong page at a known id", fv + f"/messages/{uuid}"),
                          ("other origin with userinfo", "https://u:secretpw@evil.example/@testcreator")):
            got = drive.save_allowed(entry, tab, None, ids) or ""
            check(got and handle not in got.lower() and uuid not in got.lower() and "secretpw" not in got
                  and "/@{username}" in got, f"save refusal {name} names no identity: {got!r}", fails)
        got = drive.nav_refusal("https://u:secretpw@evil.example/home", [])
        check(got and "secretpw" not in got and "evil.example" in got, f"nav refusal drops userinfo: {got!r}", fails)

        targets = [{"title": "testcreator | Fanvue", "url": fv + "/@testcreator?token=abc&u=testcreator"}]
        out = io.StringIO()
        with patch.object(drive, "page_targets", return_value=targets), patch.dict(os.environ, {"PORT": "9999"}), \
                patch.object(sys, "argv", ["drive.py", "list", "--root", str(make_root(ports=False))]), \
                patch.object(drive.store, "known_identities", return_value=ids), contextlib.redirect_stdout(out):
            rc = asyncio.run(drive.main())
        check(rc == 0 and handle not in out.getvalue() and "abc" not in out.getvalue() and "@{username}" in out.getvalue(),
              f"list prints titles and URLs redacted: {rc} {out.getvalue()!r}", fails)
    print("rig logs: nav, list, save refusals and asset errors print no handle, known id, query value or userinfo")


CREATOR_HTML = ('<html><body><a href="/home">h</a><a href="https://fansly.com/settings/account">s</a>'
                '<a href="/explore/x">e</a><a href="https://other.example/x">o</a>'
                '<a href="/creator/coperformers/123">c</a><a href="/creator/old-alias">a</a>{extra}</body></html>')


class ManifestRoot:
    def __init__(self, sessions=None, idents=None, skipped=True, extra_link="", settings_html="<html></html>",
                 drop=()):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        sessions = sessions or {"s1": True}
        for sid, passed in sessions.items():
            d = self.root / "sessions" / sid
            d.mkdir(parents=True)
            if passed is not None:
                (d / "audit.json").write_text(json.dumps({"session": sid, "site": "fansly", "passed": passed}))
        ids = idents if idents is not None else [
            {"role": "creator", "username": USERNAME, "displayName": "Planted Creator", "accountId": 900000000000000001},
            {"role": "fan", "username": "plantedfan", "displayName": "Fan", "accountId": "123456789012345678"}]
        (self.root / "sessions" / "s1" / "identities.json").write_text(json.dumps(ids))
        saves = [("home", "page", "https://fansly.com/home", "<html><a href='/nowhere'>x</a></html>"),
                 ("home/state-menu", "menu", "https://fansly.com/home", "<html></html>"),
                 ("creator", "page", "https://fansly.com/creator/old-alias", CREATOR_HTML.format(extra=extra_link)),
                 ("settings/account", "page", "https://fansly.com/settings/account", settings_html)]
        for pid, st, url, html in saves:
            if pid not in drop:
                self.save(pid, st, url, html, "s1")
        if skipped:
            (self.root / "skipped.json").write_text(json.dumps([
                {"id": "creator/coperformers/detail", "reason": "none on the account", "tried": ["a.coperf"],
                 "session": "s1"},
                {"id": "home", "reason": "not optional", "tried": ["x"], "session": "s1"}]))
        (self.root / "static" / "assets.fansly.com").mkdir(parents=True)
        (self.root / "static" / "assets.fansly.com" / "a.css").write_text("body{}")
        (self.root / "assets.json").write_text(json.dumps([
            {"url": "https://assets.fansly.com/a.css", "file": "static/assets.fansly.com/a.css", "session": "s1"},
            {"url": "https://assets.fansly.com/b.css", "file": "static/../../outside.css", "session": "s1"}]))

    def save(self, pid, st, url, html, sid, bundle="abc"):
        final = "https://fansly.com/creator" if pid == "creator" else url
        meta = {"id": pid, "url": url, "final_url": final, "state": st, "opener": "button" if st != "page" else None,
                "settled_selector": "body", "reset": None, "bundle_hash": bundle, "theme": "light",
                "session": sid, "canvases": 1, "shadow_roots": 0, "iframes": 0}
        drive.commit_save(drive.stage_save(self.root, pid, html, b"png", meta), keep=True)

    def build(self):
        return mirror.build_manifest(self.root, GOOD_PLAN, mirror.read_audits(self.root))


def manifest_table(fails):
    r = ManifestRoot()
    m = r.build()
    check(m["complete"] is True and m["audit"]["passed"] is True,
          f"complete fixture: complete={m['complete']} missing={m['missing']} links={m['uncovered_links']}", fails)
    check(sorted(e["id"] for e in m["entries"]) == ["creator", "home", "home/state-menu", "settings/account"],
          f"entries: {[e['id'] for e in m['entries']]}", fails)
    check([s["id"] for s in m["skipped"]] == ["creator/coperformers/detail"],
          f"skipped[] holds only optional, uncaptured ids: {m['skipped']}", fails)
    check(not set(s["id"] for s in m["skipped"]) & set(e["id"] for e in m["entries"]), "skipped apart", fails)
    check(m["assets"] == [{"url": "https://assets.fansly.com/a.css", "file": "static/assets.fansly.com/a.css"}],
          f"assets[] inside the root only: {m['assets']}", fails)
    for e in m["entries"]:
        check(e["file"] == f"pages/{e['id']}.html" and (r.root / e["file"]).is_file(), f"entry file {e['file']}", fails)
        check(set(e) >= {"kind", "url", "final_url", "state", "opener", "settled_selector", "reset", "bundle_hash",
                         "theme", "session", "canvases", "shadow_roots", "iframes", "meta", "png"},
              f"entry fields {sorted(e)}", fails)
    check(all(isinstance(i["accountId"], str) for i in m["identities"]) and
          {i["role"] for i in m["identities"]} == {"creator", "fan"}, f"identities: {m['identities']}", fails)
    check(m["identities"][0]["accountId"] == "900000000000000001", "account id kept exactly as a string", fails)
    check(m["bundle_hash"] == "abc" and m["theme"] == "light", "shared bundle hash and theme", fails)
    check(next(e for e in m["entries"] if e["id"] == "home/state-menu")["kind"] == "state", "state kind", fails)

    r = ManifestRoot(sessions={"s1": True, "s2": False, "s3": None})
    r.save("creator/coperformers/detail", "page", "https://fansly.com/creator/coperformers/5", "<html></html>", "s2")
    r.save("profile-extra", "page", "https://fansly.com/x", "<html></html>", "s3")
    m = r.build()
    check(m["unaudited"] == ["creator/coperformers/detail", "profile-extra"]
          and "creator/coperformers/detail" not in {e["id"] for e in m["entries"]},
          f"unpassed and unaudited sessions' saves listed unaudited, not entries: {m['unaudited']}", fails)
    check({s["id"]: s["verdict"] for s in m["audit"]["sessions"]} == {"s1": "pass", "s2": "fail", "s3": "unaudited"},
          f"audit.sessions verdicts: {m['audit']['sessions']}", fails)

    r = ManifestRoot(sessions={"s1": True, "s2": False, "s3": None})
    rows = json.loads((r.root / "assets.json").read_text())
    for sid in ("s2", "s3"):
        (r.root / "static" / "assets.fansly.com" / f"{sid}.css").write_text("body{}")
        rows.append({"url": f"https://assets.fansly.com/{sid}.css", "file": f"static/assets.fansly.com/{sid}.css",
                     "session": sid})
    rows.append({"url": "https://assets.fansly.com/nosession.css", "file": "static/assets.fansly.com/a.css"})
    (r.root / "assets.json").write_text(json.dumps(rows))
    m = r.build()
    check([a["url"] for a in m["assets"]] == ["https://assets.fansly.com/a.css"],
          f"a stylesheet seen only in a failed, unaudited or unnamed session is not an asset: {m['assets']}", fails)

    good_skip = {"id": "creator/coperformers/detail", "reason": "none on the account", "tried": ["a.coperf"],
                 "session": "s1"}
    for name, bad, error in (("empty reason", {"reason": ""}, "empty reason"),
                             ("blank reason", {"reason": "  "}, "empty reason"),
                             ("no reason key", {"reason": None}, "empty reason"),
                             ("no tried opener", {"tried": []}, "no tried opener"),
                             ("blank tried opener", {"tried": [" "]}, "no tried opener"),
                             ("tried not a list", {"tried": "a.coperf"}, "no tried opener"),
                             ("reason not a string", {"reason": True}, "empty reason"),
                             ("tried only null", {"tried": [None]}, "no tried opener"),
                             ("tried only non-strings", {"tried": [True, 1]}, "no tried opener"),
                             ("tried true", {"tried": True}, "no tried opener")):
        r = ManifestRoot()
        (r.root / "skipped.json").write_text(json.dumps([{**good_skip, **bad}]))
        m = r.build()
        check(m["complete"] is False and m["audit"]["passed"] is False
              and "creator/coperformers/detail" in m["missing"] and m["skipped"] == []
              and m["invalid_skips"] == [f"creator/coperformers/detail: {error}"],
              f"skip with {name} leaves the manifest incomplete with a named error: complete={m['complete']} "
              f"invalid_skips={m.get('invalid_skips')} missing={m['missing']}", fails)
    m = ManifestRoot().build()
    check(m["invalid_skips"] == [], f"a reasoned skip with a tried opener is not an error: {m['invalid_skips']}", fails)
    for name, sid in (("a failed session", "s2"), ("an unaudited session", "s3"), ("no session", None)):
        r = ManifestRoot(sessions={"s1": True, "s2": False, "s3": None})
        (r.root / "skipped.json").write_text(json.dumps([{**good_skip, "session": sid}]))
        m = r.build()
        check(m["complete"] is False and m["skipped"] == [] and "creator/coperformers/detail" in m["missing"]
              and m["invalid_skips"] == ["creator/coperformers/detail: skipped in a session that did not pass"],
              f"a skip from {name} does not count: complete={m['complete']} skipped={m['skipped']} "
              f"invalid={m['invalid_skips']}", fails)

    r = ManifestRoot()
    r.save("not-a-plan-id", "page", "https://fansly.com/x", "<html></html>", "s1")
    (r.root / "pages" / "home.meta.json").write_text(json.dumps(
        {**json.loads((r.root / "pages" / "home.meta.json").read_text()), "state": "menu"}))
    m = r.build()
    check("not-a-plan-id" not in {e["id"] for e in m["entries"]} and m["not_in_plan"] == ["not-a-plan-id"],
          f"a passed save whose id is not in the plan is left out and listed: {m.get('not_in_plan')}", fails)
    check(next(e for e in m["entries"] if e["id"] == "home")["kind"] == "page",
          "kind comes from the plan, never guessed from the meta", fails)
    check(m["complete"] is True, "a stray non-plan save does not change complete", fails)

    r = ManifestRoot(sessions={"s1": True, "s2": False})
    r.save("home", "page", "https://fansly.com/home", "<html>old</html>", "s2")
    r.save("home", "page", "https://fansly.com/home", "<html>new</html>", "s1")
    m = r.build()
    homes = [e for e in m["entries"] if e["id"] == "home"]
    check(len(homes) == 1 and homes[0]["session"] == "s1" and "home" not in m["unaudited"]
          and homes[0].get("sha256", {}).get("file") == hashlib.sha256(b"<html>new</html>").hexdigest(),
          f"a re-saved entry keeps only the latest: {homes} unaudited={m['unaudited']}", fails)

    for ext, changed in (("html", b"<html>new</html>"), ("png", b"new screenshot")):
        r = ManifestRoot()
        (r.root / "pages" / f"home.{ext}").write_bytes(changed)
        m = r.build()
        check(not m["complete"] and "home" in m["missing"],
              f"interrupted {ext} replacement cannot inherit a passing audit", fails)

    variants = [
        ("missing non-optional entry", dict(drop=("settings/account",))),
        ("optional neither captured nor skipped", dict(skipped=False)),
        ("missing fan identity", dict(idents=[{"role": "creator", "username": USERNAME, "displayName": "P",
                                               "accountId": "1"}])),
        ("uncovered Creator Hub link", dict(extra_link='<a href="/creator/brand-new">n</a>')),
        ("uncovered settings link", dict(settings_html='<html><a href="/settings/brand-new">n</a></html>')),
    ]
    for name, kw in variants:
        m = ManifestRoot(**kw).build()
        check(m["complete"] is False and m["audit"]["passed"] is False, f"{name} leaves complete false", fails)
    m = ManifestRoot(extra_link='<a href="/creator/brand-new">n</a>').build()
    check(m["uncovered_links"] == ["/creator/brand-new"], f"uncovered links named: {m['uncovered_links']}", fails)
    r = ManifestRoot(settings_html='<html><a href="/settings/alias">n</a></html>')
    aliased = [dict(e, nav="/settings/alias") if e["id"] == "settings/account" else e for e in GOOD_PLAN]
    m = mirror.build_manifest(r.root, aliased, mirror.read_audits(r.root))
    check(m["uncovered_links"] == [] and m["complete"] is True, f"a page's nav alias covers its link: {m['uncovered_links']}", fails)
    r = ManifestRoot(sessions={"s1": True, "s2": False})
    (r.root / "sessions" / "s1" / "identities.json").write_text("[]")
    (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps([
        {"role": "creator", "username": "c", "displayName": "C", "accountId": "1"},
        {"role": "fan", "username": "f", "displayName": "F", "accountId": "2"}]))
    check(r.build()["complete"] is False, "identities from an unpassed session do not count", fails)
    r = ManifestRoot(sessions={"s1": True, "s2": True})
    (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps([
        {"role": "creator", "username": USERNAME, "displayName": "Planted Creator", "accountId": ""}]))
    m = r.build()
    check(m["complete"] is True and m["identities"][0]["accountId"] == "900000000000000001",
          f"a later session missing a field keeps the earlier value: {m['identities']}", fails)
    r = ManifestRoot(sessions={"s1": True, "s2": True})
    (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps([
        {"role": "creator", "username": "", "displayName": "", "accountId": "777"}]))
    m = r.build()
    check(m["complete"] is False and m["identities"][0] == {"role": "creator", "username": "", "displayName": "",
                                                             "accountId": "777"},
          f"a different account id replaces the identity instead of mixing fields: {m['identities']}", fails)
    r = ManifestRoot(sessions={"s1": True, "s2": True})
    (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps([
        {"role": "creator", "username": "othercreator", "displayName": "", "accountId": ""}]))
    m = r.build()
    check(m["complete"] is False and m["identities"][0]["accountId"] == "",
          f"a different username replaces the identity instead of keeping the old id: {m['identities']}", fails)
    check(m["identity_conflicts"] == 1, f"a different username is a conflict: {m['identity_conflicts']}", fails)
    check(ManifestRoot().build()["identity_conflicts"] == 0, "one identity per role: no conflict", fails)
    first = ManifestRoot()
    idents = json.loads((first.root / "sessions" / "s1" / "identities.json").read_text())
    for name, s2, want in (
            ("two disagreeing creator identities",
             [{"role": "creator", "username": "othercreator", "displayName": "O", "accountId": "777"}], 1),
            ("two disagreeing fan identities",
             [{"role": "fan", "username": "otherfan", "displayName": "F", "accountId": "778"}], 1),
            ("both roles disagree",
             [{"role": "creator", "username": "othercreator", "displayName": "O", "accountId": "777"},
              {"role": "fan", "username": "otherfan", "displayName": "F", "accountId": "778"}], 2),
            ("same creator, other display name, username case",
             [{**idents[0], "displayName": "Renamed", "username": USERNAME.upper()}], 0),
            ("same creator again", idents, 0)):
        r = ManifestRoot(sessions={"s1": True, "s2": True})
        (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps(s2))
        m = r.build()
        check(m["identity_conflicts"] == want and m["complete"] is (want == 0) and m["audit"]["passed"] is (want == 0),
              f"{name}: identity_conflicts={m['identity_conflicts']} complete={m['complete']}", fails)
    r = ManifestRoot(sessions={"s1": True, "s2": False})
    (r.root / "sessions" / "s2" / "identities.json").write_text(json.dumps(
        [{"role": "creator", "username": "othercreator", "displayName": "O", "accountId": "777"}]))
    m = r.build()
    check(m["identity_conflicts"] == 0 and m["complete"] is True,
          f"a failed session's identity is no conflict: {m['identity_conflicts']}", fails)
    a = {"role": "creator", "username": "creatora", "displayName": "A", "accountId": "abc"}
    b = {"role": "creator", "username": "creatorb", "displayName": "B", "accountId": "777"}
    fan = idents[1]
    for name, seq, want in (
            ("account ids differing only in case", [a, {**a, "accountId": "ABC"}], 1),
            ("username case only", [a, {**a, "username": "CreatorA"}], 0),
            ("A, B, A", [a, b, a], 1),
            ("A, A, B", [a, a, b], 1),
            ("A, B, C", [a, b, {**b, "username": "creatorc", "accountId": "778"}], 2),
            ("(1,a), (1,b), (2,b): three distinct pairs", [{**a, "accountId": "1"}, {**b, "accountId": "1"},
                                                          {**b, "accountId": "2"}], 2)):
        r = ManifestRoot(sessions={f"s{n + 1}": True for n in range(len(seq))}, idents=[seq[0], fan])
        for n, ident in enumerate(seq[1:], 2):
            (r.root / "sessions" / f"s{n}" / "identities.json").write_text(json.dumps([ident]))
        got = r.build()["identity_conflicts"]
        check(got == want, f"{name}: identity_conflicts={got} != {want}", fails)
    check(set(m) == {"audit", "bundle_hash", "theme", "complete", "identities", "identity_conflicts", "entries",
                     "skipped", "invalid_skips", "unaudited", "not_in_plan", "assets", "missing", "uncovered_links"}
          and isinstance(m["identity_conflicts"], int), f"identity_conflicts is additive: {sorted(m)}", fails)
    r = ManifestRoot()
    r.save("settings/account", "page", "https://fansly.com/settings/account", "<html></html>", "s1", bundle="def")
    check(r.build()["bundle_hash"] is None, "mixed bundle hashes leave bundle_hash null", fails)

    r = ManifestRoot()
    (r.root / "plan.json").write_text(json.dumps(GOOD_PLAN))
    p = subprocess.run([sys.executable, str(HERE / "capture" / "gate.py"), "manifest", "--root", str(r.root),
                        "--plan", str(r.root / "plan.json")], capture_output=True, text=True, timeout=30)
    out = json.loads((r.root / "manifest.json").read_text()) if (r.root / "manifest.json").exists() else {}
    check(p.returncode == 0 and out.get("complete") is True and USERNAME not in p.stdout + p.stderr,
          f"gate.py manifest writes a complete manifest, prints no identity: {p.returncode} {p.stdout[-300:]}", fails)
    for name, extra in (("no site", {}), ("other site", {"site": "fanvue"})):
        r = ManifestRoot()
        (r.root / "sessions" / "s1" / "audit.json").write_text(json.dumps({"session": "s1", "passed": True, **extra}))
        m = r.build()
        check(m["complete"] is False and not m["entries"] and m["audit"]["sessions"] == [{"id": "s1", "verdict": "re-audit: not audited under this site"}],
              f"a passed audit.json with {name} never counts as passed: {m['complete']} {m['audit']}", fails)
    print("build_manifest: audited saves only, completeness rule, shape")


def tclick_recheck(fails):
    sent = []

    at = {"x": 1, "y": 2, "hit": True, "label": "Row", "by": "DIV"}
    rechecked = []

    async def fake_eval(ws, i, js):
        return at

    async def fake_call(ws, i, method, params=None):
        sent.append((params or {}).get("type", method))

    async def refuse():
        return "positive poll"

    async def allow():
        rechecked.append(1)
        return None
    with patch.object(drive, "evaluate", fake_eval), patch.object(drive, "call", fake_call):
        for hit in (False, None):
            at["hit"] = hit
            try:
                asyncio.run(drive.tclick(None, "#row", allow))
                covered = False
            except drive.ClickRefused as e:
                covered = "covered" in str(e) and "DIV would get the click" in str(e)
            check(covered and sent == [] and not rechecked,
                  f"tclick refuses a target another element covers at its centre (hit={hit}): {covered} {sent}", fails)
        at["hit"] = True
        try:
            asyncio.run(drive.tclick(None, "#row", refuse))
            raised = False
        except drive.ClickRefused as e:
            raised = "positive poll" in str(e)
        check(raised and sent == [], f"tclick re-checks the fence after the selector lookup: {raised} {sent}", fails)
        got = asyncio.run(drive.tclick(None, "#row", allow))
        check(got == "Row" and "mousePressed" in sent, f"tclick clicks when the re-check allows: {got} {sent}", fails)
        check("Page.bringToFront" in sent and sent.index("Page.bringToFront") < sent.index("mousePressed"),
              f"tclick brings the capture tab to front before pressing: {sent}", fails)
    print("tclick: a covered target or a refusal between the drive's check and input dispatch sends no mouse press")


def settle_table(fails):
    def r(net=0, skel=0, n=10, h=7):
        return {"net": net, "skeletons": skel, "text_len": n, "text_hash": h}
    rows = [
        ("no reads", [], "read failed"),
        ("read error", [{"error": "x"}], "read failed"),
        ("read missing a key", [r(), {"net": 0, "skeletons": 0, "text_len": 10}], "read failed"),
        ("one quiet read", [r()], "text changing"),
        ("network busy", [r(), r(net=3)], "network"),
        ("observer missing", [r(), r(net=-1)], "network"),
        ("skeletons left", [r(), r(skel=4)], "skeleton n=4"),
        ("text grew", [r(), r(n=11)], "text changing"),
        ("same length, text changed", [r(), r(h=8)], "text changing"),
        ("after a failed read", [{"error": "x"}, r()], "text changing"),
        ("quiet, no skeleton, same text", [r(net=5, skel=2, n=1), r(), r()], None),
        ("busy earlier, idle across the last two", [r(net=5), r()], None),
    ]
    for name, reads, want in rows:
        got = drive.settle_reason(reads)
        check(got == want, f"settle_reason {name}: {got!r} != {want!r}", fails)
    row = drive.unsettled_row("home?access_token=eyJabc.eyJdef.ghi", "s1", "network", 20.04, 5.0)
    check(set(row) == {"id", "session", "reason", "waited_s", "at"} and row["waited_s"] == 20.0
          and "eyJ" not in json.dumps(row), f"unsettled_row shape, no token: {row}", fails)
    js = drive.settle_js(sites.PRIVACY.skeleton_selector)
    check(all(sites.SITES[k].skeleton_selector == sites.SKELETON_SELECTOR for k in sites.SITES)
          and '.el-skeleton' in js and "PerformanceObserver" in js and "shadowRoot" in js,
          "every site has the generic skeleton selector and the settle read pierces open shadow roots", fails)
    check("replace(/\\d+/g,'0')" in js, "settle text folds digit runs, so a countdown or clock does not keep a page unsettled", fails)
    for bad in ("click(", "scroll", "dispatchEvent", "fetch(", "location", "setAttribute", "remove("):
        check(bad not in js, f"settle read is read-only: {bad} in settle_js", fails)
    print("settle_reason: network idle, no skeleton, text equal across two reads")


def settle_save(fails):
    entry = {"id": "home", "kind": "page", "url": "/home"}
    png = base64.b64encode(b"png").decode()

    def run(reads, *extra):
        root = make_root()
        seq = list(reads)
        replies = transfer_replies(SNAP | {"assets": []})

        def routes(method, p):
            if method == "Runtime.evaluate":
                e = p["expression"]
                value = ("https://fansly.com/home" if e == "location.href" else True if e == drive.wait_js("main") else seq.pop(0) if e == drive.settle_js(sites.FANSLY.skeleton_selector) else
                         replies.get(e))
                return {"result": {"value": value}}
            if method == "DOM.getDocument":
                return {"root": {}}
            if method == "Page.captureScreenshot":
                return {"data": png}
            return {}

        ws = FakeCDP(routes)
        a = drive._verb_args("save", ["home", "--state", "page", "--opener", "-", "--settled", "main", *extra])
        err = io.StringIO()
        with patch.object(drive, "_plan_entry", lambda i, r: entry), patch.object(drive, "SETTLE_WINDOW", 0), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = asyncio.run(drive.cmd_save(ws, a, root, "s1"))
            settle = drive.settle_js(sites.FANSLY.skeleton_selector)
        exprs = [m["params"]["expression"] for m in ws.sent if m["method"] == "Runtime.evaluate"]
        return rc, root, err.getvalue(), exprs.count(settle), drive.SAVE_HEAD_JS in exprs

    quiet = {"net": 0, "skeletons": 0, "text_len": 4, "text_hash": 1}
    busy = {"net": 2, "skeletons": 0, "text_len": 4, "text_hash": 1}
    rc, root, err, n, snapped = run([busy] * 50, "--settle-cap", "0")
    log = root / "unsettled.jsonl"
    rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    check(rc == 2 and "save home: unsettled (network) after 0.0s" in err and n == 1 and not snapped
          and not (root / "pages").exists(), f"past the cap nothing is written: {rc} {err!r} {n}", fails)
    check(len(rows) == 1 and rows[0]["id"] == "home" and rows[0]["session"] == "s1"
          and rows[0]["reason"] == "network" and set(rows[0]) == {"id", "session", "reason", "waited_s", "at"},
          f"one unsettled.jsonl row: {rows}", fails)
    rc, root, err, n, snapped = run([busy, quiet | {"skeletons": 3, "text_len": 2}, quiet, quiet])
    check(rc == 0 and n == 4 and snapped and (root / "pages" / "home.html").exists()
          and not (root / "unsettled.jsonl").exists(), f"settled after four reads then saved: {rc} {n} {err!r}", fails)
    rc, root, err, n, snapped = run([], "--no-settle")
    check(rc == 0 and n == 0 and snapped and (root / "pages" / "home.html").exists(),
          f"--no-settle skips the settle reads: {rc} {n} {err!r}", fails)
    print("save settle: snapshot only once settled; past the cap one unsettled.jsonl row and no files")


LF_CSS, LF_FONT = LF_CDN + "styles-4HQ54RDL.css", "https://fonts.gstatic.com/s/roboto/v1/a.woff2"
LF_FONT2 = "https://fonts.gstatic.com/s/bebasneue/v1/b.woff2"
LF_HOME, LF_FEED = {"id": "home", "kind": "page", "url": "/"}, {"id": "feed", "kind": "page", "url": "/feed"}
LF_IDS = [{"role": "creator", "username": "plantedslug", "displayName": "P", "accountId": "uidA"},
          {"role": "fan", "username": "plantedfan", "displayName": "F", "accountId": "uidB"}]


class LfRoot:
    def __init__(self, *plan):
        self.root, self.entries = make_root(), list(plan or (LF_HOME,))
        self.session("s0", ids=LF_IDS[1:])
        self.session("s1", ids=LF_IDS[:1])
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps(self.entries))

    def session(self, sid, passed=True, ids=LF_IDS):
        d = self.root / "sessions" / sid
        d.mkdir(exist_ok=True)
        (d / "audit.json").write_text(json.dumps({"session": sid, "site": "loyalfans", "passed": passed}))
        (d / "identities.json").write_text(json.dumps(ids))

    def _run(self, go):
        self.out = io.StringIO()
        with patch.object(drive.gate, "SITE", sites.LOYALFANS), patch.object(mirror, "SITE", sites.LOYALFANS), \
                patch.object(mirror, "WEB_ORIGIN", LF_WEB), patch.object(drive, "load_plan", return_value=self.entries), \
                contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return go()

    def save(self, pid="home", href=None, build="main-QCYOUW2H.js", cut=False, sheets=(LF_CSS,), theme="light", width=1440):
        href = href or LF_WEB + next(e["url"] for e in self.entries if e["id"] == pid)
        replies = transfer_replies(SNAP | {"sheets": sheets, "assets": [LF_CDN + build], "theme": theme, "width": width}, href=href)
        if cut:
            replies[drive.slice_js(0)] = {**replies[drive.slice_js(0)], "data": base64.b64encode(b"<html>").decode()}

        def routes(method, p):
            if method == "Runtime.evaluate":
                return {"result": {"value": href if p["expression"] == "location.href" else replies.get(p["expression"], True)}}
            return {"DOM.getDocument": {"root": {}},
                    "Page.captureScreenshot": {"data": base64.b64encode(b"png").decode()}}.get(method, {})
        a = drive._verb_args("save", [pid, "--state", "page", "--opener", "-", "--settled", "main", "--no-settle"])
        return self._run(lambda: asyncio.run(drive.cmd_save(FakeCDP(routes), a, self.root, "s1")))

    def assets(self, *urls, failed=(), canceled=(), sid="s1"):
        tree = {"frameTree": {"frame": {"id": "F1"}, "resources": [
            {"url": u, "type": "Stylesheet" if ".css" in u else "Font", "failed": u in failed, "canceled": u in canceled}
            for u in urls]}}
        ws = FakeCDP(lambda method, p: tree if method == "Page.getResourceTree" else {"content": "a{}"})
        return self._run(lambda: asyncio.run(drive.cmd_assets(ws, self.root, sid)))

    def manifest(self):
        rc = self._run(lambda: mirror.cmd_manifest(SimpleNamespace(plan=self.plan), self.root))
        return rc, json.loads((self.root / "manifest.json").read_text())


def loyalfans_refusals(fails):
    def refused(name, r, rc, why, want):
        said = r.out.getvalue()
        code, m = r.manifest()
        check(rc and why in said and code == 1 and m["complete"] is False and want in m.get("asset_gaps", m["missing"]) + m["missing"],
              f"loyalfans {name} refuses: verb {rc} {said!r}, manifest {code} {m.get('asset_gaps')} {m['missing']}", fails)

    r = LfRoot()
    got = r.save(), r.assets(LF_CSS, LF_FONT), r.manifest()
    check(got[:2] == (0, 0) and got[2][0] == 0 and got[2][1]["complete"] is True and got[2][1]["bundle_hash"] == "QCYOUW2H",
          f"loyalfans whole capture is complete: {got[:2]} {got[2][0]} {got[2][1].get('asset_gaps')} {r.out.getvalue()!r}", fails)
    for name, kw, why in (("cut save", {"cut": True}, "nothing written"), ("landing on /login", {"href": LF_WEB + "/login"}, "/login"),
                          ("page without a build id", {"build": "app.js"}, "build id")):
        r = LfRoot()
        r.assets(LF_CSS, LF_FONT)
        refused(name, r, r.save(**kw), why, "home")
    for name, urls, failed, want in (
            ("failed font", (LF_CSS, LF_FONT, LF_FONT2), (LF_FONT2,), "1 failed asset(s)"),
            ("failed stylesheet", (LF_CSS, LF_FONT, LF_CDN + "b.css"), (LF_CDN + "b.css",), "1 failed asset(s)"),
            ("no stylesheet", (LF_FONT,), (), "no stylesheet"), ("no font", (LF_CSS,), (), "no font"),
            ("nothing at all", (), (), "no font")):
        r = LfRoot()
        r.save()
        refused(name, r, r.assets(*urls, failed=failed), want, want)

    r = LfRoot()
    r.save()
    r.assets(LF_CSS, LF_FONT, LF_FONT2, failed=(LF_FONT2,))
    refused("failed font on the next page's run", r, r.assets(LF_CSS, LF_FONT), "1 failed", "1 failed asset(s)")
    r.session("s2", passed=False)
    r.assets(LF_FONT2, sid="s2")
    check(r.manifest()[0] == 1, "loyalfans: a session that did not pass cannot clear a failed font", fails)
    got = r.assets(LF_FONT2), r.manifest()[0]
    check(got == (0, 0), f"loyalfans: the font loading later clears its failure: {got} {r.out.getvalue()!r}", fails)
    r.session("s3")
    got = r.assets(LF_FONT2, canceled=(LF_FONT2,), sid="s3"), r.manifest()[0]
    check(got == (0, 0), f"loyalfans: a cancelled preload of a kept font is no failure: {got} {r.out.getvalue()!r}", fails)
    refused("a kept font failing in a later session", r, r.assets(LF_FONT2, failed=(LF_FONT2,), sid="s3"), "1 failed", "1 failed asset(s)")
    got = r.assets(LF_FONT2, sid="s3"), r.manifest()[0]
    check(got == (0, 0), f"loyalfans: loaded again in that session: {got} {r.out.getvalue()!r}", fails)

    rows = store.read_json(r.root / "assets.json")
    check(len(rows) == 3 and all(time.time() - 60 < row.get("ts", 0) <= time.time() for row in rows),
          f"loyalfans: every asset row says when it was written: {rows}", fails)

    lazy = LF_WEB + "/css/lazy.css?v=2"
    for name, sheets, urls, want in (
            ("collected", [LF_CSS, lazy], (lazy,), []), ("none", [], (), []),
            ("not collected", [LF_CSS, lazy], (), ["1 stylesheet(s) not collected"]),
            ("under another query", [lazy], (LF_WEB + "/css/lazy.css",), ["1 stylesheet(s) not collected"]),
            ("no list", None, (), ["1 page(s) without a stylesheet list"])):
        r = LfRoot(LF_HOME, LF_FEED)
        r.save(), r.save("feed", sheets=sheets), r.assets(LF_CSS, LF_FONT, *urls)
        code, m = r.manifest()
        check(code == bool(want) and m["asset_gaps"] == want, f"loyalfans page 2's own css, {name}: {code} {m['asset_gaps']} {m['missing']}", fails)
    for name, damage in (("deleted", Path.unlink), ("empty", lambda f: f.write_bytes(b""))):
        r = LfRoot()
        r.save(), r.assets(LF_CSS, LF_FONT, LF_FONT2)
        damage(r.root / drive.asset_file(LF_FONT2))
        code, m = r.manifest()
        check(code == 1 and m["asset_gaps"] == ["1 asset file(s) missing or empty"], f"loyalfans {name} asset file: {code} {m['asset_gaps']}", fails)
        got = r.assets(LF_CSS, LF_FONT, LF_FONT2), r.manifest()[0]
        check(got == (0, 0), f"loyalfans {name} asset file collected again: {got} {r.out.getvalue()!r}", fails)
    r = LfRoot()
    r.save(), r.assets(LF_CSS, LF_FONT)
    r.session("s0", ids=[{**LF_IDS[1], "accountId": LF_IDS[0]["accountId"]}])
    code, m = r.manifest()
    check(code == 1 and m["asset_gaps"] == ["creator and fan are the same account"],
          f"loyalfans one account in both roles: {code} {m['asset_gaps']}", fails)
    for name, builds, want in (("all the same", ("QCYOUW2H", "QCYOUW2H"), []), ("mixed", ("QCYOUW2H", "BEL3V67P"), ["mixed builds"]),
                               ("one without", ("QCYOUW2H", ""), ["no build id"])):
        r = LfRoot(LF_HOME, LF_FEED)
        r.save(), r.save("feed"), r.assets(LF_CSS, LF_FONT)
        for pid, build in zip(("home", "feed"), builds):
            meta = r.root / "pages" / f"{pid}.meta.json"
            store.write_json(meta, {**(store.read_json(meta) or {}), "bundle_hash": build})
        code, m = r.manifest()
        check(code == bool(want) and m["asset_gaps"] == want, f"loyalfans build ids, {name}: {code} {m['asset_gaps']} {m['missing']}", fails)
    r = LfRoot()
    r.save(), r.assets(LF_CSS, LF_FONT)
    r.session("s2", ids=[{**LF_IDS[0], "accountId": "uidC", "username": "other"}])
    code, m = r.manifest()
    check(code == 1 and m["complete"] is False and m["identity_conflicts"] == 1,
          f"loyalfans: two sessions with different creators refuse: {code} {m['identity_conflicts']}", fails)

    r = LfRoot({"id": "profile", "kind": "page", "url": "/{username}"})
    r.session("s1", ids=LF_IDS[1:])
    store.keep_accounts(r.root / "sessions" / "s1", {"expect": {"role": "fan", "uid": "uidB"}, "own_profile": "typedslug"})
    got = r.save("profile", href=LF_WEB + "/typedslug"), r.out.getvalue()
    check(got[0] == 2 and "not read yet" in got[1] and all(i.get("username") != "typedslug" for i in store.known_identities(r.root)),
          f"loyalfans: a typed handle never stands in for the creator's: {got}", fails)

    tok = "lfTok-0123456789_abcdefghijklmnopqrstuvwxyzABCDEF"
    ws = f"wss://interact.loyalfans.com/socket.io/?EIO=4&transport=websocket&token={tok}"
    out = io.StringIO()
    with patch.object(drive.gate, "SITE", sites.LOYALFANS), patch.dict(os.environ, {"PORT": "9999"}), \
            patch.object(drive, "page_targets", return_value=[{"title": ws, "url": ws}]), \
            patch.object(sys, "argv", ["drive.py", "list", "--root", str(make_root(ports=False))]), \
            contextlib.redirect_stdout(drive.MaskedStream(out)):
        rc = asyncio.run(drive.main())
        print(f"at {ws}")
        print(f"document.cookie NEXOSESSION={tok}; lang=en")
        print(f"Authorization: Bearer {tok}")
        print(f"https://a.test/?next=%2Fx%3Ftoken%3D{tok}%26lang%3Den")
        print(json.dumps({"adt": {"region": "x", "pk": "PKsynthetic/01", "sk": "s3"}}))
    said = out.getvalue()
    check(rc == 0 and "interact.loyalfans.com" in said and "lang=en" in said and '"region": "x"' in said
          and not any(v in said for v in (tok, tok[4:], "PKsyn", '"s3"')), f"loyalfans rig prints masked: {said!r}", fails)
    print("loyalfans: cut save, /login, failed or absent assets, no build id and mixed identities all refuse")


LF_FAN = {"uid": "uidB", "slug": "plantedfan"}
LF_LIVE = sites.LOYALFANS
LF_SHUT = replace(sites.LOYALFANS, thread_verifiable=False)
LF_THREAD = {"id": "messages/thread", "kind": "page", "url": "/messages/w/{slug}"}


def lf_obs(partial=False, dropped=0, own_fan=True, **groups):
    return {"groups": groups, "dropped": dropped, "partial": partial, **({"own_fan": own_fan} if own_fan is not None else {})}


def loyalfans_chat_table(fails):
    own = LF_WEB + "/messages/w/plantedfan"
    phone = LF_WEB + "/messages/m/w/plantedfan"
    zero = [lf_obs(uidB=0, uidX=3)]
    shut, gone, only = "until zero unread", "not at zero unread", "only our own fan's chat"
    unproved = "ties that handle to our own fan"
    for site, url, fan, obs, want in (
            (LF_LIVE, own, LF_FAN, zero, None), (LF_LIVE, phone, LF_FAN, zero, None),
            (LF_LIVE, LF_WEB + "/messages", LF_FAN, [], None), (LF_LIVE, LF_WEB + "/fans", None, [], None),
            (LF_SHUT, own, LF_FAN, zero, shut), (LF_SHUT, phone, LF_FAN, zero, shut),
            (sites.LOYALFANS, LF_WEB + "/messages", None, [], None),
            (LF_LIVE, own, None, zero, only), (LF_LIVE, LF_WEB + "/messages/w/stranger", LF_FAN, [lf_obs(uidB=0, stranger=0)], only),
            (LF_LIVE, LF_WEB + "/messages/m/w/stranger", LF_FAN, zero, only), (LF_LIVE, own + "/", LF_FAN, zero, only),
            (LF_LIVE, own + "?x=1", LF_FAN, zero, only), (LF_LIVE, own + "#x", LF_FAN, zero, only),
            (LF_LIVE, own.replace("planted", "Planted"), LF_FAN, zero, only), (LF_LIVE, own.replace("pl", "%70l"), LF_FAN, zero, only),
            (LF_LIVE, own.replace("/w/", "//w/"), LF_FAN, zero, only), (LF_LIVE, own.replace("/messages", "/Messages"), LF_FAN, zero, only),
            (LF_LIVE, own.replace("/messages", "//messages"), LF_FAN, zero, "refused"),
            (LF_LIVE, own.replace("https", "http"), LF_FAN, zero, "nav under the gate"),
            (LF_LIVE, own.replace(".com/", ".com:443/"), LF_FAN, zero, "nav under the gate"),
            (LF_LIVE, own + "/../stranger", LF_FAN, zero, "hide a thread"), (LF_LIVE, own + "%2f..%2fstranger", LF_FAN, zero, "hide a thread"),
            (LF_LIVE, LF_WEB + "/messages/plantedfan", LF_FAN, zero, only), (LF_LIVE, LF_WEB + "/messages/w", LF_FAN, zero, only),
            *[(site, LF_WEB + p, LF_FAN, zero, "hide a chat") for site in (LF_LIVE, LF_SHUT) for p in (
                "/messages;x=1/w/stranger", "/(messages/w/stranger)", "/fans;x=1", "/messages%3bx=1/w/stranger")],
            (LF_LIVE, own, LF_FAN, [], unproved), (LF_LIVE, own, LF_FAN, [lf_obs(own_fan=None, uidB=0)], unproved),
            (LF_LIVE, own, LF_FAN, [*zero, lf_obs(own_fan=False, uidB=0)], unproved), (LF_LIVE, own, LF_FAN, [lf_obs(own_fan=False, uidB=0), *zero], unproved),
            (LF_LIVE, own, LF_FAN, [lf_obs(uidB=1)], gone), (LF_LIVE, own, LF_FAN, [lf_obs(uidX=0)], gone),
            (LF_LIVE, own, LF_FAN, [lf_obs(uidB=0, partial=True)], gone), (LF_LIVE, own, LF_FAN, [{"groups": {"uidB": 0}, "dropped": 0, "own_fan": True}], gone),
            (LF_LIVE, own, LF_FAN, [lf_obs(uidB=0, dropped=1)], gone), (LF_LIVE, own, LF_FAN, [*zero, lf_obs(uidB=1)], gone),
            (LF_LIVE, own, LF_FAN, [*zero, lf_obs(uidX=0)], gone), (LF_LIVE, own, LF_FAN, [*zero, lf_obs(uidB=1, partial=True)], gone),
            (LF_LIVE, own, LF_FAN, [*zero, lf_obs(partial=True, dropped=1)], gone),
            (LF_LIVE, own, LF_FAN, [*zero, lf_obs(uidX=1, partial=True)], None),
            (LF_LIVE, own, LF_FAN, [lf_obs(uidB=1), *zero], None)):
        with patch.object(drive.gate, "SITE", site):
            got = drive.nav_refusal(url, obs, own_fan=fan)
        if want == "refused":
            check(got is not None, f"loyalfans nav {url}: {got!r}", fails)
        else:
            check(got is None if want is None else want in (got or "") and "plantedfan" not in got, f"loyalfans nav {site.thread_verifiable} {url} {obs}: {got!r}", fails)

    for site, tab, fan, want in (
            (LF_LIVE, own, LF_FAN, None), (LF_LIVE, own + "?tab=x", LF_FAN, None), (LF_LIVE, LF_WEB + "/messages", None, None),
            (LF_LIVE, LF_WEB + "/fans", None, None), (LF_LIVE, own, None, "not our own"), (LF_SHUT, own, LF_FAN, "not our own"),
            (LF_LIVE, LF_WEB + "/messages/w/stranger", LF_FAN, "not our own"), (LF_LIVE, LF_WEB + "/messages//w/stranger", LF_FAN, "not our own"),
            (LF_LIVE, LF_WEB + "/messages;x=1/w/stranger", LF_FAN, "not our own"),
            (LF_LIVE, None, LF_FAN, "could not be read"), (LF_LIVE, LF_WEB + "/x%2f..%2fmessages", LF_FAN, "hide a thread")):
        with patch.object(drive.gate, "SITE", site):
            verbs = drive.click_verb("tclick", None), drive.click_verb("key", None), drive.click_verb("shot", None)
            got = drive.click_refusal("tclick", tab, [], own_fan=fan)
        check(verbs == ("tclick", "key", None) and (got is None if want is None else want in (got or "")),
              f"loyalfans click with the tab on {tab}: {verbs} {got!r}", fails)

    lost = "2 malformed unread.jsonl line(s)"
    with patch.object(drive.gate, "SITE", LF_LIVE):
        for name, got, want in (
                ("own_chat_refusal", drive.own_chat_refusal(LF_FAN, zero, 2), lost),
                ("nav to our own chat", drive.nav_refusal(own, zero, 2, LF_FAN), lost),
                ("nav to the inbox", drive.nav_refusal(LF_WEB + "/messages", zero, 2, LF_FAN), None),
                ("click in our own chat", drive.click_refusal("tclick", own, zero, 2, LF_FAN), lost),
                ("click in the inbox", drive.click_refusal("tclick", LF_WEB + "/messages", zero, 2, LF_FAN), lost),
                ("click in a stranger's chat", drive.click_refusal("tclick", LF_WEB + "/messages/w/stranger", zero, 2, LF_FAN), "not our own"),
                ("click off the inbox", drive.click_refusal("tclick", LF_WEB + "/fans", zero, 2, LF_FAN), None)):
            check(got is None if want is None else want in (got or ""), f"loyalfans {name}, unread log malformed: {got!r}", fails)
        for torn, want in ((["{torn"], lost.replace("2", "1")), ([], None)):
            sdir = Path(tempfile.mkdtemp(dir=TMP.name))
            (sdir / "accounts.json").write_text(json.dumps({"own_fan": LF_FAN}))
            (sdir / "unread.jsonl").write_text("\n".join([json.dumps(zero[0]), *torn]) + "\n")
            ws = FakeCDP(lambda method, p: {"result": {"value": own if p.get("expression") == "location.href" else
                                                      False if p.get("expression") == drive.wait_js(".gone") else
                                                      {"x": 1, "y": 2, "hit": True, "label": "close"}}}
                         if method == "Runtime.evaluate" else {})
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                got = asyncio.run(drive.reset_state(ws, save_args("--reset-key", "Escape", "--reset-gone", ".gone", "--timeout", "0"), sdir))
            sent = [m["method"] for m in ws.sent if m["method"].startswith("Input.")]
            check(got is (want is None) and bool(sent) is (want is None) and (want or "") in err.getvalue(),
                  f"loyalfans reset in our own chat, torn {torn}: {got!r} {sent} {err.getvalue()!r}", fails)

    base = {"x": 1, "y": 2, "hit": True, "label": "Row", "by": "DIV", "links": [], "in_chats": False, "inbox_seen": True}
    inbox, home = LF_WEB + "/messages", LF_WEB + "/"
    for name, site, at, before, after, want in (
            ("a menu on the home page", LF_LIVE, {}, home, home, None), ("a plain link", LF_LIVE, {"links": ["/fans"]}, home, LF_WEB + "/fans", None),
            ("the inbox link", LF_LIVE, {"links": ["/messages"]}, home, inbox, None),
            ("a button beside the inbox list", LF_LIVE, {}, inbox, inbox, None),
            ("a menu inside our own chat", LF_LIVE, {}, own, own, None),
            ("an inbox row", LF_LIVE, {"in_chats": True}, inbox, inbox, "list of chats"),
            ("a header chat row", LF_LIVE, {"in_chats": True}, home, home, "list of chats"),
            ("no word on the list", LF_LIVE, {"in_chats": None}, home, home, "list of chats"),
            ("a chat link", LF_LIVE, {"links": ["/messages/w/stranger"]}, LF_WEB + "/fans", LF_WEB + "/fans", "links to a chat"),
            ("our own chat's link", LF_LIVE, {"links": ["/messages/w/plantedfan"]}, home, home, "links to a chat"),
            ("a chat link with matrix words", LF_LIVE, {"links": ["/messages;x=1/w/stranger"]}, home, home, "links to a chat"),
            ("a relative chat link", LF_LIVE, {"links": ["w/stranger"]}, inbox + "/", inbox, "links to a chat"),
            ("an outer chat link", LF_LIVE, {"links": ["#", LF_WEB + "/Messages/m/w/stranger?x=1"]}, home, home, "links to a chat"),
            ("an encoded chat link", LF_LIVE, {"links": ["/x/%2e%2e/messages"]}, home, home, "links to a chat"),
            ("no links read", LF_LIVE, {"links": None}, home, home, "could not be read"),
            ("no tab url", LF_LIVE, {}, None, home, "could not be read"),
            ("the inbox list not on the page", LF_LIVE, {"inbox_seen": False}, inbox, inbox, "not on the page"),
            ("the inbox list unknown", replace(LF_LIVE, inbox_list=None), {}, inbox, inbox, "not known yet"),
            ("as shipped, on the inbox", sites.LOYALFANS, {}, inbox, inbox, None),
            ("on the home page", sites.LOYALFANS, {}, home, home, None),
            ("a button that opens a chat", LF_LIVE, {}, LF_WEB + "/fans", LF_WEB + "/messages/w/stranger", "opened a chat"),
            ("a button in our chat that opens another", LF_LIVE, {}, own, LF_WEB + "/messages/w/stranger", "opened a chat"),
            ("a tab that cannot be read after", LF_LIVE, {}, home, {"error": "x"}, "opened a chat")):
        sent, hrefs = [], iter((before, after))

        async def fake_eval(ws, i, js):
            return next(hrefs) if js == "location.href" else {**base, **at}

        async def fake_call(ws, i, method, params=None):
            sent.append((params or {}).get("type") or (params or {}).get("url") or method)

        async def allow():
            return None
        with patch.object(drive.gate, "SITE", site), patch.object(drive, "evaluate", fake_eval), \
                patch.object(drive, "call", fake_call), patch.object(drive, "CLICK_LANDS", 0):
            try:
                got = asyncio.run(drive.tclick(None, "#row", allow))
            except drive.ClickRefused as e:
                got = str(e)
        if want is None:
            check(got == "Row" and "mousePressed" in sent and home not in sent, f"loyalfans click, {name}: {got!r} {sent}", fails)
        else:
            check(want in str(got) and ("mousePressed" in sent) == (want == "opened a chat") and (home in sent) == (want == "opened a chat"),
                  f"loyalfans click, {name}: {got!r} {sent}", fails)

    with patch.object(drive.gate, "SITE", LF_LIVE):
        js = drive.tclick_js("#x")
    check("new URL(u,document.baseURI)" in js, "a relative link is read the way the browser opens it", fails)
    with patch.object(drive.gate, "SITE", LF_LIVE):
        for verb in ("nav", "text", "shot"):
            got, _ = drive.guard(9274, verb, Path(tempfile.mkdtemp()), time.time())
            check("needs gate.py run" in (got or ""), f"loyalfans fan port without a gate: {verb} {got!r}", fails)
    check("app-messages-notifications,app-inbox" in js and "in_chats" in js and "in_chats" not in drive.tclick_js("#x"),
          "only a site with chat pages asks where the click lands", fails)

    def run_main(argv, urls, site=LF_LIVE, accounts=True, obs=zero):
        root = make_root(port=9273)
        sdir = root / "sessions" / "s1"
        (sdir / "heartbeat").write_text(json.dumps({"ts": time.time()}))
        (sdir / "unread.jsonl").write_text("".join(json.dumps(o) + "\n" for o in obs))
        if accounts:
            store.keep_accounts(sdir, {"expect": {"role": "creator", "uid": "uidA"}, "own_fan": LF_FAN})
        urls, evals = iter(urls), []

        def routes(method, p):
            if method != "Runtime.evaluate":
                return {"windowId": 7} if method == "Browser.getWindowForTarget" else {}
            if p["expression"] != "location.href":
                evals.append(p["expression"])
            return {"result": {"value": next(urls) if p["expression"] == "location.href" else True}}
        ws = FakeCDP(routes)

        class Connect:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return ws

            async def __aexit__(self, *a):
                return False

        async def quick(*a):
            return None
        out = io.StringIO()
        with patch.object(drive.gate, "SITE", site), patch.dict(os.environ, {"PORT": "9273"}), \
                patch.object(drive, "page_targets", return_value=[{"id": "T1", "url": LF_WEB, "webSocketDebuggerUrl": "ws://x"}]), \
                patch.object(drive.websockets, "connect", Connect), patch.object(drive.asyncio, "sleep", quick), \
                patch.object(sys, "argv", ["drive.py", *argv, "--root", str(root)]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = asyncio.run(drive.main())
        return rc, out.getvalue(), [m for m in ws.sent if m["method"] != "Runtime.evaluate"], evals, sdir

    stranger = LF_WEB + "/messages/w/stranger"
    for name, url, lands, kw, rc, navs in (
            ("our own chat", "/messages/w/plantedfan", own, {}, 0, [own]), ("the inbox", "/messages", inbox, {}, 0, [inbox]),
            ("our chat, no fan given", "/messages/w/plantedfan", own, {"accounts": False}, 2, []),
            ("our chat, unread", "/messages/w/plantedfan", own, {"obs": [lf_obs(uidB=1)]}, 2, []),
            ("our chat, not proved live yet", "/messages/w/plantedfan", own, {"site": LF_SHUT}, 2, []),
            ("the inbox jumps to a chat", "/messages", stranger, {}, 2, [inbox, home]),
            ("the inbox jumps to our chat", "/messages", own, {}, 2, [inbox, home]),
            ("our chat jumps to another", "/messages/w/plantedfan", stranger, {}, 2, [own, home])):
        got, said, sent, _, sdir = run_main(["nav", url], [lands] * 9, **kw)
        went = [m["params"]["url"] for m in sent if m["method"] == "Page.navigate"]
        check((got, went) == (rc, navs) and (sdir / "last_nav.json").exists() == (rc == 0) and "plantedfan" not in said,
              f"loyalfans nav to {name}: {got} {went} {said!r}", fails)

    with patch.object(drive.gate, "SITE", LF_LIVE), patch.dict(os.environ, {"PORT": "9999"}), \
            patch.object(drive, "page_targets", return_value=[{"id": "T", "url": LF_WEB, "webSocketDebuggerUrl": "ws://x"}]), \
            patch.object(sys, "argv", ["drive.py", "nav", "/messages/w/plantedfan", "--root", str(make_root(ports=False))]), \
            patch.object(drive.websockets, "connect", side_effect=AssertionError("connected")), \
            contextlib.redirect_stderr(io.StringIO()):
        check(asyncio.run(drive.main()) == 2, "loyalfans: no chat nav without a gate session, even once verifiable", fails)

    for theme in ("dark", "light"):
        rc, said, sent, evals, _ = run_main(["theme", theme], [home] * 9)
        check(rc == 0 and evals == [drive.theme_js("colorScheme", theme)] and [m["method"] for m in sent] == ["Page.enable"],
              f"loyalfans theme {theme} touches only the page: {rc} {said!r} {sent}", fails)
    js = drive.theme_js("colorScheme", "dark"), drive.theme_js("colorScheme", "light")
    check("setItem(\"colorScheme\",\"dark\")" in js[0] and "toggle('darkMode',true)" in js[0] and "toggle('dark',true)" in js[0]
          and "setItem(\"colorScheme\",\"light\")" in js[1] and "toggle('darkMode',false)" in js[1] and "toggle('dark',false)" in js[1]
          and not any(w in j for j in js for w in ("fetch", "reload", "location")), f"theme script: {js}", fails)
    for name, urls, kw, why in (("another site's tab", ["https://example.com/"], {}, "needs a LoyalFans page"),
                                ("no theme key", [home], {"site": replace(LF_LIVE, dark_key=None)}, "no theme switch")):
        rc, said, _, evals, _ = run_main(["theme", "dark"], urls, **kw)
        check(rc == 2 and why in said and not evals, f"loyalfans theme, {name}: {rc} {said!r}", fails)

    dark = {"id": "home/state-dark", "kind": "state", "url": "/", "parent": "home", "variant": "dark"}
    for site, pid, theme, want in ((sites.LOYALFANS, "home/state-dark", "dark", None), (sites.LOYALFANS, "home/state-dark", "light", "dark only"),
                                   (sites.LOYALFANS, "home", "dark", "light only"), (sites.LOYALFANS, "home", "light", None)):
        r = LfRoot(LF_HOME, dark)
        rc = r.save(pid, theme=theme)
        check((rc == 0) == (want is None) and (want or "saved") in r.out.getvalue() and (r.root / "pages" / f"{pid}.html").exists() == (want is None),
              f"loyalfans save {pid} in {theme}: {rc} {r.out.getvalue()!r}", fails)
    for size, width in (("desktop", 1440), ("phone", 500)):
        rc, said, sent, evals, _ = run_main(["size", size], [home] * 9)
        bounds = [m["params"] for m in sent if m["method"] == "Browser.setWindowBounds"]
        check(rc == 0 and evals == ["innerWidth"] and bounds == [{"windowId": 7, "bounds": {"width": width, "height": 980}}],
              f"loyalfans size {size}: {rc} {said!r} {sent}", fails)
    phone = {"id": "home/state-phone", "kind": "state", "url": "/", "parent": "home", "variant": "phone"}
    for pid, width, want in (("home", 1200, "needs size desktop"), ("home", None, "needs size desktop"), ("home", 1280, None),
                             ("home/state-phone", 1440, "needs size phone"), ("home/state-phone", 500, None)):
        r = LfRoot(LF_HOME, phone)
        rc = r.save(pid, width=width)
        check((rc == 0) == (want is None) and (want or "saved") in r.out.getvalue() and (r.root / "pages" / f"{pid}.html").exists() == (want is None),
              f"loyalfans save {pid} at {width} px: {rc} {r.out.getvalue()!r}", fails)
    check(drive.width_refusal(None, LF_HOME) is None, "only a strict site checks the page width", fails)
    check([drive.row_theme(e) for e in (dark, LF_HOME)] == ["light", "light"], "a site without a theme key saves light only", fails)

    for name, ids, want in (("proved", LF_IDS[:1], None), ("not proved", [], "no proved identity"), ("two accounts", LF_IDS, "2 different")):
        r = LfRoot()
        r.session("s1", ids=ids)
        rc = r.save()
        check((rc == 0) == (want is None) and (want or "saved") in r.out.getvalue() and (r.root / "pages" / "home.html").exists() == (want is None),
              f"loyalfans save, {name}: {rc} {r.out.getvalue()!r}", fails)
    for name, fan, href, want in (("our own chat", LF_FAN, own, None), ("no fan given", None, own, "no fan of our own"),
                                  ("another chat", LF_FAN, stranger, "the tab is on")):
        r = LfRoot(LF_HOME, LF_THREAD)
        if fan:
            store.keep_accounts(r.root / "sessions" / "s1", {"expect": {"role": "creator", "uid": "uidA"}, "own_fan": fan})
        rc = r.save("messages/thread", href=href)
        said = r.out.getvalue()
        check((rc == 0) == (want is None) and (want or "saved") in said and "plantedfan" not in said, f"loyalfans save of {name}: {rc} {said!r}", fails)
        if want is None:
            r.save(), r.assets(LF_CSS, LF_FONT)
            code, m = r.manifest()
            check(code == 0 and "plantedfan" not in r.out.getvalue() and m["identity_conflicts"] == 0,
                  f"loyalfans manifest with our own chat: {code} {m['missing']} {m['asset_gaps']} {m['identity_conflicts']}", fails)
    print("loyalfans chats: only our own fan's, by nav, at zero unread; no click opens one; dark rows save dark")


def main(argv) -> int:
    fails: list[str] = []
    check(sites.LOYALFANS.thread_verifiable, "the live proof is in, so our own fan's chat opens", fails)
    guard_table(fails)
    recorder_port_table(fails)
    thread_table(fails)
    nav_table(fails)
    privacy_nav_table(fails)
    tclick_recheck(fails)
    meta_table(fails)
    bundle_hash_table(fails)
    save_table(fails)
    key_table(fails)
    asset_table(fails)
    save_roundtrip(fails)
    save_after_navigation(fails)
    transfer_table(fails)
    save_url_recheck(fails)
    font_url_table(fails)
    assets_roundtrip(fails)
    assets_failures(fails)
    error_page_table(fails)
    assets_stale_and_cached(fails)
    log_redaction_table(fails)
    manifest_table(fails)
    settle_table(fails)
    settle_save(fails)
    loyalfans_refusals(fails)
    loyalfans_chat_table(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all capture drive checks passed")
    return 0


def test_capture_drive():
    assert main([]) == 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
