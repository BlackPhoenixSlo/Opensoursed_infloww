from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "capture"))
os.environ.pop("CAPTURE_SITE", None)

import drive  # noqa: E402
from test_capture_drive import NOW, PORT, TMP, FakeCDP, check, make_root, transfer_replies  # noqa: E402

JSDOM = HERE.parent / "app" / "node_modules" / "jsdom"

SNAPSHOT_HARNESS = r"""
const {JSDOM} = require(process.argv[2]);
const [snapJs, page] = [process.argv[3], process.argv[4]];
const dom = new JSDOM(page, {runScripts: "outside-only"});
const w = dom.window, d = w.document;
let built = 0;
w.customElements.define("x-outer", class extends w.HTMLElement { constructor() { super(); built++; } });
const plain = JSON.stringify(w.eval(snapJs));
const outer = d.querySelector("x-outer");
if (outer) {
  outer.attachShadow({mode: "open"}).innerHTML =
    '<div>Billing Balance<x-inner></x-inner><slot name="s"></slot></div>';
  const inner = outer.shadowRoot.querySelector("x-inner").attachShadow({mode: "open"});
  inner.innerHTML = "<nav>left nav</nav>";
  Object.defineProperty(inner, "adoptedStyleSheets", {value: [{cssRules: [{cssText: "nav { color: red; }"}]}]});
  d.querySelector("x-closed").attachShadow({mode: "closed"}).innerHTML = "<p>closed content</p>";
}
const sheets = () => {
  d.head.insertAdjacentHTML("beforeend", process.argv[5]);
  Object.defineProperty(d.body.appendChild(d.createElement("form")), "matches", {value: "an input named matches"});
  outer.shadowRoot.append(Object.assign(d.createElement("link"), {rel: "stylesheet", href: "css/shadow.css"}));
  return w.eval(snapJs).sheets;
};
const before = built;
const snap = w.eval(snapJs);
console.log(JSON.stringify({plain: JSON.parse(plain), snap, outer: d.documentElement.outerHTML,
                            upgraded: built - before, sheets: sheets()}));
"""

SHADOW_PAGE = ('<!DOCTYPE html><html><head><script src="https://fansly.com/main.3f9a2c1d.js"></script></head>'
               '<body style="background:#fff"><x-outer><span slot="s">light text</span></x-outer>'
               '<x-closed></x-closed><canvas></canvas><iframe></iframe></body></html>')

SHEET_LINKS = ('<base href="https://www.loyalfans.com/">'
               '<link rel="stylesheet" href="https://FONTS.googleapis.com:443/css?family=Open Sans#x">'
               '<link rel="preload stylesheet" href="css/lazy.css?v=2"><link rel="stylesheet" href="off.css" disabled>'
               '<link rel="stylesheet" href="data:text/css,a"><link rel="stylesheet"><link rel="preload" href="b.css">'
               '<template><link rel="stylesheet" href="inert.css"></template>')


