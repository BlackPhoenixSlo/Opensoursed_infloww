import json, os, subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import urljoin, urlsplit

HERE=os.path.dirname(os.path.abspath(__file__))
BASE=f"http://localhost:{os.environ.get('PORT','3092')}"
M="/privacy-manager"
FLAG="privacy_manager"
SCRATCH=".scratch/privacy-mirror-check"
HOME_KEY="home/index"
MIRROR="/privacy-mirror/"
CREATOR="of1"
OVERLAY=".dialog-overlay, .el-overlay, [role=dialog][aria-modal=true]"
TOP_BAR="header.privacy-header"
TAB_BAR=".pwt-tab-bar"
SHOWN="return deepAll(arg).map(e => e.checkVisibility({visibilityProperty: true}));"
NO_CREATOR_HINT="No privacy.com.br creator linked yet"
def href_of(key):
    section, _, sub = key.partition("/")
    return f"{M}/{section}" if sub=="index" else f"{M}/{key}"
def key_of(path):
    rest=path.removeprefix(f"{M}/")
    return rest if "/" in rest else f"{rest}/index"
def is_state(key): return key.rsplit("/",1)[-1].startswith("state-")
def frame_src(key): return f"{MIRROR}pages/{key}.html"
def mirror_pages(empty=False):
    return json.loads(subprocess.run(["node","--no-warnings",os.path.join(HERE,"pages.mjs")]+(["--empty-table"] if empty else []),capture_output=True,text=True,check=True).stdout)
RENDER_ARGS="--capture <capture dir> [--plan <mirror_plan.json>]"
def kinds_args(opt): return ["--capture",opt("--capture"),"--plan",opt("--plan",os.path.join(HERE,"../../fansly/capture/mirror_plan.privacy.json"))]
NOT_YET=""
def not_yet(args): return [], []
def deep_links(args): return {}
def state_openers(pages, linked, listed):
    alone=[k for k in pages if is_state(k) and k not in linked]
    return [k for k in alone if k in listed], [
        *((k, "no page links to this State and it is not listed as deep link only") for k in alone if k not in listed),
        *((k, "listed as deep link only, but a page links to it" if k in pages else "listed as deep link only, but the pages table does not have it") for k in listed if k not in alone)]
def shut_backdrops(wires, shut): return [f"{i} -> {href} is {shut[i]}" for i,(cls,href) in enumerate(wires) if cls=="oi-state-backdrop" and i in shut]
def hidden_openers(args): return {}, ()
def state_ways(keys, edges, declared, seen, hidden, one_way):
    problems=[(k, "listed as opened only by a hidden control, but no page links to it or it is gone") for k in hidden if k not in keys]
    for key in keys:
        here=href_of(key); back={here.rsplit("/",1)[0]}|{g for g,t in edges if t==here}
        if key in hidden and here in seen: problems.append((key, "listed as opened only by a hidden control, but a reachable wire opens it"))
        if key not in hidden and here not in seen: problems.append((key, "no chain of reachable wires from a non-State page opens this State"))
        ways=any((here,g) in edges for g in back)
        if key in one_way and not any((here,g) in declared for g in back|{g for g,t in declared if t==here}): problems.append((key, "listed as closed only by a hidden control, but no wire goes back"))
        if key in one_way and ways: problems.append((key, "listed as closed only by a hidden control, but a reachable wire goes back"))
        if key not in one_way and not ways: problems.append((key, f"no reachable wire goes back to its parent or a page that opens it ({', '.join(sorted(g.removeprefix(M) for g in back))})"))
    return problems
