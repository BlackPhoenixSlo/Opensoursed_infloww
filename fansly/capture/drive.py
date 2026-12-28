#!/usr/bin/env python3
"""
drive.py — steer the recording Chrome from the CLI. PORT is required (9222 is refused).

  PORT=9223 ../../venv/bin/python drive.py list
  ../../venv/bin/python drive.py nav https://fansly.com/messages
  ../../venv/bin/python drive.py shot /tmp/page.png
  ../../venv/bin/python drive.py click 'a[href*="statements"]'
  ../../venv/bin/python drive.py eval 'document.title'
  ../../venv/bin/python drive.py links            # every visible link+button

Attaches straight to a PAGE target's own debugger socket, so it does not touch
the browser-level auto-attach that record.py is holding — the two run side by
side and driving the page is itself captured.

`shot` matters more than it looks: it lets the agent LOOK at the page instead of
guessing selectors, which is how you find a view (a creator sales/statements
page) whose URL nobody has written down.

Mirror capture verbs (refused unless `gate.py run` holds a fresh armed gate on PORT;
`--root R` finds it, default ~/Downloads/fansly-live-capture):

  drive.py tclick <sel>                       trusted mouse click at the element centre
  drive.py key <Escape|Tab|ArrowUp|ArrowDown|ArrowLeft|ArrowRight>
  drive.py wait [--gone] <sel> [--timeout s]
  drive.py save <id> --state <page|name> --opener <sel> --settled <sel> [--reset-key K --reset-gone <sel>]
                                              [--settle-cap s] [--no-settle]
  drive.py theme <dark|light>                 the site's own theme, set in the page only
  drive.py size <desktop|phone>               the rig window; LoyalFans draws other controls below 1280 px
  drive.py assets                             CSS, fonts, SVG of the tab into static/
  drive.py skip <id> --reason <text> --tried <sel> [<sel> ...]

With a gate session open on PORT only nav, list, shot, links, text and the mirror verbs
run, only while the gate is armed, fresh, untripped and not halted, and only on the
capture tab the gate recorded; nav goes to https://fansly.com only. On the creator
capture port 9231 every verb needs that gate.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

import gate
import sites
import store
from secret_mask import mask_text
from audit import read_records
from mirror import FONT_EXTS, WEB_ORIGIN, asset_gaps, fill, load_plan, passed_sessions, read_audits, url_matches
from policy import hidden_path, plain_path, proved_fan
from record import mask_text as mask_secrets

MIRROR_VERBS = frozenset({"tclick", "key", "wait", "save", "assets", "skip", "theme", "size"})
SESSION_VERBS = MIRROR_VERBS | {"nav", "list", "shot", "links", "text", "probe"}
KEYS = {"Escape": 27, "Tab": 9, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40}


def fail_closed() -> bool:
    return gate.SITE.key == "privacy"


def env_port():
    try:
        return int(os.environ["PORT"])
    except (KeyError, ValueError):
        return None


def guard(port, verb: str, root: Path, now: float):
    if port is None:
        return "PORT is not set: drive.py needs an explicit PORT", None
    if port == gate.REFUSED_PORT:
        return f"PORT {gate.REFUSED_PORT} is the unrelated Chrome; never touched", None
    if refusal := sites.port_refusal(gate.SITE, port):
        return refusal, None
    ports = store.read_ports(root, port)
    if ports is None:
        if port == gate.SITE.capture_port:
            return f"no armed gate on :{port}, the creator capture port: every verb needs gate.py run", None
        if fail_closed() or (gate.SITE.strict and verb != "list") or verb in MIRROR_VERBS:
            return f"no armed gate on :{port}: {verb} needs gate.py run", None
        return None, None
    if verb not in SESSION_VERBS:
        return (f"{verb} is refused while a gate session is open on :{port}; "
                f"only {', '.join(sorted(SESSION_VERBS))}"), None
    sdir = store.session_dir(root, str(ports.get("session")))
    if (sdir / "WATCHDOG_TRIP").exists():
        why = "the watchdog tripped"
    elif (sdir / "HALT").exists():
        why = "the session halted"
    elif not ports.get("armed"):
        why = "the session is not armed yet"
    elif store.is_stale(store.read_beat(sdir / "heartbeat")[0], now, gate.STALE_AFTER):
        why = "the gate heartbeat is stale"
    else:
        return None, ports
    return f"no armed gate on :{port} (session {ports.get('session')}): {why}", None


def read_unread(path: Path) -> tuple[list, int]:
    obs, bad = read_records(path)
    return ([] if bad else obs), bad


def unread_refusal(bad: int, why: str) -> str:
    if bad:
        return f"{bad} malformed unread.jsonl line(s): this session can't open threads; stop and start a new session"
    return why


def thread_allowed(group_id: str, unread_obs: list) -> bool:
    if not unread_obs:
        return False
    return (unread_obs[-1].get("groups") or {}).get(str(group_id)) == 0


HIDDEN_PATH = ("an encoded slash, backslash or dot, a backslash or a dot segment can hide a thread from the rig; "
               "a chat opens only by a plain path at zero unread")


def fence_open(unread_obs: list) -> bool:
    last = unread_obs[-1] if unread_obs else {}
    groups = last.get("groups") or {}
    return bool(groups) and last.get("complete") is True and last.get("dropped") == 0 and all(
        thread_allowed(g, unread_obs) for g in groups)


def thread_refused(group_id: str, unread_obs: list) -> bool:
    return not thread_allowed(group_id, unread_obs) or (fail_closed() and not fence_open(unread_obs))


def chat_page(path: str) -> bool:
    prefix = gate.SITE.thread_prefix
    plain = plain_path(path).lower()
    if gate.SITE.thread_pages and any(c in plain for c in ";()"):
        return True
    segs = [x for x in plain.split("/") if x]
    return len(segs) > len(prefix) and tuple(segs[:len(prefix)]) == prefix


def own_chat_page(url: str, own_fan: dict | None) -> bool:
    site = gate.SITE
    return bool(own_fan) and url in {f"{site.web_origin}{p}/{own_fan['slug']}" for p in site.thread_pages}


def stray_chat(url: str, own_fan: dict | None) -> bool:
    return chat_page(urllib.parse.urlsplit(url).path) and not (
        gate.SITE.thread_verifiable and own_chat_page(url.partition("?")[0].partition("#")[0], own_fan))


def own_chat_refusal(own_fan: dict, unread_obs: list, bad: int = 0):
    if bad:
        return unread_refusal(bad, "")
    if "slug" not in proved_fan(own_fan, unread_obs):
        return ("no inbox row of this session ties that handle to our own fan; "
                f"nav /{'/'.join(gate.SITE.thread_prefix)} first")
    whole = max((i for i, o in enumerate(unread_obs) if o.get("partial") is False), default=None)
    seen = unread_obs[whole:] if whole is not None else []
    if (seen and thread_allowed(own_fan["uid"], seen[:1])
            and all(o.get("dropped") == 0 and (o.get("groups") or {}).get(own_fan["uid"], 0) == 0 for o in seen)):
        return None
    return ("our own fan's chat is not at zero unread in the gate's latest whole-inbox observation; "
            f"nav /{'/'.join(gate.SITE.thread_prefix)} first")


def nav_refusal(url: str, unread_obs: list, bad: int = 0, own_fan: dict | None = None):
    s = urllib.parse.urlsplit((url or "").strip())
    site = gate.SITE
    if f"{s.scheme}://{s.netloc}".lower() != site.web_origin:
        return f"nav under the gate goes to {site.web_origin} only, not {s.scheme}://{s.netloc.rpartition('@')[2]}"
    if hidden_path(s.path):
        return f"nav refused: {HIDDEN_PATH}"
    segs = plain_path(s.path).split("/")[1:]
    prefix = site.thread_prefix
    if site.thread_pages and any(c in plain_path(s.path) for c in ";()"):
        return "nav refused: the site's router reads ; and ( ) as more routes, which can hide a chat"
    if not prefix:
        return f"{site.name} navigation is refused until its thread route is configured"
    if tuple(x.lower() for x in segs[:len(prefix)]) != prefix:
        return None
    root = "/".join(prefix)
    if site.thread_pages and site.thread_verifiable and chat_page(s.path):
        if not own_chat_page(url.strip(), own_fan):
            return f"only our own fan's chat opens on {site.name}, by its plain address"
        return own_chat_refusal(own_fan, unread_obs, bad)
    if site.thread_query and len(segs) == len(prefix):
        chats = urllib.parse.parse_qs(s.query).get(site.thread_query, [])
        if chats and not site.thread_verifiable:
            return f"{site.name} chat navigation is refused until zero unread can be verified"
        if any(thread_refused(c, unread_obs) for c in chats):
            return unread_refusal(bad, "that chat is not at zero unread in the gate's latest unread observation; "
                                  f"nav /{root} first")
    elif not site.thread_query and len(segs) > len(prefix):
        if not site.thread_verifiable:
            return f"{site.name} chat navigation is refused until zero unread can be verified"
        if thread_refused(segs[len(prefix)], unread_obs):
            return unread_refusal(bad, "that thread is not at zero unread in the gate's latest unread observation; "
                                  f"nav /{root} first")
    return None


def plan_thread_query(entry):
    query = gate.SITE.thread_query
    if not query:
        return None
    nav_url = entry.get("nav")
    if nav_url is None and (parent_id := entry.get("parent")):
        nav_url = next((e.get("nav") for e in load_plan() if e["id"] == parent_id), None)
    nav = urllib.parse.urlsplit(nav_url or "")
    return query if query in urllib.parse.parse_qs(nav.query) else None


def click_verb(cmd: str, a):
    if not (fail_closed() or gate.SITE.thread_pages):
        return None
    if cmd in ("tclick", "key"):
        return cmd
    if cmd == "save":
        return "tclick" if a.reset_click else "key" if a.reset_key else None
    return None


def click_refusal(verb: str, tab_url, unread_obs: list, bad: int = 0, own_fan: dict | None = None):
    if not isinstance(tab_url, str):
        return f"{verb} refused: the tab url could not be read"
    path = urllib.parse.urlsplit(tab_url).path
    if hidden_path(path):
        return f"{verb} refused: {HIDDEN_PATH}"
    if gate.SITE.thread_pages and stray_chat(tab_url, own_fan):
        return f"{verb} refused: the tab is on a chat that is not our own fan's"
    prefix = gate.SITE.thread_prefix
    if tuple(x.lower() for x in plain_path(path).split("/")[1:1 + len(prefix)]) != prefix:
        return None
    if gate.SITE.thread_pages:
        return f"{verb} refused: {unread_refusal(bad, '')}" if bad else None
    if fence_open(unread_obs):
        return None
    return unread_refusal(bad, f"{verb} under the thread root /{'/'.join(prefix)} needs every chat at zero unread "
                               "in the gate's latest unread observation")


def target_refusal(at: dict, tab_url):
    if not isinstance(tab_url, str) or not isinstance(at.get("links"), list):
        return "the click target could not be read"
    for href in at["links"]:
        path = urllib.parse.urlsplit(urllib.parse.urljoin(tab_url, str(href))).path
        if hidden_path(path) or chat_page(path):
            return "the click target links to a chat; a chat opens only by nav"
    if at.get("in_chats") is not False:
        return "the click target sits in a list of chats"
    site, segs = gate.SITE, plain_path(urllib.parse.urlsplit(tab_url).path).lower().split("/")[1:]
    if tuple(segs[:len(site.thread_prefix)]) != site.thread_prefix:
        return None
    if not site.inbox_list:
        return f"{site.name}'s inbox list is not known yet (sites.py inbox_list), so a click could open a chat"
    return None if at.get("inbox_seen") is True else "the inbox list is not on the page, so a click could open a chat"


def _redirected(tab_url: str, last_nav) -> bool:
    if not last_nav or last_nav.get("final_url") != strip_tokens(tab_url or ""):
        return False
    to, frm = urllib.parse.urlsplit(tab_url), urllib.parse.urlsplit(last_nav.get("url", ""))
    return to.scheme == "https" and bool(to.hostname) and to.hostname == frm.hostname


LOGIN_ROUTES = ("/login", "/signin", "/sign-in")


def out_route(path: str):
    low = plain_path(path).lower()
    return next((r for r in (*gate.SITE.out_routes, *LOGIN_ROUTES) if low == r.lower() or low.startswith(r.lower() + "/")),
                None)


def save_allowed(entry, tab_url: str, last_nav, identities=()):
    if entry is None:
        return "not a mirror plan entry"
    query = plan_thread_query(entry)
    s = urllib.parse.urlsplit(tab_url or "")
    want = f"{entry['id']}'s {entry.get('template', entry['url'])}"
    if route := out_route(s.path):
        return f"the tab is on {gate.SITE.name}'s out route {route}, not {want}"
    if query and not any(value.strip() for value in urllib.parse.parse_qs(s.query).get(query, ())):
        return f"{entry['id']} needs a settled thread URL with ?{query}=<id>"
    if url_matches(entry["url"], tab_url):
        return None
    if _redirected(tab_url, last_nav) and url_matches(entry["url"], last_nav.get("url", "")):
        return None
    where = f"{s.netloc.rpartition('@')[2]}{gate.redact_path(s.path, identities)}"
    if token_kinds(where.encode()):
        where = "a path holding a token"
    return f"the tab is on {where}, not {want}"


def row_theme(entry) -> str:
    return "dark" if gate.SITE.dark_key and entry.get("variant") == "dark" else "light"


def theme_refusal(theme: str, want: str = "light"):
    if theme == want:
        return None
    return f"the page shows theme {theme!r}; " + ("capture is light only" if want == "light" else "this row is dark only")


WINDOWS = {"desktop": (1440, 980), "phone": (500, 980)}


def width_refusal(width, entry):
    if not gate.SITE.strict:
        return None
    phone = entry.get("variant") == "phone"
    if isinstance(width, (int, float)) and (width < 768 if phone else width >= 1280):
        return None
    return f"the page is {width!r} px wide; this row needs size {'phone' if phone else 'desktop'}"


def theme_js(key: str, theme: str) -> str:
    dark = json.dumps(theme == "dark")
    return (f"(()=>{{localStorage.setItem({json.dumps(key)},{json.dumps(theme)});"
            f"document.body.classList.toggle('darkMode',{dark});"
            f"document.documentElement.classList.toggle('dark',{dark});return true;}})()")


def key_refusal(key: str):
    return None if key in KEYS else f"key {key!r} refused: only {', '.join(KEYS)}"


def asset_wanted(url: str, resource_type: str, mime: str) -> bool:
    s = urllib.parse.urlsplit(url)
    if s.scheme not in ("http", "https"):
        return False
    labels = gate.SITE.user_media_labels
    if labels is None or labels & set((s.hostname or "").lower().split(".")):
        return False
    if resource_type in ("Stylesheet", "Font"):
        return True
    return "svg" in (mime or "") or s.path.lower().endswith(".svg")


def asset_file(url: str) -> str:
    s = urllib.parse.urlsplit(url)
    segs = [re.sub(r"[^A-Za-z0-9._-]", "_", x) for x in s.path.split("/") if x not in ("", ".", "..")]
    segs = [x for x in segs if x.strip(".")] or ["index"]
    host = re.sub(r"[^A-Za-z0-9.-]", "_", s.hostname or "host")
    if url != f"https://{host}/{'/'.join(segs)}" or url != url.lower():
        segs[-1] += "__" + hashlib.sha1(url.encode()).hexdigest()[:8]
    return "/".join(["static", host, *segs])


_CSS_URL = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.S)


def css_font_urls(css: str, base: str) -> list[str]:
    out = []
    for _, ref in _CSS_URL.findall(css):
        url = urllib.parse.urldefrag(urllib.parse.urljoin(base, ref.strip()))[0]
        s = urllib.parse.urlsplit(url)
        if s.scheme in ("http", "https") and s.path.lower().endswith(FONT_EXTS) and url not in out:
            out.append(url)
    return out


def save_args_refusal(entry, a):
    whole_page = row_theme(entry) == "dark" or gate.SITE.strict and entry.get("variant") == "phone"
    if entry["kind"] == "state" and not a.reset_gone and not whole_page:
        return f"save {a.id}: a State needs --reset-key or --reset-click, and --reset-gone"
    return key_refusal(a.reset_key) if a.reset_key else None


def save_meta(entry, a, tab_url: str, last_nav, snap: dict, session: str, now: float) -> dict:
    return {"id": a.id, "kind": entry["kind"], "url": last_nav["url"] if _redirected(tab_url, last_nav) else tab_url,
            "final_url": tab_url, "state": a.state, "opener": a.opener, "settled_selector": a.settled,
            "reset": ({"click": a.reset_click} if a.reset_click else {"key": a.reset_key}) | {"gone": a.reset_gone}
            if a.reset_gone else None,
            "bundle_hash": snap["bundle_hash"], "theme": snap["theme"], "session": session,
            "canvases": snap["canvases"], "shadow_roots": snap["shadow_roots"], "iframes": snap["iframes"],
            "saved_at": now, **({"sheets": snap.get("sheets")} if gate.SITE.strict else {})}


TOKEN_PLACEHOLDER = "capture-token-removed"
_Q = r"""(?:\\*["'`]|\\*u0022|&quot;|&#34;)"""
_NAME = r"(?:(?:access|auth|session|id|refresh)_?token|x-auth-token|data-token|token|jwt|authorization)"
_KEY = rf"(?:(?<!\\){_Q}{_NAME}{_Q}\s*:|(?<![\w-]){_NAME}\s*=)\s*"
_JS_KEY = rf"(?<![\w\\-]){_NAME}\s*:\s*"
_QSECRET = r"(?:(?:bearer|basic)\s+[A-Za-z0-9_\-+/=~%.]{16,}|[A-Za-z0-9_-][A-Za-z0-9_\-+/=~%.]{15,})"
_USECRET = r"(?:(?:bearer|basic)\s+[A-Za-z0-9_\-+/=~%]{16,}|[A-Za-z0-9_-][A-Za-z0-9_\-+/=~%]{15,})"
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_LOOSE_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*\.")
_KEYED = re.compile(rf"(?P<k>{_KEY}|{_JS_KEY})(?P<q>{_Q})(?P<v>{_QSECRET})(?P=q)|(?P<uk>{_KEY})(?P<u>{_USECRET})", re.I)
_KEY_ANY_QUOTES = re.compile(rf"(?:{_KEY}|{_JS_KEY})(?:{_Q})+(?P<v>{_QSECRET}){_Q}|{_KEY}(?P<u>{_USECRET})", re.I)
_HEADER = re.compile(r"(?P<k>(?<![\w-])authorization\s*:\s*(?:bearer|basic)\s+)(?P<v>[A-Za-z0-9_\-+/=~%.]{16,})",
                     re.I)
_LINK_NAME = rf"(?:{_NAME}|password|passwd)"
_QUERY = re.compile(rf"(?P<k>(?:[?&]|&amp;|\\u0026){_LINK_NAME}=)(?P<v>[A-Za-z0-9_\-+/=~%.]+)", re.I)
_ENC = r"%(?:25)*"
_NESTED = re.compile(rf"(?P<k>{_ENC}(?:3F|26){_LINK_NAME}%(?P<d>(?:25)*)3D)(?P<v>(?:(?!%(?P=d)(?:26|23))[A-Za-z0-9_\-+/=~%.])+)", re.I)
_DIGIT = re.compile(r"\d")
_SCHEME = re.compile(r"^(?:bearer|basic)\s+", re.I)
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[\s*1\s*,\s*("(?:[^"\\]|\\.)*")\s*\]\)')


class TokenLeft(Exception):
    pass


def _secret_shaped(m) -> bool:
    return bool(_DIGIT.search(m.group("u"))) and m.string[m.end():m.end() + 1] not in (".", "(")


def strip_tokens(text: str) -> str:
    def keyed(m):
        if m.group("uk") is not None:
            return m.group("uk") + TOKEN_PLACEHOLDER if _secret_shaped(m) else m.group(0)
        return m.group("k") + m.group("q") + TOKEN_PLACEHOLDER + m.group("q")
    for pat in (_HEADER, _NESTED, _QUERY):
        text = pat.sub(lambda m: m.group("k") + TOKEN_PLACEHOLDER, text)
    return _JWT.sub(TOKEN_PLACEHOLDER, _KEYED.sub(keyed, text))


def _flight_text(text: str) -> str:
    parts = []
    for m in _FLIGHT.finditer(text):
        try:
            parts.append(json.loads(m.group(1)))
        except ValueError:
            pass
    return "".join(p for p in parts if isinstance(p, str))


def _text_kinds(text: str) -> list[str]:
    kinds = ["jwt"] if _LOOSE_JWT.search(text) else []
    values = [m.group("v") or m.group("u") for m in _KEY_ANY_QUOTES.finditer(text)
              if m.group("v") or _secret_shaped(m)]
    values += [m.group("v") for pat in (_HEADER, _NESTED, _QUERY) for m in pat.finditer(text)]
    if any(_SCHEME.sub("", v) != TOKEN_PLACEHOLDER for v in values):
        kinds.append("token value")
    return kinds


def token_kinds(blob: bytes) -> list[str]:
    text = blob.decode("latin-1")
    kinds = _text_kinds(text)
    if flight := _flight_text(text):
        kinds += [k for k in _text_kinds(flight) if k not in kinds]
    return kinds


def stage_save(root: Path, entry_id: str, html: str, png: bytes, meta: dict) -> list:
    base = root / "pages" / entry_id
    html_bytes = strip_tokens(html).encode()
    saved = {**meta, "sha256": {"file": hashlib.sha256(html_bytes).hexdigest(),
                               "png": hashlib.sha256(png).hexdigest()}}
    files = [(base.with_name(base.name + ext), label, data) for ext, label, data in (
        (".html", "page html", html_bytes), (".png", "png", png),
        (".meta.json", "meta", strip_tokens(json.dumps(saved, ensure_ascii=False)).encode()))]
    for final, label, data in files:
        for where, blob in (("file name", str(final.relative_to(root)).encode()), (label, data)):
            if kinds := token_kinds(blob):
                raise TokenLeft(f"{' and '.join(kinds)} left in the {where}")
    base.parent.mkdir(parents=True, exist_ok=True)
    staged = []
    for final, _, data in files:
        tmp = final.with_name(f".{final.name}.{os.getpid()}.tmp")
        tmp.write_bytes(data)
        staged.append((tmp, final))
    return staged


def commit_save(staged: list, keep: bool) -> None:
    for tmp, final in staged:
        if keep:
            os.replace(tmp, final)
        else:
            tmp.unlink(missing_ok=True)


async def finish_save(root: Path, entry_id: str, html: str, png: bytes, meta: dict, close_state) -> bool:
    staged = stage_save(root, entry_id, html, png, meta)
    closed = False
    try:
        closed = meta["reset"] is None or (await close_state()) is True
    finally:
        commit_save(staged, keep=closed)
    return closed


def page_targets(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as r:
        return [t for t in json.load(r) if t.get("type") == "page"]


_dlg_id = [9000]


async def call(ws, mid: int, method: str, params: dict | None = None) -> dict:
    await ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))

        # A native dialog blocks the page and Page.navigate never returns. beforeunload/alert: accept; confirm/prompt: DISMISS (auto-confirming an unknown native dialog could commit something destructive).
        if msg.get("method") == "Page.javascriptDialogOpening":
            dtype = (msg.get("params") or {}).get("type", "")
            accept = dtype in ("beforeunload", "alert")
            _dlg_id[0] += 1
            await ws.send(json.dumps({"id": _dlg_id[0],
                                      "method": "Page.handleJavaScriptDialog",
                                      "params": {"accept": accept}}))
            print(f"[js dialog {dtype} -> {'accept' if accept else 'dismiss'}]",
                  file=sys.stderr)
            continue

        if msg.get("id") == mid:
            if "error" in msg:
                raise RuntimeError(json.dumps(msg["error"])[:400])
            return msg.get("result", {})


async def evaluate(ws, mid: int, expr: str):
    res = await call(ws, mid, "Runtime.evaluate", {
        "expression": expr, "returnByValue": True, "awaitPromise": True,
        "userGesture": True,
    })
    if res.get("exceptionDetails"):
        return {"error": str(res["exceptionDetails"])[:400]}
    return res.get("result", {}).get("value")


def bundle_hash(assets: list, web_origin: str = WEB_ORIGIN) -> str:
    for src in assets:
        if m := re.search(r"/main[.-]([0-9a-f]{6,}|[A-Z2-7]{8})(?:[.-][^/]*)?$", urllib.parse.urlsplit(src).path):
            return m.group(1)
    host = urllib.parse.urlsplit(web_origin).hostname
    builds = {v for src in assets if urllib.parse.urlsplit(src).hostname == host
              for v in urllib.parse.parse_qs(urllib.parse.urlsplit(src).query).get("v", [])}
    return builds.pop() if len(builds) == 1 else ""


SNAPSHOT_JS = """(() => {
  const dt = document.doctype ? new XMLSerializer().serializeToString(document.doctype) + '\\n' : '';
  const rgb = el => { if (!el) return null; const m = getComputedStyle(el).backgroundColor.match(/[\\d.]+/g);
    return !m || (m.length > 3 && +m[3] === 0) ? null : m.slice(0, 3).map(Number) };
  const bg = rgb(document.body) || rgb(document.documentElement) || [255, 255, 255];
  const inert = document.implementation.createHTMLDocument('');
  let shadow = 0;
  const sheets = [];
  const copy = node => {
    const c = inert.importNode(node, false);
    if (node instanceof HTMLLinkElement && node.isConnected && node.matches('link[rel~=stylesheet]:not([disabled])')
        && node.href && !node.href.startsWith('data:')) sheets.push(node.href.split('#')[0]);
    const root = node.nodeType === 1 && node.shadowRoot;
    if (root) {
      shadow++;
      const t = inert.createElement('template');
      t.setAttribute('shadowrootmode', 'open');
      for (const sheet of root.adoptedStyleSheets || []) {
        const st = inert.createElement('style');
        st.textContent = [...sheet.cssRules].map(r => r.cssText).join('\\n');
        t.content.appendChild(st);
      }
      for (const k of root.childNodes) t.content.appendChild(copy(k));
      c.appendChild(t);
    }
    const tpl = node instanceof HTMLTemplateElement;
    for (const k of (tpl ? node.content : node).childNodes) (tpl ? c.content : c).appendChild(copy(k));
    return c;
  };
  const html = copy(document.documentElement).outerHTML;
  const assets = [...document.scripts].map(s => s.src).concat(
    [...document.querySelectorAll('link[rel=stylesheet]')].map(l => l.href)).filter(Boolean);
  return {html: dt + html,
          theme: (0.2126 * bg[0] + 0.7152 * bg[1] + 0.0722 * bg[2]) / 255 >= 0.5 ? 'light' : 'dark',
          width: innerWidth, assets, sheets, canvases: document.querySelectorAll('canvas').length,
          shadow_roots: shadow, iframes: document.querySelectorAll('iframe').length};
})()"""


SLICE_BYTES = 1 << 20
_SAVE_BYTES = "globalThis.__captureSaveBytes"
SAVE_HEAD_JS = (f"(async () => {{const s = {SNAPSHOT_JS}; s.href = location.href;"
                "const b = new TextEncoder().encode(s.html); delete s.html;"
                f"{_SAVE_BYTES} = b; const d = new Uint8Array(await crypto.subtle.digest('SHA-256', b));"
                "return {...s, length: b.length, sha256: [...d].map(x => x.toString(16).padStart(2, '0')).join('')};"
                "})()")
CLEAR_JS = f"delete {_SAVE_BYTES}, true"


def slice_js(offset: int, size: int | None = None) -> str:
    size = size or SLICE_BYTES
    return (f"(() => {{const b = {_SAVE_BYTES}.subarray({offset}, {offset + size}); let s = '';"
            "for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192));"
            f"return {{offset: {offset}, data: btoa(s)}};}})()")


class TransferRefused(Exception):
    pass


def transfer_length(head) -> int:
    n = head.get("length") if isinstance(head, dict) else None
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise TransferRefused(f"snapshot failed, no in-page length {strip_tokens(str(head))[:200]}")
    return n


def reassemble(head: dict, slices: list) -> str:
    n = transfer_length(head)
    if not isinstance(head.get("sha256"), str):
        raise TransferRefused("snapshot failed, no in-page sha256")
    buf = bytearray()
    for sl in slices:
        if not isinstance(sl, dict) or sl.get("offset") != len(buf) or not isinstance(sl.get("data"), str):
            raise TransferRefused(f"the slice at byte {len(buf)} is missing or out of order")
        try:
            buf += base64.b64decode(sl["data"], validate=True)
        except ValueError:
            raise TransferRefused(f"the slice at byte {sl['offset']} is not base64") from None
    if len(buf) != n:
        raise TransferRefused(f"read {len(buf)} of {n} bytes")
    if hashlib.sha256(buf).hexdigest() != head["sha256"].lower():
        raise TransferRefused("the read bytes' sha256 differs from the page's")
    try:
        return buf.decode("utf-8")
    except UnicodeDecodeError:
        raise TransferRefused("the read bytes are not UTF-8") from None


async def read_snapshot(ws) -> dict:
    try:
        head = await evaluate(ws, 51, SAVE_HEAD_JS)
        slices = [await evaluate(ws, 56, slice_js(o)) for o in range(0, transfer_length(head), SLICE_BYTES)]
    finally:
        await evaluate(ws, 57, CLEAR_JS)
    return {**head, "html": reassemble(head, slices)}


def closed_shadow_hosts(tree: dict) -> list[str]:
    out, stack = [], [tree]
    while stack:
        n = stack.pop()
        roots = n.get("shadowRoots") or []
        out += [str(n.get("nodeName", "")).lower() for r in roots if r.get("shadowRootType") == "closed"]
        doc = [n["contentDocument"]] if n.get("contentDocument") else []
        stack += reversed([*roots, *(n.get("children") or []), *doc])
    return out


def _refuse(msg: str) -> int:
    print(f"refused: {msg}", file=sys.stderr)
    return 2


def _pop_root(argv: list) -> tuple[Path, list]:
    if "--root" in argv:
        i = argv.index("--root")
        if i + 1 < len(argv):
            return Path(argv[i + 1]).expanduser(), argv[:i] + argv[i + 2:]
    return gate.DEFAULT_ROOT, argv


def _verb_args(cmd: str, rest: list):
    ap = argparse.ArgumentParser(prog=f"drive.py {cmd}")
    if cmd == "save":
        ap.add_argument("id")
        ap.add_argument("--state", required=True)
        ap.add_argument("--opener", required=True)
        ap.add_argument("--settled", required=True)
        ap.add_argument("--reset-key")
        ap.add_argument("--reset-click")
        ap.add_argument("--reset-gone")
        ap.add_argument("--timeout", type=float, default=15.0)
        ap.add_argument("--settle-cap", type=float, default=20.0)
        ap.add_argument("--no-settle", action="store_true")
        a = ap.parse_args(rest)
        if a.reset_key and a.reset_click:
            ap.error("--reset-key and --reset-click are exclusive")
        if bool(a.reset_key or a.reset_click) != bool(a.reset_gone):
            ap.error("--reset-key or --reset-click goes with --reset-gone")
        return a
    elif cmd == "wait":
        ap.add_argument("selector")
        ap.add_argument("--gone", action="store_true")
        ap.add_argument("--timeout", type=float, default=15.0)
    elif cmd == "skip":
        ap.add_argument("id")
        ap.add_argument("--reason", required=True)
        ap.add_argument("--tried", nargs="+", required=True)
    elif cmd in ("tclick", "key"):
        ap.add_argument("arg")
    elif cmd == "theme":
        ap.add_argument("theme", choices=("dark", "light"))
    elif cmd == "size":
        ap.add_argument("size", choices=tuple(WINDOWS))
    return ap.parse_args(rest)


def _plan_entry(entry_id: str, root: Path):
    plan = {e["id"]: e for e in load_plan()}
    entry = plan.get(entry_id)
    if entry is None:
        return None
    creator = next((i for i in store.known_identities(root) if i.get("role") == "creator"), {})
    values = {"username": creator.get("username")} if creator else {}
    return {**entry, "template": entry["url"], "url": fill(entry["url"], values)}


def cmd_skip(a, root: Path, session: str) -> int:
    entry = {e["id"]: e for e in load_plan()}.get(a.id)
    if entry is None:
        return _refuse(f"{a.id} is not a mirror plan entry")
    if not entry.get("optional"):
        return _refuse(f"{a.id} is not optional; only an optional entry can be skipped")
    if not a.reason.strip() or not any(t.strip() for t in a.tried):
        return _refuse("skip needs a --reason and the --tried selectors")
    path = root / "skipped.json"
    rows = [r for r in (store.read_json(path) or []) if r.get("id") != a.id]
    rows.append({"id": a.id, "reason": a.reason, "tried": a.tried, "session": session, "ts": time.time()})
    store.write_json(path, rows)
    print(f"skipped {a.id}")
    return 0


DEEP_JS = ("const vis=e=>e===document.body||e===document.documentElement||e.getClientRects().length>0;"
           "const deep=(sel,all)=>{const out=[];const walk=r=>{for(const e of r.querySelectorAll(sel)){"
           "out.push(e);if(!all)return true;}for(const h of r.querySelectorAll('*'))"
           "if(h.shadowRoot&&walk(h.shadowRoot)&&!all)return true;return false;};walk(document);return out;};")


def deep_js(selector: str, body: str) -> str:
    return f"(()=>{{{DEEP_JS}const sel={json.dumps(selector)};{body}}})()"


def wait_js(selector: str) -> str:
    return deep_js(selector, "return deep(sel,true).some(vis);")


def _chat_target_js() -> str:
    site = gate.SITE
    if not site.thread_pages:
        return ""
    lists = ",".join(filter(None, [*site.chat_lists, site.inbox_list])) or ":not(*)"
    return ("const links=[];let c=false;for(let p=h;p;p=p.parentNode||p.host||null){if(!p.matches)continue;"
            "if(p.hasAttribute('href')){let u=p.getAttribute('href');try{u=new URL(u,document.baseURI).href;}catch(e){}"
            "links.push(u);}"
            f"if(p.matches({json.dumps(lists)}))c=true;}}"
            f"const seen=deep({json.dumps(site.inbox_list or ':not(*)')},true).length>0;")


def tclick_js(selector: str) -> str:
    chats = _chat_target_js()
    return deep_js(selector, "const sized=e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0"
                             "&&e.getClientRects().length>0;};const aim=(e,move)=>{"
                             "if(move)e.scrollIntoView({block:move,inline:move});const r=e.getBoundingClientRect();"
                             "const x=r.left+r.width/2,y=r.top+r.height/2;let h=document.elementFromPoint(x,y);"
                             "while(h&&h.shadowRoot){const i=h.shadowRoot.elementFromPoint(x,y);if(!i||i===h)break;h=i;}"
                             "let n=h;while(n&&n!==e)n=n.parentNode||n.host||null;"
                             + chats +
                             "return {x,y,hit:n===e,by:h?h.tagName:'',"
                             + ("links,in_chats:c,inbox_seen:seen," if chats else "") +
                             "label:(e.innerText||e.getAttribute('aria-label')||e.tagName).slice(0,40)};};"
                             "const at=e=>{let p;for(const m of ['','nearest','center'])if((p=aim(e,m)).hit)break;return p;};"
                             "const all=deep(sel,true).filter(sized);if(!all.length)return null;"
                             "for(const e of all){const p=at(e);if(p.hit)return p;}return at(all[0]);")


def text_js(selector: str) -> str:
    return deep_js(selector, "const e=deep(sel,false)[0];return e?e.innerText.slice(0,4000):'NOT FOUND';")


def probe_js(selector: str) -> str:
    return deep_js(selector, "return deep(sel,true).slice(0,15).map(e=>({v:vis(e),tag:e.tagName.toLowerCase(),"
                             "c:(typeof e.className==='string'?e.className:'').slice(0,70),"
                             "s:e.getRootNode()!==document,"
                             "t:(e.innerText||e.getAttribute('aria-label')||'').trim().replace(/\\s+/g,' ')"
                             ".slice(0,40)}));")


LINKS_JS = deep_js('a,button,[role="button"],[role="tab"]',
                   "const seen=new Set();const out=[];deep(sel,true).forEach(e=>{"
                   "const r=e.getBoundingClientRect();if(r.width<2||r.height<2)return;"
                   "const t=(e.innerText||e.getAttribute('aria-label')||'').trim().slice(0,50);"
                   "const h=e.getAttribute('href')||'';const k=t+'|'+h;if(!t&&!h)return;if(seen.has(k))return;"
                   "seen.add(k);out.push({t,h,tag:e.tagName.toLowerCase(),s:e.getRootNode()!==document});});"
                   "return out;")


CLICK_LANDS = 1.0
SETTLE_WINDOW = 1.0
SETTLE_KEYS = frozenset({"net", "skeletons", "text_len", "text_hash"})


def settle_js(skeleton_selector: str) -> str:
    return deep_js(skeleton_selector,
                   "return new Promise(res=>{let net=0,o=null;try{o=new PerformanceObserver(l=>{"
                   "net+=l.getEntries().length;});o.observe({type:'resource'});}catch(e){net=-1;}"
                   f"setTimeout(()=>{{if(o){{net+=o.takeRecords().length;o.disconnect();}}"
                   "const skip=new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE']);const parts=[];"
                   "const walk=n=>{if(n.nodeType===3){parts.push(n.nodeValue);return;}"
                   "if(n.nodeType===1&&skip.has(n.tagName))return;if(n.shadowRoot)walk(n.shadowRoot);"
                   "for(const k of n.childNodes)walk(k);};walk(document.documentElement);"
                   "const t=parts.join('').replace(/\\d+/g,'0');let h=0x811c9dc5;for(let i=0;i<t.length;i++){"
                   "h=Math.imul(h^t.charCodeAt(i),0x01000193)>>>0;}"
                   "res({net,skeletons:deep(sel,true).filter(vis).length,text_len:t.length,text_hash:h});"
                   f"}},{int(SETTLE_WINDOW * 1000)});}});")


def settle_reason(reads: list):
    cur = reads[-1] if reads else None
    if not isinstance(cur, dict) or not SETTLE_KEYS <= cur.keys():
        return "read failed"
    if cur["net"] != 0:
        return "network"
    if cur["skeletons"]:
        return f"skeleton n={cur['skeletons']}"
    prev = reads[-2] if len(reads) > 1 else None
    if not isinstance(prev, dict) or (prev.get("text_len"), prev.get("text_hash")) != (cur["text_len"],
                                                                                      cur["text_hash"]):
        return "text changing"
    return None


def unsettled_row(entry_id: str, session: str, reason: str, waited: float, now: float) -> dict:
    return {"id": strip_tokens(entry_id), "session": session, "reason": reason, "waited_s": round(waited, 1),
            "at": now}


async def settle(ws, skeleton_selector: str, cap: float):
    start, reads = time.monotonic(), []
    while True:
        t0 = time.monotonic()
        reads.append(await evaluate(ws, 55, settle_js(skeleton_selector)))
        reason, waited = settle_reason(reads), time.monotonic() - start
        if reason is None or waited >= cap:
            return reason, waited
        await asyncio.sleep(max(0.0, SETTLE_WINDOW - (time.monotonic() - t0)))


async def wait_for(ws, selector: str, gone: bool, timeout: float) -> bool:
    end = time.time() + timeout
    js = wait_js(selector)
    while True:
        if (await evaluate(ws, 40, js)) is (not gone):
            return True
        if time.time() >= end:
            return False
        await asyncio.sleep(0.2)


async def press(ws, key: str) -> None:
    code = KEYS[key]
    for typ in ("rawKeyDown", "keyUp"):
        await call(ws, 41, "Input.dispatchKeyEvent", {"type": typ, "key": key, "code": key,
                                                      "windowsVirtualKeyCode": code,
                                                      "nativeVirtualKeyCode": code})


async def settled_href(ws, quiet: float = 2.0, cap: float = 10.0) -> str:
    href, since, waited = await evaluate(ws, 3, "location.href"), 0.0, 0.0
    while since < quiet and waited < cap:
        await asyncio.sleep(0.5)
        waited += 0.5
        now = await evaluate(ws, 3, "location.href")
        since = since + 0.5 if now == href else 0.0
        href = now
    return href


class ClickRefused(Exception):
    pass


async def tclick(ws, selector: str, recheck):
    at = await evaluate(ws, 42, tclick_js(selector))
    if not isinstance(at, dict) or "x" not in at:
        return None
    if at.get("hit") is not True:
        raise ClickRefused(f"{at.get('label')!r} is covered or hidden at its centre; {at.get('by') or 'nothing'} would get the click")
    if r := await recheck():
        raise ClickRefused(r)
    before = await evaluate(ws, 47, "location.href") if gate.SITE.thread_pages else None
    if gate.SITE.thread_pages and (r := target_refusal(at, before)):
        raise ClickRefused(r)
    # Chrome drops synthetic clicks on a background tab; the rig keeps many tabs open.
    await call(ws, 46, "Page.bringToFront")
    base = {"x": at["x"], "y": at["y"], "button": "left", "clickCount": 1}
    await call(ws, 43, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": at["x"], "y": at["y"]})
    await call(ws, 44, "Input.dispatchMouseEvent", {"type": "mousePressed", **base})
    await call(ws, 45, "Input.dispatchMouseEvent", {"type": "mouseReleased", **base})
    if gate.SITE.thread_pages:
        await asyncio.sleep(CLICK_LANDS)
        after = await evaluate(ws, 48, "location.href")
        if not isinstance(after, str) or after != before and chat_page(urllib.parse.urlsplit(after).path):
            await leave_chat(ws)
            raise ClickRefused("the click opened a chat; the tab was sent back to the home page")
    return at["label"]


async def leave_chat(ws) -> None:
    await call(ws, 49, "Page.navigate", {"url": gate.SITE.web_origin + "/"})


def _proved_refusal(sdir: Path):
    ids = store.read_json(sdir / "identities.json") or []
    if len(ids) != 1:
        return f"the session saw {len(ids)} different identities" if ids else "no proved identity in this session yet"
    return None


async def reset_state(ws, a, sdir: Path) -> bool:
    verb = click_verb("save", a)

    async def refusal():
        return verb and click_refusal(verb, await evaluate(ws, 53, "location.href"), *read_unread(sdir / "unread.jsonl"),
                                      store.session_accounts(sdir).get("own_fan"))
    if r := await refusal():
        print(f"refused: reset {r}", file=sys.stderr)
        return False
    if a.reset_click:
        try:
            if await tclick(ws, a.reset_click, refusal) is None:
                return False
        except ClickRefused as e:
            print(f"refused: reset {e}", file=sys.stderr)
            return False
    else:
        await press(ws, a.reset_key)
    return await wait_for(ws, a.reset_gone, True, a.timeout)


async def cmd_save(ws, a, root: Path, session: str) -> int:
    sid = strip_tokens(a.id)
    sdir = store.session_dir(root, session)
    if gate.SITE.strict and (r := _proved_refusal(sdir)):
        return _refuse(f"save {sid}: {r}")
    entry = _plan_entry(a.id, root)
    own_fan = store.session_accounts(sdir).get("own_fan")
    if entry and own_fan and entry["url"].rpartition("/")[0] in gate.SITE.thread_pages:
        entry = {**entry, "url": fill(entry["url"], {"slug": own_fan["slug"]})}
    if entry and "{username}" in entry["url"]:
        return _refuse("the creator username is not read yet; open a page so /account/me is seen")
    if entry and gate.SITE.thread_pages and "{slug}" in entry["url"] and chat_page(entry["url"]):
        return _refuse(f"save {sid}: this session was given no fan of our own, so no chat is saved")
    tab_url = await evaluate(ws, 50, "location.href")
    last_nav = store.read_json(sdir / "last_nav.json")
    ids = store.known_identities(root)
    if r := save_allowed(entry, tab_url, last_nav, ids):
        return _refuse(f"save {sid}: {strip_tokens(r)}")
    if r := save_args_refusal(entry, a):
        return _refuse(r)
    if not await wait_for(ws, a.settled, False, a.timeout):
        return _refuse(f"save {sid}: {strip_tokens(repr(a.settled))} never appeared")
    if not a.no_settle:
        reason, waited = await settle(ws, gate.SITE.skeleton_selector, a.settle_cap)
        if reason is not None:
            with (root / "unsettled.jsonl").open("a") as f:
                f.write(json.dumps(unsettled_row(a.id, session, reason, waited, time.time())) + "\n")
            return _refuse(f"save {sid}: unsettled ({reason}) after {waited:.1f}s")
    tab_url = await evaluate(ws, 50, "location.href")
    if r := save_allowed(entry, tab_url, last_nav, ids):
        return _refuse(f"save {sid}: {strip_tokens(r)}")
    try:
        snap = await read_snapshot(ws)
    except TransferRefused as e:
        return _refuse(f"save {sid}: {e}; nothing written")
    if snap.pop("href", None) != tab_url:
        return _refuse(f"save {sid}: the tab moved while its document was read; nothing written")
    snap["bundle_hash"] = bundle_hash(snap.pop("assets"))
    if gate.SITE.strict and not snap["bundle_hash"]:
        return _refuse(f"save {sid}: the page names no build id; nothing written")
    if r := theme_refusal(snap["theme"], row_theme(entry)) or width_refusal(snap.pop("width", None), entry):
        return _refuse(f"save {sid}: {r}")
    closed = closed_shadow_hosts((await call(ws, 54, "DOM.getDocument", {"depth": -1, "pierce": True}))["root"])
    png = base64.b64decode((await call(ws, 52, "Page.captureScreenshot", {"format": "png"}))["data"])
    if await evaluate(ws, 58, "location.href") != tab_url:
        return _refuse(f"save {sid}: the tab moved before its screenshot was kept; nothing written")
    if gate.SITE.strict and (r := "the session halted" if (sdir / "HALT").exists() else _proved_refusal(sdir)):
        return _refuse(f"save {sid}: {r}; nothing written")
    meta = save_meta(entry, a, tab_url, last_nav, snap, session, time.time())

    try:
        kept = await finish_save(root, a.id, snap["html"], png, meta, lambda: reset_state(ws, a, sdir))
    except TokenLeft as e:
        return _refuse(f"save {sid}: {e}; nothing written")
    if not kept:
        return _refuse(f"save {sid}: reset left {strip_tokens(repr(a.reset_gone))} open; no entry written")
    print(f"saved {a.id}: canvases {snap['canvases']} shadow_roots {snap['shadow_roots']} "
          f"closed_shadow_roots {len(closed)} [{', '.join(dict.fromkeys(closed))}] "
          f"iframes {snap['iframes']} theme {snap['theme']}")
    return 0


def _frames(tree: dict):
    yield tree
    for child in tree.get("childFrames") or ():
        yield from _frames(child)


NOT_KEPT = "No resource with given URL"
ERROR_TYPES = ("text/html", "application/xhtml+xml", "application/json")
_ERROR_BODY = re.compile(rb"(?:\xef\xbb\xbf)?\s*(?:\{|(?:<\?xml[^>]*>\s*|<!--.*?-->\s*)*<(?:!doctype\s+html|html|head|body)\b)", re.I | re.S)


async def fetch_resource(ws, frame_id: str, url: str) -> bytes:
    r = (await call(ws, 62, "Network.loadNetworkResource", {
        "frameId": frame_id, "url": url, "options": {"disableCache": False, "includeCredentials": False},
    })).get("resource") or {}
    stream, status = r.get("stream"), r.get("httpStatusCode")
    chunks = []
    try:
        if not r.get("success") or not stream or (status is not None and not 200 <= status < 300):
            raise RuntimeError(r.get("netErrorName") or f"http {status}")
        kind = next((str(v) for k, v in (r.get("headers") or {}).items() if k.lower() == "content-type"), "")
        if kind.partition(";")[0].strip().lower() in ERROR_TYPES:
            raise RuntimeError("the answer's type says it is a page or an error, not an asset")
        while True:
            c = await call(ws, 63, "IO.read", {"handle": stream})
            d = c.get("data", "")
            chunks.append(base64.b64decode(d) if c.get("base64Encoded") else d.encode())
            if c.get("eof"):
                break
    finally:
        if stream:
            await call(ws, 64, "IO.close", {"handle": stream})
    data = b"".join(chunks)
    if _ERROR_BODY.match(data):
        raise RuntimeError("the answer's body is a page or an error, not an asset")
    return data


_URL_IN_TEXT = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]+")


def log_url(url: str, identities=()) -> str:
    s = urllib.parse.urlsplit(url)
    return strip_tokens(urllib.parse.urlunsplit((s.scheme, s.netloc.rpartition("@")[2],
                                                 gate.redact_path(s.path, identities),
                                                 "{query}" if s.query else "", "")))


def log_error(e: Exception, identities=()) -> str:
    return mask_text(strip_tokens(_URL_IN_TEXT.sub(lambda m: log_url(m[0], identities), str(e))))


def nav_line(url: str, identities) -> str:
    s = urllib.parse.urlsplit(url)
    names = gate._names(identities)
    keys = sorted({gate._query_key(p, names) for p in s.query.split("&") if p})
    return strip_tokens(urllib.parse.urlunsplit((s.scheme, s.netloc.rpartition("@")[2],
                                                 gate.redact_path(s.path, identities),
                                                 "&".join(f"{k}=*" for k in keys), "")))


def _keep(root: Path, rows: list, have: set, url: str, data: bytes, session: str) -> None:
    rel = asset_file(url)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    rows[:] = [r for r in rows if r.get("url") != url and r.get("file") != rel
               or r.get("failed") and r.get("session") != session]
    rows.append({"url": url, "file": rel, "session": session})
    have.add(url)


async def cmd_assets(ws, root: Path, session: str) -> int:
    tree = (await call(ws, 60, "Page.getResourceTree"))["frameTree"]
    path = root / "assets.json"
    rows = store.read_json(path) or []
    kept = passed_sessions(read_audits(root)) | {session}
    bad = {r["url"] for r in rows if r.get("failed") and r.get("session") in kept}
    have = {r.get("url") for r in rows if r.get("session") in kept and r.get("url") not in bad and isinstance(r.get("file"), str)
            and r["file"].startswith("static/") and (root / r["file"]).is_file()
            and (root / r["file"]).stat().st_size > 0}
    ids = store.known_identities(root)
    new, failed = 0, {}

    def fail(url: str, why) -> None:
        failed[url] = why

    def keep(url: str, data: bytes) -> None:
        nonlocal new
        new += 1
        failed.pop(url, None)
        _keep(root, rows, have, url, data, session)
    for fr in _frames(tree):
        fid = fr["frame"]["id"]
        for res in fr.get("resources") or ():
            url, rtype = res.get("url", ""), res.get("type", "")
            if not asset_wanted(url, rtype, res.get("mimeType", "")):
                continue
            if url in have and not (gate.SITE.strict and res.get("failed")):
                continue
            if res.get("failed") or res.get("canceled"):
                fail(url, "canceled" if res.get("canceled") else "load failed")
                continue
            try:
                try:
                    c = await call(ws, 61, "Page.getResourceContent", {"frameId": fid, "url": url})
                    data = base64.b64decode(c["content"]) if c.get("base64Encoded") else c["content"].encode()
                except RuntimeError as e:
                    if NOT_KEPT not in str(e):
                        raise
                    data = await fetch_resource(ws, fid, url)
            except RuntimeError as e:
                fail(url, log_error(e, ids))
                continue
            if not data:
                fail(url, "empty body")
                continue
            keep(url, data)
    for row in [r for r in rows if r.get("session") in kept]:
        url, css = row.get("url") or "", root / (row.get("file") or "")
        if not urllib.parse.urlsplit(url).path.lower().endswith(".css") or not css.is_file():
            continue
        for font in css_font_urls(css.read_text(errors="replace"), url):
            if font in have or not asset_wanted(font, "Font", ""):
                continue
            try:
                data = await fetch_resource(ws, tree["frame"]["id"], font)
            except RuntimeError as e:
                fail(font, log_error(e, ids))
                continue
            if not data:
                fail(font, "empty body")
                continue
            keep(font, data)
    if gate.SITE.strict:
        rows = [r for r in rows if not (r.get("failed") and r["session"] == session and r["url"] in failed)]
        rows += [{"url": url, "session": session, "failed": True} for url in failed]
        rows = [{"ts": time.time(), **r} for r in rows]
    store.write_json(path, rows)
    for url, why in failed.items():
        print(f"assets: failed {log_url(url, ids)}: {why}", file=sys.stderr)
    gaps = asset_gaps([r for r in rows if r.get("session") in kept]) if gate.SITE.strict else []
    print(", ".join([f"assets: {new} new, {sum('file' in r for r in rows)} total, {len(failed)} failed", *gaps]))
    return 1 if failed or gaps else 0


async def main() -> int:
    root, argv = _pop_root(sys.argv[1:])
    if not argv:
        print(__doc__)
        return 1
    cmd, rest = argv[0], argv[1:]
    arg = rest[0] if rest else ""
    port = env_port()
    r, ports = guard(port, cmd, root, time.time())
    if r:
        return _refuse(r)
    a = _verb_args(cmd, rest) if cmd in MIRROR_VERBS else None
    if cmd == "key" and (r := key_refusal(a.arg)):
        return _refuse(r)
    session = str(ports["session"]) if ports else ""
    if cmd == "skip":
        return cmd_skip(a, root, session)
    if cmd == "theme" and not gate.SITE.dark_key:
        return _refuse(f"{gate.SITE.name} has no theme switch configured")
    own_fan = store.session_accounts(store.session_dir(root, session)).get("own_fan") if ports else None

    targets = page_targets(port)
    if not targets:
        print("no page targets — is Chrome running with start_chrome.sh?", file=sys.stderr)
        return 2

    if cmd == "list":
        ids = store.known_identities(root)
        for i, t in enumerate(targets):
            print(f"[{i}] {gate.redact_embedded(t.get('title', ''), ids)[:60]!r}\n"
                  f"     {nav_line(t.get('url', ''), ids)[:140]}")
        return 0

    if ports:
        tgt = next((t for t in targets if t.get("id") == ports.get("capture_target_id")), None)
        if tgt is None:
            return _refuse("the gate's capture tab is gone; gate.py stop and start a new session")
    else:
        tgt = next((t for t in targets if gate.SITE.host_suffix in (t.get("url") or "")), targets[0])

    if cmd == "nav" and own_fan and gate.SITE.thread_pages:
        arg = arg.replace("{slug}", own_fan["slug"])
    if cmd == "nav" and arg.startswith("/"):
        arg = gate.SITE.web_origin + arg
    if cmd == "nav" and (ports or not gate.SITE.thread_verifiable or not gate.SITE.thread_prefix
                         or gate.SITE.thread_pages):
        unread, bad = read_unread(store.session_dir(root, session) / "unread.jsonl") if ports else ([], 0)
        if r := nav_refusal(arg, unread, bad, own_fan):
            return _refuse(r)

    async with websockets.connect(tgt["webSocketDebuggerUrl"],
                                  max_size=100 * 1024 * 1024) as ws:
        # Page domain on for every command: without it the beforeunload dialog event never arrives and the command times out.
        await call(ws, 900, "Page.enable")

        verb = click_verb(cmd, a)

        async def refusal():
            return verb and click_refusal(verb, await evaluate(ws, 3, "location.href"),
                                          *read_unread(store.session_dir(root, session) / "unread.jsonl"), own_fan)
        if r := await refusal():
            return _refuse(r)

        if cmd == "nav":
            await call(ws, 2, "Page.navigate", {"url": arg})
            await asyncio.sleep(3.0)
            final = await settled_href(ws)
            if gate.SITE.thread_pages and (stray_chat(final, own_fan) or chat_page(urllib.parse.urlsplit(final).path)
                                           and not own_chat_page(arg, own_fan)):
                await leave_chat(ws)
                return _refuse("nav landed on a chat it did not ask for; the tab was sent back to the home page")
            nav = {"url": strip_tokens(arg), "final_url": strip_tokens(final), "ts": time.time()}
            if kinds := token_kinds(json.dumps(nav).encode()):
                return _refuse(f"nav: {' and '.join(kinds)} left in the url; last_nav.json not written")
            if ports:
                store.write_json(store.session_dir(root, session) / "last_nav.json", nav)
            print(nav_line(final, store.known_identities(root)))

        elif cmd == "tclick":
            try:
                label = await tclick(ws, a.arg, refusal)
            except ClickRefused as e:
                return _refuse(str(e))
            if label is None:
                print("NOT FOUND")
                return 1
            print(f"tclicked: {label}")
            await asyncio.sleep(1.0)

        elif cmd == "key":
            await press(ws, a.arg)
            print(f"key {a.arg}")

        elif cmd == "theme":
            if not str(await evaluate(ws, 5, "location.href")).startswith(gate.SITE.web_origin + "/"):
                return _refuse(f"theme needs a {gate.SITE.name} page in the tab")
            if await evaluate(ws, 6, theme_js(gate.SITE.dark_key, a.theme)) is not True:
                return _refuse("the page did not take the theme")
            print(f"theme {a.theme}")

        elif cmd == "size":
            width, height = WINDOWS[a.size]
            window = (await call(ws, 5, "Browser.getWindowForTarget"))["windowId"]
            await call(ws, 6, "Browser.setWindowBounds", {"windowId": window, "bounds": {"width": width, "height": height}})
            await asyncio.sleep(1.0)
            print(f"size {a.size}: {await evaluate(ws, 7, 'innerWidth')} px")

        elif cmd == "wait":
            ok = await wait_for(ws, a.selector, a.gone, a.timeout)
            print(f"{'gone' if a.gone else 'present'}: {a.selector}" if ok else f"timeout: {a.selector}")
            return 0 if ok else 1

        elif cmd == "save":
            return await cmd_save(ws, a, root, session)

        elif cmd == "assets":
            return await cmd_assets(ws, root, session)

        elif cmd == "shot":
            res = await call(ws, 1, "Page.captureScreenshot", {"format": "png"})
            path = arg or "/tmp/page.png"
            open(path, "wb").write(base64.b64decode(res["data"]))
            print(path)

        elif cmd == "eval":
            print(json.dumps(await evaluate(ws, 1, arg), indent=2, ensure_ascii=False)[:6000])

        elif cmd == "click":
            js = (f"(()=>{{const e=document.querySelector({json.dumps(arg)});"
                  "if(!e)return 'NOT FOUND';e.scrollIntoView({block:'center'});"
                  "e.click();return 'clicked: '+(e.innerText||e.getAttribute('href')||e.tagName);})()")
            print(await evaluate(ws, 1, js))
            await asyncio.sleep(2.5)


        elif cmd == "type":
            sel = rest[1] if len(rest) > 1 else None
            if sel:
                await evaluate(ws, 1, f"(()=>{{const e=document.querySelector({json.dumps(sel)});"
                                      "if(e){e.focus();return 'focused';}return 'NOT FOUND';})()")
            mid = 10
            for ch in arg:
                # REAL key events: Angular's composer ignores a synthetic .value assignment.
                for typ in ("keyDown", "char", "keyUp"):
                    mid += 1
                    p = {"type": typ, "text": ch, "key": ch}
                    if typ != "char":
                        p = {"type": typ, "key": ch, "text": ch,
                             "unmodifiedText": ch}
                    await call(ws, mid, "Input.dispatchKeyEvent", p)
                await asyncio.sleep(0.12)
            print(f"typed {len(arg)} chars")

        elif cmd == "focus":
            js = (f"(()=>{{const e=document.querySelector({json.dumps(arg)});"
                  "if(!e)return 'NOT FOUND';e.focus();e.click();return 'focused '+e.tagName;})()")
            print(await evaluate(ws, 1, js))


        elif cmd == "insert":
            sel = rest[1] if len(rest) > 1 else "textarea.message-input"
            print(await evaluate(ws, 1,
                f"(()=>{{const e=document.querySelector({json.dumps(sel)});"
                "if(!e)return 'NOT FOUND';e.focus();e.click();return 'focused';})()"))
            # Input.insertText goes through the real editing pipeline so ngModel fires; dispatchKeyEvent alone left the textarea empty.
            mid = 20
            for ch in arg:
                mid += 1
                await call(ws, mid, "Input.insertText", {"text": ch})
                await asyncio.sleep(0.15)
            print("value now:", await evaluate(ws, 99,
                f"(e=>e.type==='password'?'***':e.value)(document.querySelector({json.dumps(sel)}))"))

        elif cmd == "links":
            for it in (await evaluate(ws, 1, LINKS_JS)) or []:
                print(f"  {it['tag'] + ('~' if it.get('s') else ''):8s} {strip_tokens(it['t'])[:45]:45s} {strip_tokens(it['h'])[:60]}")

        elif cmd == "text":
            print(await evaluate(ws, 1, text_js(arg)))

        elif cmd == "probe":
            for i, it in enumerate((await evaluate(ws, 1, probe_js(arg))) or []):
                print(f"  {i:2d} {'V' if it['v'] else '-'} {it['tag'] + ('~' if it.get('s') else ''):11s} "
                      f"{it['c']:70s} {it['t']}")

        else:
            print(f"unknown command {cmd!r}")
            return 1
    return 0


class MaskedStream:
    def __init__(self, inner):
        self.inner = inner

    def write(self, s: str) -> int:
        return self.inner.write(mask_text(mask_secrets(s)))

    def __getattr__(self, name):
        return getattr(self.inner, name)


if __name__ == "__main__":
    sys.stdout, sys.stderr = MaskedStream(sys.stdout), MaskedStream(sys.stderr)
    sys.exit(asyncio.run(main()))