def snapshot_js_table(fails):
    node = shutil.which("node")
    if not node or not JSDOM.is_dir():
        fails.append("snapshot_js: node or app/node_modules/jsdom missing, so SNAPSHOT_JS went untested")
        return
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", dir=TMP.name, delete=False) as f:
        f.write(SNAPSHOT_HARNESS)
    p = subprocess.run([node, f.name, str(JSDOM), drive.SNAPSHOT_JS, SHADOW_PAGE, SHEET_LINKS],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        fails.append(f"snapshot_js harness failed: {p.stderr[-400:]}")
        return
    out = json.loads(p.stdout)
    plain, snap = out["plain"], out["snap"]
    check(plain["html"].startswith("<!DOCTYPE html>\n<html>") and "<template" not in plain["html"]
          and plain["shadow_roots"] == 0, f"a page without shadow roots saves as before: {plain['html'][:200]}", fails)
    check(plain["theme"] == "light" and plain["canvases"] == 1 and plain["iframes"] == 1
          and plain["assets"] == ["https://fansly.com/main.3f9a2c1d.js"],
          f"theme, canvases, iframes and assets kept: {plain}", fails)
    want = ('<x-outer><template shadowrootmode="open"><div>Billing Balance<x-inner>'
            '<template shadowrootmode="open"><style>nav { color: red; }</style><nav>left nav</nav></template></x-inner><slot name="s"></slot></div>'
            '</template><span slot="s">light text</span></x-outer>')
    check(want in snap["html"], f"nested open shadow roots saved as declarative templates, adopted sheets as <style>: {snap['html']}", fails)
    check(snap["html"] == "<!DOCTYPE html>\n" + out["outer"].replace(
        '<x-outer><span slot="s">', want[:want.index('<span slot="s">')] + '<span slot="s">'),
        f"only the templates are added to the light DOM: {snap['html']}", fails)
    check("closed content" not in snap["html"] and "<x-closed></x-closed>" in snap["html"],
          f"a closed root's content is never guessed: {snap['html']}", fails)
    check(snap["shadow_roots"] == 2, f"open roots counted through nesting: {snap['shadow_roots']}", fails)
    check(out.get("sheets") == ["https://fonts.googleapis.com/css?family=Open%20Sans", "https://www.loyalfans.com/css/lazy.css?v=2",
                                "https://www.loyalfans.com/css/shadow.css"],
          f"the browser's own urls of the enabled stylesheets, shadow roots included: {out.get('sheets')}", fails)
    check(out["upgraded"] == 0, f"serialising runs no custom element constructor: {out['upgraded']}", fails)
    print("snapshot: open shadow roots as nested declarative templates, light DOM in place, closed never read")


TRANSFER_HARNESS = r"""
const [head, slices, clear] = [process.argv[2], JSON.parse(process.argv[3]), process.argv[4]];
(async () => {
  globalThis.location = {href: 'https://fansly.com/home'};
  const pending = eval(head);
  location.href = 'https://fansly.com/login';
  const h = await pending;
  const out = slices.map(js => eval(js));
  const cleared = eval(clear);
  console.log(JSON.stringify({head: h, slices: out, cleared, left: typeof globalThis.__captureSaveBytes}));
})();
"""


def save_transfer_js_table(fails):
    node = shutil.which("node")
    if not node:
        fails.append("save transfer: node missing, so SAVE_HEAD_JS and slice_js went untested")
        return
    html = "<!DOCTYPE html>\n<html>" + "naïve 😀 " * 9 + "</html>"
    page = json.dumps({"html": html, "theme": "light", "assets": ["a.js"], "canvases": 2})
    head_js = drive.SAVE_HEAD_JS.replace(drive.SNAPSHOT_JS, f"({page})")
    check(head_js != drive.SAVE_HEAD_JS, "SAVE_HEAD_JS wraps SNAPSHOT_JS", fails)
    data = html.encode()
    size = 16
    offsets = list(range(0, len(data), size))
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", dir=TMP.name, delete=False) as f:
        f.write(TRANSFER_HARNESS)
    p = subprocess.run([node, f.name, head_js, json.dumps([drive.slice_js(o, size) for o in offsets]), drive.CLEAR_JS],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        fails.append(f"save transfer harness failed: {p.stderr[-400:]}")
        return
    out = json.loads(p.stdout)
    head = out["head"]
    check(head.get("length") == len(data) and head.get("sha256") == hashlib.sha256(data).hexdigest()
          and "html" not in head and head.get("theme") == "light" and head.get("canvases") == 2,
          f"the head carries the UTF-8 length and sha256, never the html: {head}", fails)
    check(head.get("href") == "https://fansly.com/home",
          f"the head's href is read with the document, before any await: {head.get('href')}", fails)
    check([s["offset"] for s in out["slices"]] == offsets, f"slices echo their offsets: {out['slices']}", fails)
    try:
        got = drive.reassemble(head, out["slices"])
    except drive.TransferRefused as e:
        got = f"refused: {e}"
    check(got == html, f"in-page slices reassemble to the page, multi-byte chars split across slices: {got!r}", fails)
    check(out["cleared"] is True and out["left"] == "undefined", f"CLEAR_JS drops the page copy: {out}", fails)
    print("save transfer: in-page UTF-8 length + sha256, base64 slices by offset, page copy cleared")


DEEP_HARNESS = r"""
const {JSDOM} = require(process.argv[2]);
const exprs = JSON.parse(process.argv[3]);
const dom = new JSDOM('<!DOCTYPE html><html><body><button class="b">Light</button><x-host></x-host>' +
  '<x-closed></x-closed><button class="h" data-hidden>Hidden</button><button class="v" data-hidden>V hidden</button>' +
  '<button class="v">V shown</button><p class="h2"></p><div class="cover"></div></body></html>', {runScripts: "outside-only"});
const w = dom.window, d = w.document;
const hidden = e => e === d.body || e.hasAttribute("data-hidden");
w.Element.prototype.getClientRects = function () { return hidden(this) ? [] : [{width: 10, height: 10}]; };
w.Element.prototype.getBoundingClientRect = function () {
  return hidden(this) ? {left: 0, top: 0, width: 0, height: 0} : {left: 5, top: 5, width: 10, height: 10}; };
let after = null, moves = [];
w.Element.prototype.scrollIntoView = function (o) { moves.push(o.block); if (o.block === after) hit = this; };
Object.defineProperty(w.HTMLElement.prototype, "innerText", {get() { return this.textContent; }});
const host = d.querySelector("x-host").attachShadow({mode: "open"});
host.innerHTML = '<button class="b f" aria-label="Filters">F1</button><x-nested></x-nested>';
host.querySelector("x-nested").attachShadow({mode: "open"}).innerHTML =
  '<a href="/accountstatus" class="deep">Account status</a><button class="only-deep">D</button>';
d.querySelector("x-closed").attachShadow({mode: "closed"}).innerHTML = '<button class="shut">C</button>';
const find = (root, sel) => root.querySelector(sel) ||
  [...root.querySelectorAll("*")].map(h => h.shadowRoot && h.shadowRoot.mode === "open" && find(h.shadowRoot, sel)).find(Boolean);
let hit = null;
const retarget = (root) => { let n = hit; while (n && n.getRootNode() !== root) n = n.getRootNode().host || null; return n; };
d.elementFromPoint = () => retarget(d);
w.ShadowRoot.prototype.elementFromPoint = function () { return retarget(this); };
const out = {};
for (const [k, [js, at]] of Object.entries(exprs)) {
  after = at && at.after; hit = at && !after && find(d, at); moves = []; out[k] = w.eval(js);
  if (after) out[k].moves = moves; }
console.log(JSON.stringify(out));
"""


def deep_query_table(fails):
    node = shutil.which("node")
    if not node or not JSDOM.is_dir():
        fails.append("deep_query: node or app/node_modules/jsdom missing, so the deep selectors went untested")
        return
    clicks = {"click light first": (".b", "button.b"), "click shadow": (".f", ".f"),
              "click nested": (".only-deep", ".only-deep"), "click closed": (".shut", None),
              "click none": (".nope", None), "click visible first": (".v", ".v:not([data-hidden])"),
              "click hidden only": (".h", ".h"), "click covered": (".b", ".cover"),
              "click host, hit in its shadow": ("x-host", ".only-deep"), "click nothing at the centre": (".b", None),
              "click first covered, later clear": (".b", ".f")}
    exprs = {k: (drive.tclick_js(sel), at) for k, (sel, at) in clicks.items()}
    exprs |= {f"scroll {m}": (drive.tclick_js(".h2"), {"after": m}) for m in ("nearest", "center", "never")}
    exprs |= {k: (js, None) for k, js in {
        "wait nested": drive.wait_js(".only-deep"), "wait hidden": drive.wait_js(".h"),
        "wait body": drive.wait_js("body"), "wait html": drive.wait_js("html"),
        "wait closed": drive.wait_js(".shut"),
        "text nested": drive.text_js(".deep"), "text none": drive.text_js(".nope"),
        "probe": drive.probe_js(".b"), "links": drive.LINKS_JS}.items()}
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", dir=TMP.name, delete=False) as f:
        f.write(DEEP_HARNESS)
    p = subprocess.run([node, f.name, str(JSDOM), json.dumps(exprs)], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        fails.append(f"deep_query harness failed: {p.stderr[-400:]}")
        return
    got = json.loads(p.stdout)
    labels = {k: (got[k] or {}).get("label") for k in ("click light first", "click shadow", "click nested",
                                                        "click closed", "click none", "click visible first",
                                                        "click hidden only", "click covered",
                                                        "click first covered, later clear")}
    check(labels == {"click light first": "Light", "click shadow": "F1", "click nested": "D",
                     "click closed": None, "click none": None, "click visible first": "V shown",
                     "click hidden only": None, "click covered": "Light",
                     "click first covered, later clear": "F1"},
          f"tclick: first sized match the centre hit reaches (else the first sized, refused), light DOM first, then open shadow roots at any depth, closed never: {labels}",
          fails)
    hits = {k: (got[k] or {}).get("hit") for k in clicks if got[k]}
    check(hits == {"click light first": True, "click shadow": True, "click nested": True, "click visible first": True,
                   "click covered": False, "click host, hit in its shadow": True,
                   "click nothing at the centre": False, "click first covered, later clear": True},
          f"tclick: the centre hit is the target or inside it through shadow roots, else not: {hits}", fails)
    moves = {m: ((got[f"scroll {m}"] or {}).get("hit"), (got[f"scroll {m}"] or {}).get("moves")) for m in ("nearest", "center", "never")}
    check(moves["nearest"] == (True, ["nearest"]) and moves["center"] == (True, ["nearest", "center"]) and moves["never"][0] is False,
          f"tclick scrolls only a covered target, to the edge first, then to the middle: {moves}", fails)
    waits = {k: got[k] for k in exprs if k.startswith("wait")}
    check(waits == {"wait nested": True, "wait hidden": False, "wait body": True, "wait html": True,
                    "wait closed": False},
          f"wait: shadow matches count, hidden do not, body and html settle without client rects: {waits}", fails)
    check(got["text nested"] == "Account status" and got["text none"] == "NOT FOUND",
          f"text reads a nested shadow element: {got['text nested']!r} {got['text none']!r}", fails)
    check([(x["t"], x["s"]) for x in got["probe"]] == [("Light", False), ("F1", True)],
          f"probe lists light then shadow matches, marked: {got['probe']}", fails)
    links = {(x["tag"], x["t"], x["h"], x["s"]) for x in got["links"]}
    check(links == {("button", "Light", "", False), ("button", "F1", "", True),
                    ("a", "Account status", "/accountstatus", True), ("button", "D", "", True),
                    ("button", "V shown", "", False)},
          f"links lists shadow buttons and links, skips hidden and closed: {links}", fails)
    sent = []

    async def fake_eval(ws, i, js):
        sent.append(js)
        return {"x": 1, "y": 1, "hit": True, "label": "x"} if js == drive.tclick_js("#f") else True

    async def fake_call(ws, i, method, params=None):
        return {}

    async def allow():
        return None
    with patch.object(drive, "evaluate", fake_eval), patch.object(drive, "call", fake_call):
        asyncio.run(drive.wait_for(None, "#w", False, 1.0))
        asyncio.run(drive.tclick(None, "#f", allow))
    check(sent == [drive.wait_js("#w"), drive.tclick_js("#f")],
          "wait, save --settled/--reset-gone and tclick evaluate the deep builders", fails)
    print("deep selectors: tclick, wait, save, links, text and probe pierce open shadow roots, light DOM first")


def closed_roots_table(fails):
    def el(name, children=(), shadow=None, doc=None):
        n = {"nodeType": 1, "nodeName": name, "children": list(children)}
        if shadow:
            n["shadowRoots"] = [shadow]
        if doc:
            n["contentDocument"] = doc
        return n

    def root(kind, children=()):
        return {"nodeType": 11, "nodeName": "#document-fragment", "shadowRootType": kind, "children": list(children)}

    tree = {"nodeType": 9, "nodeName": "#document", "children": [el("HTML", [el("BODY", [
        el("INPUT", shadow=root("user-agent")),
        el("PRIVACY-WEB-MYPRIVACY", shadow=root("open", [el("PRIVACY-WEB-PAYMENT", shadow=root("closed"))])),
        el("IFRAME", doc={"nodeType": 9, "nodeName": "#document", "children": [
            el("HTML", [el("X-CARD", shadow=root("closed"))])]}),
    ])])]}
    got = drive.closed_shadow_hosts(tree)
    check(got == ["privacy-web-payment", "x-card"], f"closed roots named by host, user-agent ignored: {got}", fails)
    check(drive.closed_shadow_hosts({"nodeType": 9, "children": []}) == [], "no roots, no hosts", fails)
    print("closed shadow roots: counted and named by host tag, through open roots and frames")


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def fake_jwt(n: int) -> str:
    return ".".join((b64({"alg": "HS256", "typ": "JWT"}), b64({"sub": f"fake-{n}", "iat": n}), b64({"s": "z" * 9})))


JWT_SHAPE = re.compile(rb"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
PAGE_HEAD = "<!DOCTYPE html>\n<html><head></head><body>"


def needles(jwts=(), opaque=()) -> list[bytes]:
    return [x.encode() for t in jwts for x in t.split(".")[1:] if x] + [o.encode() for o in opaque]


def leaked(root: Path, secrets: list[bytes], extra: str = "", inputs: frozenset = frozenset()) -> list[str]:
    out = []
    for p in sorted(set(root.rglob("*")) - inputs):
        name = str(p.relative_to(root)).encode()
        data = p.read_bytes() if p.is_file() else b""
        for where, blob in (("name", name), ("bytes", data)):
            if JWT_SHAPE.search(blob) or any(n in blob for n in secrets):
                out.append(f"{p.relative_to(root)} {where}")
    if JWT_SHAPE.search(extra.encode()) or any(n in extra.encode() for n in secrets):
        out.append("output")
    return out


def token_page(jwts: list[str], opaque: list[str]) -> str:
    flight = json.dumps(json.dumps({"token": jwts[2], "html": f'<x-a token="{jwts[3]}"></x-a>'}))
    return (PAGE_HEAD + f'<privacy-web-myprivacy token="{jwts[0]}" Authorization=\'Bearer {opaque[0]}\'>'
            '<template shadowrootmode="open"><p>Billing Balance</p></template></privacy-web-myprivacy>'
            f'<privacy-web-floatmenu TOKEN={opaque[1]} data-x="1"></privacy-web-floatmenu>'
            f'<script>window.cfg = {{"session": "{jwts[1]}"}};</script>'
            f'<script>self.__next_f.push([1,{flight}])</script></body></html>')


def token_cdp(snap: dict, tab_url: str, png: bytes, tree: dict):
    replies = transfer_replies(snap, href=tab_url)

    def routes(method, params):
        if method == "Runtime.evaluate":
            expr = params["expression"]
            value = tab_url if expr == "location.href" else replies.get(expr, True)
            return {"result": {"value": value}}
        if method == "Page.captureScreenshot":
            return {"data": base64.b64encode(png).decode()}
        if method == "DOM.getDocument":
            return {"root": tree}
        return {}
    return FakeCDP(routes)


CLOSED_TREE = {"nodeType": 9, "nodeName": "#document", "children": [
    {"nodeType": 1, "nodeName": "PRIVACY-WEB-PAYMENT", "children": [],
     "shadowRoots": [{"nodeType": 11, "shadowRootType": "closed", "children": []}]}]}
PAGE_URL = "https://fansly.com/creator/stats/overview"


def run_save(html: str, png=b"\x89PNG fake", strip=None, tab=PAGE_URL, last_nav=None,
             entry_id="creator/stats/overview", settled="body", settles=True):
    root = make_root()
    if last_nav:
        (root / "sessions" / "s1" / "last_nav.json").write_text(json.dumps(last_nav))
    before = frozenset(root.rglob("*"))
    snap = {"html": html, "theme": "light", "assets": [], "canvases": 0, "shadow_roots": 1, "iframes": 0}
    entry = {"id": entry_id, "kind": "page", "url": "/creator/stats/overview"}
    a = drive._verb_args("save", [entry_id, "--state", "page", "--opener", "-", "--settled", settled,
                                    "--no-settle"])
    out, err = io.StringIO(), io.StringIO()
    patches = [patch.object(drive, "_plan_entry", lambda i, r: entry)]
    if strip:
        patches.append(patch.object(drive, "strip_tokens", strip))
    if not settles:
        async def never(*_):
            return False
        patches.append(patch.object(drive, "wait_for", never))
    with contextlib.ExitStack() as st, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        for pt in patches:
            st.enter_context(pt)
        rc = asyncio.run(drive.cmd_save(token_cdp(snap, tab, png, CLOSED_TREE), a, root, "s1"))
    return rc, root, before, out.getvalue(), err.getvalue()


def saved_html(root: Path) -> str:
    f = root / "pages" / "creator" / "stats" / "overview.html"
    return f.read_text() if f.exists() else ""


def refused_cleanly(name, res, secrets, fails, kind=None):
    rc, root, before, out, err = res
    written = sorted(str(p.relative_to(root)) for p in set(root.rglob("*")) - before)
    check(rc != 0 and all(w in ("pages", "pages/creator", "pages/creator/stats") for w in written),
          f"{name}: save refuses and writes nothing: rc {rc} {written}", fails)
    check((kind is None or kind in err) and "refused" in err and not leaked(root, secrets, out + err, before),
          f"{name}: refusal names the kind, never the value: {err!r}", fails)


def token_save_table(fails):
    jwts = [fake_jwt(i) for i in range(6)]
    opaque = ["opaque" + "Q7" * 12, "plain" + "K3" * 12]
    tab = f"{PAGE_URL}?session={jwts[4]}"
    nav = {"url": f"{PAGE_URL}?next={jwts[5]}", "final_url": drive.strip_tokens(tab)}
    res = run_save(token_page(jwts, opaque), tab=tab, last_nav=nav)
    rc, root, before, out, err = res
    check(rc == 0, f"save with planted tokens still saves: {rc} {err[-300:]}", fails)
    bad = leaked(root, needles(jwts, opaque), out + err, before)
    check(not bad, f"no token-shaped string reaches any written file or line: {bad}", fails)
    html = saved_html(root)
    check(f'token="{drive.TOKEN_PLACEHOLDER}"' in html and f"TOKEN={drive.TOKEN_PLACEHOLDER}" in html
          and f"Authorization='{drive.TOKEN_PLACEHOLDER}'" in html,
          f"attribute values become the placeholder, quoting kept: {html[:400]}", fails)
    check(html.count(drive.TOKEN_PLACEHOLDER) >= 6 and "Billing Balance" in html and 'data-x="1"' in html,
          f"every planted token placeholdered, the rest kept: {html}", fails)
    if rc == 0:
        meta = json.loads((root / "pages" / "creator" / "stats" / "overview.meta.json").read_text())
        check(meta["sha256"]["file"] == hashlib.sha256(html.encode()).hexdigest(),
              "the html digest is of the stripped bytes the manifest will read", fails)
        check(meta["url"].endswith("next=" + drive.TOKEN_PLACEHOLDER)
              and meta["final_url"].endswith("session=" + drive.TOKEN_PLACEHOLDER),
              f"meta urls stripped: {meta['url']} {meta['final_url']}", fails)
    check("closed_shadow_roots 1 [privacy-web-payment]" in out,
          f"save line counts and names the closed root: {out!r}", fails)

    secrets = needles(jwts, opaque)
    refused_cleanly("a token in the screenshot bytes", run_save(token_page(jwts, opaque),
                                                                png=b"\x89PNG" + jwts[0].encode()), secrets, fails, "jwt")
    refused_cleanly("the strip bypassed", run_save(token_page(jwts, opaque), strip=lambda t: t), secrets, fails, "jwt")
    refused_cleanly("a token in the entry id", run_save(PAGE_HEAD + "</body></html>",
                                                        entry_id=f"creator/stats/{jwts[0]}"),
                    needles([jwts[0]]), fails, "file name")
    odd = ".".join((b64({"alg": "HS256"}), b64(" { \"sub\": \"fake-user\" }"), "s" * 20))
    refused_cleanly("the tab on an unplanned path carrying a non-eyJ token",
                    run_save(PAGE_HEAD + "</body></html>", tab=f"https://fansly.com/callback/{odd}"),
                    needles([odd]), fails)
    refused_cleanly("the tab on an unplanned path carrying a token",
                    run_save(PAGE_HEAD + "</body></html>", tab=f"https://fansly.com/callback/{jwts[1]}"),
                    needles([jwts[1]]), fails)
    cb = f"https://fansly.com/callback?token={jwts[2]}"
    rc, root, before, out, err = run_save(PAGE_HEAD + "</body></html>", tab=cb,
                                          last_nav={"url": PAGE_URL, "final_url": drive.strip_tokens(cb)})
    meta_file = root / "pages" / "creator" / "stats" / "overview.meta.json"
    meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
    check(rc == 0 and meta.get("url") == PAGE_URL and not leaked(root, needles([jwts[2]]), out + err, before),
          f"a nav that redirected to a token url saves under the planned url: rc {rc} {meta.get('url')} {err[-200:]}",
          fails)
    for unit, tail in (("\\", ""), ("token=", ""), ("token=a1", "."), ("token=u0022", "")):
        t0 = time.perf_counter()
        stripped = drive.strip_tokens(unit * 8000 + tail)
        drive.token_kinds(stripped.encode())
        took = time.perf_counter() - t0
        check(took < 1.0, f"a long {unit!r} run is linear: {took:.2f}s for 8000", fails)
    sel_jwt = fake_jwt(30)
    refused_cleanly("a settled selector carrying a JWT that never appears",
                    run_save(PAGE_HEAD + "</body></html>", settled=f'[token="{sel_jwt}"]', settles=False), needles([sel_jwt]), fails)
    print("save: tokens stripped from every written file before the write; a survivor refuses the save")


def token_forms_table(fails):
    sec = ["opq" + "Z9" * 10 + str(i) for i in range(21)]

    def push(body: str) -> str:
        return f"<script>self.__next_f.push([1,{json.dumps(body)}])</script>"
    jwe_dir = ".".join(("eyJ" + b64({"alg": "dir", "enc": "A256GCM"})[3:], "", "48V1" + "y" * 10,
                        "5eym" + "z" * 20, "XFBo" + "w" * 16))
    stripped = [
        ("double-escaped attribute in flight data", push(json.dumps(f'<x-a token="{sec[0]}"></x-a>')), [sec[0]]),
        ("token JSON key in flight data", push(json.dumps({"token": sec[1]})), [sec[1]]),
        ("authorization JSON key in flight data", push(json.dumps({"authorization": f"Bearer {sec[2]}"})), [sec[2]]),
        ("raw token JSON key", '<script>window.p={"token":"%s"}</script>' % sec[3], [sec[3]]),
        ("unicode-escaped quotes", '<script>x="<x-a token=\\u0022%s\\u0022>"</script>' % sec[4], [sec[4]]),
        ("unicode-escaped JSON key", '<script>x="\\u0022token\\u0022:\\u0022%s\\u0022"</script>' % sec[5],
         [sec[5]]),
        ("data-token attribute", f'<x-a data-token="{sec[6]}"></x-a>', [sec[6]]),
        ("access_token query", f'<a href="/cb?access_token={sec[7]}&amp;x=1">a</a>', [sec[7]]),
        ("id_token and refresh_token keys", push(json.dumps({"id_token": sec[8], "refresh_token": sec[9]})),
         [sec[8], sec[9]]),
        ("html-escaped quotes", f'<x-a title="token=&quot;{sec[10]}&quot;"></x-a>', [sec[10]]),
        ("camelCase keys in flight data", push(json.dumps({"accessToken": sec[12], "authToken": sec[13],
                                                           "sessionToken": sec[14], "idToken": sec[15],
                                                           "refreshToken": sec[16]})), sec[12:17]),
        ("x-auth-token attribute", f"<x-a X-Auth-Token='{sec[17]}'></x-a>", [sec[17]]),
        ("authorization header text", f"<pre>Authorization: Bearer {sec[18]}</pre>", [sec[18]]),
        ("dotted access_token query", f'<a href="/cb?access_token={sec[19]}.{sec[20]}">a</a>', sec[19:21]),
        ("dotted quoted attribute value", '<x-a token="mF_9.B5f-4.1JqM8QhX"></x-a>', ["mF_9.B5f-4.1JqM8QhX"]),
        ("unquoted camelCase JS key", '<script>window.cfg={accessToken:"opaqueQ7Q7Q7Q7Q7Q7Q7"}</script>',
         ["opaqueQ7Q7Q7Q7Q7Q7Q7"]),
        ("an escaped-ampersand query in flight data", '<script>self.__next_f.push([1,"img?w=640\\u0026token=Opq7Rst8Uvw9Xyz0Abc1"])</script>',
         ["Opq7Rst8Uvw9Xyz0Abc1"]),
        ("a keyed dir JWE", f'<x-a token="{jwe_dir}"></x-a>', [jwe_dir]),
        ("a bearer value starting with a slash", '<auth-widget authorization="Bearer /Abcdef0123456789+/="></auth-widget>',
         ["/Abcdef0123456789+/="]),
        ("a backtick JS key value", "<script>window.cfg={accessToken:`opaqueQ7Q7Q7Q7Q7Q7Q7`}</script>",
         ["opaqueQ7Q7Q7Q7Q7Q7Q7"]),
        ("an unquoted value in page text", "<pre>token=Ab12Cd34Ef56Gh78Ij90</pre>", ["Ab12Cd34Ef56Gh78Ij90"]),
        ("a cookie string in a script", '<script>document.cookie="auth_token=Ab12Cd34Ef56Gh78Ij90"</script>',
         ["Ab12Cd34Ef56Gh78Ij90"]),
        ("a token= string in script JSON", '<script type="application/json">{"c":"token=Ab12Cd34Ef56Gh78Ij90; path=/"}</script>',
         ["Ab12Cd34Ef56Gh78Ij90"]),
        ("a jwt query of any length", '<a href="/in?lang=en&amp;jwt=k7Qz-9">a</a>', ["k7Qz-9"]),
        ("a jwt inside an encoded link", '<a href="/auto?url=https%3A%2F%2Fx.test%2Fin%3Fjwt%3Dk7Qz%252F9%2526m4Rs%26next%3Dhome">a</a>',
         ["k7Qz", "252F9", "m4Rs"]),
        ("a password query", '<a href="/in?password=k7Qz-9">a</a>', ["k7Qz-9"]),
        ("a digit-bearing JS identifier", "<script>let token=defaultAccessTokenV2;</script>", ["defaultAccessTokenV2"]),
    ]
    for name, body, plants in stripped:
        rc, root, before, out, err = run_save(PAGE_HEAD + body + "</body></html>")
        check(rc == 0 and not leaked(root, needles(opaque=plants), out + err, before)
              and drive.TOKEN_PLACEHOLDER in saved_html(root),
              f"{name}: value stripped and saved: rc {rc} {err[-200:]} {saved_html(root)[-300:]}", fails)
    jwe = ".".join(("eyJ" + b64({"alg": "RSA-OAEP", "enc": "A256GCM"})[3:], "OKOaw" + "x" * 30, "48V1" + "y" * 10,
                    "5eym" + "z" * 20, "XFBo" + "w" * 16))
    odd = ".".join((b64({"alg": "HS256"}), "eyAi" + b64({"sub": "fake-odd"}), "s" * 20))
    split_jwt = fake_jwt(20)
    flight = json.dumps({"token": split_jwt}) + "\n"
    refused = [
        ("a JWT split across two flight chunks", push(flight[:20]) + push(flight[20:]), needles([split_jwt]), "jwt"),
        ("a dir JWE with an empty key segment", f'<x-a data-x="{jwe_dir}"></x-a>', needles([jwe_dir]), "jwt"),
        ("a five-part JWE", f'<x-a data-x="{jwe}"></x-a>', needles([jwe]), "jwt"),
        ("a JWT with a non-eyJ payload", f"<script>var a='{odd}'</script>", needles([odd]), "jwt"),
        ("a token value with mismatched quotes", f'<x-a token=\\"{sec[11]}"></x-a>', needles(opaque=[sec[11]]),
         "token"),
    ]
    for name, body, plants, kind in refused:
        refused_cleanly(name, run_save(PAGE_HEAD + body + "</body></html>"), plants, fails, kind)
    clean = (PAGE_HEAD + '<link rel="stylesheet" href="/_next/static/css/a.css?v=1764000000">'
             '<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA'
             'hKmMIQAAAABJRU5ErkJggg==" alt="">'
             '<p style="--token-gap:4px">Your access token expires soon. Token: none.</p>'
             f'<x-a token="{drive.TOKEN_PLACEHOLDER}" data-token=""></x-a>'
             + push('0:["$","div",null,{"className":"p-4","children":"Billing Balance","tokenCount":3,'
                    '"token_type":"bearer","token":null,"authorization":false,'
                    f'"id_token":"{drive.TOKEN_PLACEHOLDER}","href":"/home?tab=1"}}]\n')
             + push('1:I["(app)/page","default"]\n2:{"buildId":"a1b2c3","h":"eyJhbG"}\n')
             + '<script>e.token="".concat(a);n.token=\'\'+e;token=""||t;authorization=""+r;'
               'var h={"Authorization":""+e};let token=getToken();token=(0,a.default)(e);'
               'var token,refresh_token=void 0;s.accessToken=getAccessTokenFromStorage();'
               'u=`/cb?access_token=${encodeURIComponent(n)}`;token=DEFAULT_ACCESS_TOKEN;'
               'token=refreshAccessToken2x(e);token=authStore1Instance.token;'
               'q=`/cb?token=${t}`;'
               'x={token:"getAccessTokenFromStorage()"};y={authorization:"AuthorizationRequired: login"}</script>'
             + "</body></html>")
    rc, root, before, out, err = run_save(clean)
    check(rc == 0 and saved_html(root) == clean,
          f"an ordinary page with Next flight data saves byte for byte: rc {rc} {err[-300:]}", fails)
    print("save: every token form is stripped or refused; an ordinary Next page saves unchanged")


def run_nav(url: str, final: str, identities=None):
    root = make_root()
    if identities is not None:
        (root / "sessions" / "s1" / "identities.json").write_text(json.dumps(identities))
    before = frozenset(root.rglob("*"))
    sent = []

    def routes(method, params):
        sent.append((method, params))
        return {"result": {"value": final}} if method == "Runtime.evaluate" else {}
    cdp = FakeCDP(routes)

    @contextlib.asynccontextmanager
    async def connect(*a, **k):
        yield cdp

    async def nosleep(*a):
        return None
    targets = [{"id": "T1", "type": "page", "url": "https://fansly.com/", "webSocketDebuggerUrl": "ws://fake"}]
    out, err = io.StringIO(), io.StringIO()
    with patch.object(drive, "page_targets", lambda port: targets), \
            patch.object(drive.websockets, "connect", connect), patch.object(drive.asyncio, "sleep", nosleep), \
            patch.object(drive.time, "time", lambda: NOW), patch.dict(os.environ, {"PORT": str(PORT)}), \
            patch.object(sys, "argv", ["drive.py", "--root", str(root), "nav", url]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = asyncio.run(drive.main())
    return rc, root, before, out.getvalue() + err.getvalue(), sent


def nav_strip_table(fails):
    jwt = fake_jwt(9)
    url, final = f"https://fansly.com/home?next={jwt}", f"https://fansly.com/home?session={jwt}"
    rc, root, before, out, sent = run_nav(url, final)
    last_file = root / "sessions" / "s1" / "last_nav.json"
    last = json.loads(last_file.read_text()) if last_file.exists() else {}
    check(rc == 0 and ("Page.navigate", {"url": url}) in sent, f"nav still goes to the typed url: {rc} {out}", fails)
    check(last.get("url", "").endswith("next=" + drive.TOKEN_PLACEHOLDER)
          and last.get("final_url", "").endswith("session=" + drive.TOKEN_PLACEHOLDER),
          f"last_nav.json is stripped: {last}", fails)
    check(not leaked(root, needles([jwt]), out, before), f"nav writes and prints no token: {out!r}", fails)
    odd = ".".join((b64({"alg": "HS256"}), "eyAi" + b64({"sub": "fake-nav"}), "s" * 20))
    rc, root, before, out, sent = run_nav("https://fansly.com/home", f"https://fansly.com/home?session={odd}")
    check(rc != 0 and not (root / "sessions" / "s1" / "last_nav.json").exists() and "jwt" in out
          and not leaked(root, needles([odd]), out, before),
          f"a token the strip misses refuses the nav record, nothing written or printed: {rc} {out!r}", fails)
    ids = [{"role": "creator", "username": "plantedcreator", "displayName": "P", "accountId": "900000000000000001"}]
    for final, want in (
            ("https://fansly.com/@plantedcreator/posts?fan=900000000000000001&tab=1",
             "https://fansly.com/@{username}/posts?fan=*&tab=*"),
            ("https://fansly.com/PlantedCreator", "https://fansly.com/{username}"),
            ("https://fansly.com/messages/900000000000000001", "https://fansly.com/messages/{id}"),
            ("https://fansly.com/home", "https://fansly.com/home")):
        rc, root, before, out, sent = run_nav("https://fansly.com/home", final, ids)
        check(rc == 0 and out.strip() == want and "plantedcreator" not in out.lower()
              and "900000000000000001" not in out, f"nav prints {final!r} redacted: {out!r}", fails)
    print("nav: last_nav.json and the printed url carry no token or identity; a survivor refuses the record")


def mask_stream_table(fails):
    buf = io.StringIO()
    drive.MaskedStream(buf).write("Cookie: sid=abcd" + "9" * 20 + " Bearer zq9X" + "a" * 30 + "\n")
    out = buf.getvalue()
    check("9" * 20 not in out and "a" * 30 not in out and "abcd***" in out,
          f"drive's stdout/stderr wrapper keeps 4 chars + *** of tokens and cookies: {out!r}", fails)
    print("drive output mask: printed tokens and cookies cut to 4 chars + ***")


def main(argv) -> int:
    fails: list[str] = []
    snapshot_js_table(fails)
    save_transfer_js_table(fails)
    deep_query_table(fails)
    closed_roots_table(fails)
    token_save_table(fails)
    token_forms_table(fails)
    nav_strip_table(fails)
    mask_stream_table(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all capture snapshot checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