def private(value): return value
LOCAL={"localhost","127.0.0.1"}
RELAY=("/health","/livez","/admin/","/auth/","/chatter/","/api/","/img","/events","/push/","/lanes-panel","/t/","/share/","/p/","/.well-known/")
OF={"id":CREATOR,"nickname":"Nova OF","platform":"onlyfans","has_session":True,"is_active":True,"proxy_down":False}
PA={"id":"pa1","nickname":"Paula A","platform":"privacy","has_session":True,"is_active":True,"proxy_down":False}
PB={"id":"pb2","nickname":"Paula B","platform":"privacy","has_session":True,"is_active":True,"proxy_down":False}
ME={CREATOR:{"id":CREATOR,"username":"nova_of","name":"Nova Onlyfans","avatar":"https://img.invalid/a.jpg"},
    "pa1":{"id":"pa1","username":"paula_a","name":"Paula Alpha","avatar":"https://img.invalid/pa.jpg"},
    "pb2":{"id":"pb2","username":"paula_b","name":"Paula Beta","avatar":"https://img.invalid/pb.jpg"}}
PLATFORM_LABEL="privacy.com.br"
LOGIN_PROMPT=f"{PLATFORM_LABEL} Login"
CANCEL_LOGIN=f"""if (window === top) {{ window.__oiLoginCancelled = 0; new MutationObserver(() => {{
  for (const d of document.querySelectorAll('[role=dialog]')) {{
    const t = d.getAttribute('aria-labelledby') && document.getElementById(d.getAttribute('aria-labelledby'));
    const cancel = t?.textContent === '{LOGIN_PROMPT}' && [...d.querySelectorAll('button')].find(b => b.textContent === 'Cancel');
    if (!cancel) continue;
    let mask = d; while (mask.parentElement && mask.parentElement !== document.body) mask = mask.parentElement;
    mask.style.display = 'none'; window.__oiLoginCancelled++; cancel.click();
  }} }}).observe(document, {{ childList: true, subtree: true }}); }}"""
PNG=bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cfc0f01f0005000201a1e1c1f10000000049454e44ae426082")

HOST=urlsplit(BASE).netloc
LAUNCH=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"]
def off_host(url):
    u=urlsplit(url); return u.scheme in ("http","https","ws","wss") and u.netloc!=HOST
def in_mirror_frame(req):
    fr=req.frame
    while fr:
        if urlsplit(fr.url).path.startswith(MIRROR): return True
        fr=fr.parent_frame
    return False
def mirror_write(req):
    try: return req.is_navigation_request() or in_mirror_frame(req) or urlsplit(req.all_headers().get("referer","")).path.startswith(MIRROR)
    except Exception: return True

class OffHost(Exception): pass
def fetched(route, url=None):
    url=url or route.request.url; r=route.fetch(url=url, max_redirects=0); to=urljoin(url, r.headers.get("location") or "")
    if to!=url and off_host(to): raise OffHost(to)
    return r

class Relay:
    def __init__(self, fail):
        self.fail=fail; self.log=[]; self.current="setup"; self.extra=None
        self.flag=True; self.pages=None; self.privacy=False; self.delay={}

    def __call__(self, route):
        req=route.request; u=urlsplit(req.url); p=u.path
        entry={"method":req.method,"url":private(req.url),"page":self.current}; self.log.append(entry)
        if off_host(req.url):
            entry["aborted"]="off localhost"; self.fail(self.current, f"request off localhost aborted: {req.method} {private(req.url)}"); return route.abort()
        if req.method!="GET":
            if p.startswith(MIRROR) or mirror_write(req):
                entry["aborted"]="non-GET from the mirror"; self.fail(self.current, f"non-GET request from the mirror aborted: {req.method} {private(req.url)}"); return route.abort()
            if p.startswith(RELAY): entry["mocked"]=True; return route.fulfill(status=200, content_type="application/json", body="{}")
            return route.continue_()
        try: mirror=in_mirror_frame(req)
        except Exception: mirror=False
        if mirror and not p.startswith((MIRROR,"/img")):
            entry["aborted"]="mirror outside its tree"; self.fail(self.current, f"request from the mirror outside {MIRROR} and /img aborted: {req.method} {private(req.url)}"); return route.abort()
        try:
            if self.extra and self.extra(route, entry): return
        except OffHost as e:
            entry["aborted"]="redirect off localhost"; self.fail(self.current, f"redirect off localhost aborted: {private(str(e))}"); return route.abort()
        if not p.startswith(RELAY): return route.continue_()
        entry["mocked"]=True
        if p.startswith("/img"): return route.fulfill(status=200, content_type="image/png", body=PNG)
        if p=="/events": return route.fulfill(status=200, content_type="text/event-stream", body="")
        if p=="/auth/me": body={"user_id":"u1","username":"tester","is_admin":False}
        elif p=="/chatter/me": body=None
        elif p=="/admin/employees": body={"employees":[{"id":1,"display_name":"Tim","color":"#a78bfa","is_active":True,"chatter_id":None}]}
        elif p=="/admin/accounts": body={"accounts":[OF,*([PA,PB] if self.privacy else [])],"active_account_id":None}
        elif p=="/admin/settings/applied": body={"permissions":{"enforced":self.pages is not None,"pages":self.pages,"scope":"all"},"flags":{FLAG:self.flag}}
        elif p=="/api/of/v2/users/me":
            who=req.headers.get("x-account-id"); body=ME.get(who)
            if who in self.delay: req.frame.page.wait_for_timeout(self.delay[who])
        else: body=[]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

POST="<script>fetch('/admin/oi-plant', {method: 'POST', body: '{}'}).catch(() => {})</script>"
PLANTS={
    "remote-img":'<img src="https://example.org/oi-plant.png" alt="">',
    "post":POST,
    "ip":"<p>198.51<span hidden>x</span>.100.7</p>",
    "name":"<p>brisa<span hidden>x</span>luar</p>",
    "form":'<form method="post" target="_top" action="/admin/oi-plant"></form><script>document.forms[document.forms.length - 1].submit()</script>',
    "preconnect":'<link rel="preconnect" href="https://example.org">',
    "srcdoc-post":f'<iframe srcdoc="{POST}"></iframe>',
    "redirect":"",
}
def redirecting():
    class Answer(BaseHTTPRequestHandler):
        def do_GET(self): self.send_response(302); self.send_header("Location", "http://127.0.0.1:9/oi-plant"); self.end_headers()
        def log_message(self, *_): pass
    server=HTTPServer(("127.0.0.1", 0), Answer); Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/"
def planter(names, key):
    def plant(route, entry):
        if not names or urlsplit(route.request.url).path!=frame_src(key): return False
        r=fetched(route, redirecting() if "redirect" in names else None); entry["planted"]=True
        route.fulfill(response=r, body=r.text().replace("</body>", "".join(PLANTS[n] for n in names)+"</body>", 1)); return True
    return plant

def watch(pg, relay):
    pg.on("pageerror", lambda e: relay.fail(relay.current, f"page error: {private(str(e)[:200])}"))
    pg.on("response", lambda r: urlsplit(r.url).hostname in LOCAL and r.status>=400 and relay.fail(relay.current, f"localhost {r.status}: {private(r.url)}"))

def new_context(browser, relay, theme=None, **opts):
    ctx=browser.new_context(**{"viewport":{"width":1440,"height":900}, "service_workers":"block", **opts})
    if theme: ctx.add_init_script(f"localStorage.setItem('chatterly:theme','{theme}')")
    if not relay.privacy: ctx.add_init_script(CANCEL_LOGIN)
    ctx.route("**/*", relay)
    ctx.route_web_socket(off_host, lambda ws: relay.fail(relay.current, f"websocket off localhost held before connecting: {private(ws.url)}"))
    ctx.on("request", lambda req: off_host(req.url) and relay.fail(relay.current, f"request off localhost seen (redirect hop or popup): {req.method} {private(req.url)}"))
    return ctx

def sign_in(pg, path):
    pg.goto(f"{BASE}{path}", wait_until="load", timeout=90000); pg.wait_for_timeout(3000)
    card=pg.get_by_text("Tim", exact=True)
    if card.count(): card.first.click(); pg.wait_for_timeout(2000)

def mirror_frame(pg, key, timeout=30000):
    want=frame_src(key)
    try: pg.wait_for_function("p => [...document.querySelectorAll('iframe')].some(f => new URL(f.src, location.href).pathname === p && f.contentDocument?.readyState === 'complete')", arg=want, timeout=timeout)
    except Exception: return None
    for _ in range(20):
        el=pg.query_selector(f"iframe[src='{want}']"); fr=el and el.content_frame()
        if fr and urlsplit(fr.url).path==want: return fr
        pg.wait_for_timeout(250)
    return None

DEEP="""const deepAll = (sel) => { const out = []; const walk = (root) => { for (const e of root.querySelectorAll("*")) { if (e.matches(sel)) out.push(e); if (e.shadowRoot) walk(e.shadowRoot); } }; walk(document); return out; };
  const deepHit = (x, y) => { let e = document.elementFromPoint(x, y); for (let n = 0; e?.shadowRoot && n < 32; n++) { const i = e.shadowRoot.elementFromPoint(x, y); if (!i || i === e) break; e = i; } return e; };"""
REACH="data-oi-reach"
PROBE="""([sel, i, scroll]) => {
  DEEP
  for (const e of deepAll("[REACH]")) e.removeAttribute("REACH");
  const a = deepAll(sel)[i];
  if (!a) return {why: "hidden"};
  a.setAttribute("REACH", "");
  if (!a.checkVisibility()) return {why: "hidden"};
  if (scroll) a.scrollIntoView({block: "center", inline: "center"});
  const r = a.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return {why: "zero-size"};
  const fs = a.classList.contains("oi-state-backdrop") ? [.995, .005, .5, .25, .75, .1, .9] : [.5, .2, .8];
  const clip = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  const fe = frameElement, box = fe?.getBoundingClientRect();
  const onTop = (x, y) => !fe || parent.document.elementFromPoint(box.left + fe.clientLeft + x, box.top + fe.clientTop + y) === fe;
  for (const fy of fs) for (const fx of fs) {
    const x = clip(r.left + r.width * fx, Math.max(r.left, 1), Math.min(r.right, innerWidth) - 1), y = clip(r.top + r.height * fy, Math.max(r.top, 1), Math.min(r.bottom, innerHeight) - 1);
    if (deepHit(x, y)?.closest("a") === a && onTop(x, y)) return {x: x - r.left, y: y - r.top};
  }
  return {why: "covered", hover: {x: clip(r.width / 2, 0, innerWidth - r.left - 1), y: clip(r.height / 2, 0, innerHeight - r.top - 1)}};
}""".replace("DEEP", DEEP).replace("REACH", REACH)

SHOWN_PARENT="a => { let p = a.parentElement; while (p && !p.checkVisibility()) p = p.parentElement; return p; }"
def reach(fr, sel, i):
    p=fr.evaluate(PROBE, [sel, i, True]); loc=fr.locator(f"[{REACH}]")
    for _ in range(8):
        if p.get("why")!="zero-size": break
        fr.wait_for_timeout(250); p=fr.evaluate(PROBE, [sel, i, True])
    if p.get("why")=="covered":
        try: loc.hover(position=p["hover"], force=True, timeout=3000)
        except Exception: return loc, p
        for _ in range(12):
            q, p=p, (fr.wait_for_timeout(250), fr.evaluate(PROBE, [sel, i, False]))[1]
            if "x" in p and p==q: break
    elif p.get("why")=="hidden" and loc.count():
        try: loc.evaluate_handle(SHOWN_PARENT).as_element().hover(force=True, timeout=3000)
        except Exception: return loc, p
        fr.wait_for_timeout(300); p=fr.evaluate(PROBE, [sel, i, False])
    return loc, p

OVERLAY_OUTSIDE="return deepAll(arg).some(e => { if (!e.checkVisibility()) return false; const d = e.matches('[role=dialog]') ? e : e.querySelector('[role=dialog]') || e, ov = e.closest('.dialog-overlay, .el-overlay'), r = d.getBoundingClientRect(); if (!r.width || !r.height) return false; const o = ov && ov !== d ? ov.getBoundingClientRect() : {left: 0, top: 0, right: innerWidth, bottom: innerHeight}; return r.left > Math.max(o.left, 0) + 1 || r.top > Math.max(o.top, 0) + 1 || r.right < Math.min(o.right, innerWidth) - 1 || r.bottom < Math.min(o.bottom, innerHeight) - 1; });"

LIGHT_BLOCKS="return deepAll('*').filter(e => { const r = e.getBoundingClientRect(), w = Math.min(r.right, innerWidth) - Math.max(r.left, 0), h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0); if (w <= 0 || h <= 0 || w * h < arg * innerWidth * innerHeight || !e.checkVisibility({visibilityProperty: true, opacityProperty: true})) return false; const c = getComputedStyle(e).backgroundColor.match(/[\\d.]+/g)?.map(Number); return !!c && (c[3] ?? 1) >= 0.5 && (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 > 0.8; }).map(e => `${e.localName}${[...e.classList].map(c => '.' + c).join('')} ${getComputedStyle(e).backgroundColor}`);"
LIGHT_PLACEHOLDERS="return [...new Set(deepAll('*').filter(e => { if (![...e.classList].some(c => /skeleton|placeholder|avatar|shimmer/i.test(c))) return false; const r = e.getBoundingClientRect(); if (r.width <= 0 || r.height <= 0 || r.right <= 0 || r.bottom <= 0 || r.left >= innerWidth || r.top >= innerHeight || !e.checkVisibility({visibilityProperty: true, opacityProperty: true})) return false; const s = getComputedStyle(e); return [s.backgroundColor, ...(s.backgroundImage.match(/rgba?\\([^)]*\\)/g) || [])].some(x => { const c = x.match(/[\\d.]+/g)?.map(Number); return !!c && (c[3] ?? 1) >= 0.5 && (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 > 0.8; }); }).map(e => `${e.localName}${[...e.classList].map(c => '.' + c).join('')} ${getComputedStyle(e).backgroundColor}`))];"
def deep(fr, body, arg=None):
    return fr.evaluate(f"(arg) => {{ {DEEP} {body} }}", arg)

def links(fr, sel):
    return deep(fr, "return deepAll(arg).map(a => ({path: new URL(a.href, location.href).pathname, nav: !!a.closest('[data-oi-nav]')}));", sel)

REFS=r"""host => {
  const urls = [], skip = /^(data|blob|about|javascript):/i;
  const css = (text, base) => { for (const m of text.matchAll(/url\(\s*(['"]?)(.*?)\1\s*\)/g)) urls.push([m[2], base]); };
  const sheets = list => { for (const sh of list) { let text = ""; try { text = [...sh.cssRules].map(r => r.cssText).join("\n"); } catch {} css(text, sh.href || document.baseURI); } };
  const sweep = root => {
    for (const el of root.querySelectorAll("[src],[srcset],[href],[poster],[action],[data],[style],meta[http-equiv=refresh i]")) {
      for (const a of ["src", "href", "poster", "action", "data"]) if (el.hasAttribute(a)) urls.push([el.getAttribute(a), document.baseURI]);
      if (el.hasAttribute("srcset")) for (const c of el.getAttribute("srcset").split(",")) urls.push([c.trim().split(/\s+/)[0], document.baseURI]);
      if (el.hasAttribute("style")) css(el.getAttribute("style"), document.baseURI);
      if (el.localName === "meta") { const m = /url\s*=\s*['"]?([^'"]*)/i.exec(el.content || ""); if (m) urls.push([m[1], document.baseURI]); }
    }
    sheets([...root.styleSheets, ...(root.adoptedStyleSheets || [])]);
    for (const el of root.querySelectorAll("*")) if (el.shadowRoot) sweep(el.shadowRoot);
  };
  sweep(document);
  return urls.flatMap(([u, base]) => {
    u = (u || "").trim();
    if (!u || u.startsWith("#") || skip.test(u)) return [];
    try { const r = new URL(u, base); return r.host === host ? [] : [r.href]; } catch { return [u]; }
  });
}"""
def refs(pg, where, fail):
    for f in pg.frames:
        try: off=f.evaluate(REFS, HOST)
        except Exception as e: fail(where, f"ref sweep failed in {private(f.url)}: {private(str(e).splitlines()[0][:120])}"); continue
        for u in sorted(set(off)): fail(where, f"off-host ref in {private(f.url)}: {private(u)}")

DARK_KEYS=("home/index","profile/index","chat/index")
DARK_FRAME="() => { const h = document.documentElement; return h.getAttribute('data-theme') === 'dark' && h.classList.contains('dark-mode') && !document.body?.classList.contains('light-mode'); }"
DARK_FRAME_EARLY=DARK_FRAME

DAY_CELL=".el-date-table td, .day-number, .dp__cell_inner"
TEXT="""(root) => {
  root = root === "body" ? document.body : document.documentElement;
  if (!root) return "";
  const day = (e) => e.matches("DAY_CELL") && /^\\s*\\d{1,2}\\s*$/.test(e.textContent);
  const into = new Set();
  const mark = (e) => { for (let n = e; n && !into.has(n); ) { into.add(n); n = n.parentNode || n.host; } };
  const walk = (r) => { for (const e of r.querySelectorAll("*")) { if (e.shadowRoot) { mark(e); walk(e.shadowRoot); } else if (day(e)) mark(e); } };
  walk(document);
  const parts = [];
  // checkVisibility() is false for display:contents (no box), yet its children render.
  const contents = (e) => getComputedStyle(e).display === "contents";
  const shown = (e) => { while (e && e.nodeType === 1 && contents(e)) e = e.parentElement || e.parentNode?.host; return !!e && (e.nodeType !== 1 || e.checkVisibility({visibilityProperty: true})); };
  const visit = (n) => {
    if (n.nodeType === 3) { if (shown(n.parentElement || n.parentNode?.host)) parts.push(n.data); return; }
    if (n.nodeType === 11) return n.childNodes.forEach(visit);
    if (n.localName === "slot") { const a = n.assignedNodes({flatten: true}); return (a.length ? a : [...n.childNodes]).forEach(visit); }
    if (n.nodeType !== 1 || /^(script|style|template|noscript)$/.test(n.localName) || day(n)) return;
    if (contents(n)) { if (shown(n)) (n.shadowRoot || n).childNodes.forEach(visit); return; }
    if (!n.checkVisibility({visibilityProperty: true})) return;
    const block = !getComputedStyle(n).display.startsWith("inline");
    if (block) parts.push("\\n");
    if (n.shadowRoot) visit(n.shadowRoot);
    else if (!into.has(n)) parts.push(n.innerText);
    else n.childNodes.forEach(visit);
    if (block) parts.push("\\n");
  };
  visit(root);
  return parts.join("");
}""".replace("DAY_CELL", DAY_CELL)

def text(fr, root="body"): return fr.evaluate(TEXT, root)

def click_first(fr, sel, indices, **kw):
    for i in indices:
        loc, p=reach(fr, sel, i)
        if "x" in p: loc.click(position={"x":p["x"],"y":p["y"]}, timeout=5000, **kw); return i
    raise RuntimeError(f"no reachable {sel} among {len(indices)} candidate(s)")
