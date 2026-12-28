import json, multiprocessing as mp, os, re, subprocess, sys, time
from fnmatch import fnmatchcase
from playwright.sync_api import sync_playwright
from mocks import BASE, CREATOR, LAUNCH, M, Relay, href_of, is_state, mirror_frame, mirror_pages, new_context, sign_in, watch
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
OUT=os.path.join(REPO,".scratch/privacy-mirror-check/clickall")
VIEWPORTS={"desktop":{"viewport":{"width":1440,"height":900}},"phone":{"viewport":{"width":390,"height":844},"is_mobile":True,"has_touch":True}}
MODAL="[data-radix-popper-content-wrapper], [role=dialog], [role=menu], .dialog-overlay, .el-overlay"
SETTLE_MS=600
NAV_WAIT_S=15
ANSWER_S=5
BOTH=("desktop","phone")
PHONE=("phone",)
INERT=[
    {"pages":"*", "sig":"a [nav.sidebar]", "label":"Ajuda", "viewports":BOTH, "kind":"external", "reason":"sidebar help link, leaves for the off-site help centre"},
    {"pages":"*", "sig":"a [nav.sidebar]", "label":"Meu Privacy", "viewports":BOTH, "kind":"not-mirrored", "reason":"sidebar link to myprivacy; the capture holds no myprivacy page (plan row optional)"},
    {"pages":"home/index", "sig":"a [page]", "label":"Meu Privacy", "viewports":BOTH, "kind":"not-mirrored", "reason":"feed link to myprivacy; the capture holds no myprivacy page (plan row optional)"},
    {"pages":"profile/index", "sig":"button.subscribe [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"Assinar on the profile starts a paid subscription"},
    {"pages":"home/state-post-create", "sig":"button.dialog-submit [div.dialog-content]", "label":"Publicar", "viewports":BOTH, "kind":"covered", "covered_by":"frame a [div.dialog-overlay]", "reason":"capture CSS gives the dialog no position or z-index, so the State backdrop wire lies over it; Publicar would post (write)"},
    {"pages":["home/state-avatar-menu","chat/state-filters","chat/state-thread-menu"], "sig":"div.menu-item [div.dropdown-menu]", "label":None, "viewports":BOTH, "kind":"covered", "covered_by":"frame a [page]", "reason":"the fixture's menus have no position or z-index, so the State backdrop wire lies over their items"},
    {"pages":"home/state-phone-menu", "sig":None, "label":None, "viewports":PHONE, "kind":"not-mirrored", "reason":"phone menu inicial: no viewport verb opens it, State skipped (routes doc Variant rows)"},
    {"pages":"chat/state-phone-floating-menu", "sig":None, "label":None, "viewports":PHONE, "kind":"not-mirrored", "reason":"phone menu flutuante: no viewport verb opens it, State skipped (routes doc Variant rows)"},
]
PERIOD="myprivacy/state-extrato-period"
PICKER_HEADER="frame div.el-date-range-picker__header [div.el-popper]"
INERT_REAL=[
    {"pages":"follow/subscriptions", "sig":"div.privacy-header--logo [page]", "label":"Privacy home page", "viewports":BOTH, "kind":"covered", "covered_by":"frame privacy-web-onboarding [page]", "reason":"this route opens the subscription manager as a modal over the whole viewport, header included, as on the live site"},
    {"pages":"settings/becomecreator", "sig":"div.privacy-header--logo [page]", "label":"Privacy home page", "viewports":BOTH, "kind":"covered", "covered_by":"frame privacy-web-stepflow [page]", "reason":"the become-creator step flow is full screen over the header, as on the live site"},
    {"pages":"profile/index", "sig":"button.text-menu-profile.text-muted-tabs.view-switch [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"posts/media view switch; only the posts view is captured"},
    *({"pages":PERIOD, "sig":f"td.{c} [div.el-popper]", "label":None, "viewports":BOTH, "kind":"platform-disabled", "reason":"the date picker disables days outside the statement range; a disabled day takes no click on the live site either"} for c in ("disabled.normal","disabled.prev-month","disabled.next-month")),
    *({"pages":PERIOD, "sig":f"td.{c} [div.el-popper]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"picking a day changes the statement range; no picked-range State is captured"} for c in ("available","available.today","prev-month")),
    *({"pages":PERIOD, "sig":f"button.{a}.el-picker-panel__icon-btn [div.el-popper]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"month/year paging in the date picker; only the open month pair is captured"} for a in ("arrow-left","arrow-right","d-arrow-left","d-arrow-right")),
    *({"pages":PERIOD, "sig":f"button.{a}.el-picker-panel__icon-btn.is-disabled [div.el-popper]", "label":None, "viewports":BOTH, "kind":"covered", "covered_by":PICKER_HEADER, "reason":"a disabled picker arrow has pointer-events none, so a click lands on the header behind it, as on the live site"} for a in ("arrow-left","arrow-right","d-arrow-left","d-arrow-right")),
]
def inert_for(args): return INERT_REAL if "--real-tree" in args else INERT

CHROME="nav, footer, aside, [data-oi-nav]"
SHARED="""const chrome = "CHROME";
  const landOf = (e, modal) => { const l = e.closest(modal + ", " + chrome); return l ? l.localName + (l.classList[0] ? "." + l.classList[0] : "") : "page"; };""".replace("CHROME", CHROME)

CONTROLS="a, button, summary, select, [role=button], [role^=menuitem], [role=option], [role=tab], [role=switch], [role=checkbox], [role=radio], [role=link], .btn, input:is([type=button], [type=submit], [type=reset], [type=image], [type=checkbox], [type=radio]), [tabindex]:not([tabindex='-1'])"
CURRENT="[aria-current=page], [aria-selected=true]"
COLLECT="""([modal, scope]) => {
  const root = (scope && document.querySelector(scope)) || document.body;
  const cur = (e) => e && e.nodeType === 1 ? getComputedStyle(e).cursor : "";
  const set = new Set();
  for (const e of root.querySelectorAll("CONTROLS"))
    set.add(e.matches("a.oi-state-link") && e.parentElement !== root ? e.parentElement : e);
  for (const e of root.querySelectorAll("*")) if (cur(e) === "pointer" && cur(e.parentElement) !== "pointer") set.add(e.matches("a.oi-state-link") ? e.parentElement : e);
  const same = (a, b) => { const r = a.getBoundingClientRect(), s = b.getBoundingClientRect(); return Math.abs(r.x - s.x) < 3 && Math.abs(r.y - s.y) < 3 && Math.abs(r.width - s.width) < 3 && Math.abs(r.height - s.height) < 3; };
  const els = [...set].filter((e) => {
    for (let p = e.parentElement; p; p = p.parentElement) if (set.has(p) && (p.matches("a[href], button") || same(p, e))) return false;
    const r = e.getBoundingClientRect();
    return e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && r.width >= 1 && r.height >= 1;
  });
  window.__oiCA = els;
  SHARED
  const current = "CURRENT";
  const shown = new URL(parent.location.href);
  const samePage = (e) => {
    const a = e.closest("a[href]") || e.querySelector(":scope > a.oi-state-link[href]"), h = a?.getAttribute("href");
    if (h && !h.startsWith("#")) {
      const u = new URL(a.href);
      return u.origin === shown.origin && u.pathname === shown.pathname && [...u.searchParams].every(([k, v]) => shown.searchParams.get(k) === v);
    }
    const t = e.closest(current);
    if (!t) return false;
    for (let p = e; p !== t; p = p.parentElement) if (p.matches("a[href], button, [role=button], .btn, [tabindex]")) return false;
    return true;
  };
  const wiring = (e) => JSON.stringify([!!e.disabled, !!e.checked, !!e.closest(".oi-dead"), [e.closest("a[href]"), ...e.querySelectorAll("a[href]")].map((a) => a && [a.getAttribute("href"), a.target]),
    [...e.querySelectorAll("input")].map((i) => [i.type, i.disabled]),
    [...e.attributes].filter((a) => /^(data-|aria-|on|href$|type$|name$|role$|for$)/.test(a.name)).map((a) => [a.name, a.value])]);
  return els.map((e) => {
    const own = e.matches("a.oi-state-backdrop") ? "backdrop" : (e.getAttribute("aria-label") || e.textContent || e.getAttribute("title") || "").replace(/\\s+/g, " ").trim().slice(0, 40);
    return { tag: e.localName, classes: [...e.classList], landmark: landOf(e, modal),
      label: own, modal: !!e.closest(modal), chrome: !!e.closest(chrome), select: e.localName === "select" && !e.disabled, same: samePage(e), wiring: wiring(e) };
  });
}""".replace("SHARED", SHARED).replace("CONTROLS", CONTROLS).replace("CURRENT", CURRENT)
def same_control(c): return (c["sig"], c["label"])

PROBE="""([i, modal]) => {
  const e = window.__oiCA?.[i];
  if (!e || !e.isConnected) return { stale: true };
  if (!e.checkVisibility()) return { why: "hidden" };
  e.scrollIntoView({ block: "center", inline: "center" });
  const r = e.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return { why: "zero-size" };
  const fe = frameElement, box = fe?.getBoundingClientRect();
  const fs = e.matches("a.oi-state-backdrop") ? [.995, .005, .5, .25, .75] : [.5, .2, .8];
  const clip = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  const misses = [];
  const deepAt = (x, y) => { let h = document.elementFromPoint(x, y); while (h?.shadowRoot) { const i = h.shadowRoot.elementFromPoint(x, y); if (!i || i === h) break; h = i; } return h; };
  for (const fy of fs) for (const fx of fs) {
    const x = clip(r.left + r.width * fx, Math.max(r.left, 1), Math.min(r.right, innerWidth) - 1), y = clip(r.top + r.height * fy, Math.max(r.top, 1), Math.min(r.bottom, innerHeight) - 1);
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(hit === e || e.contains(hit))) { misses.push({ where: "frame", hit, deep: deepAt(x, y) }); continue; }
    if (!fe) return { x, y };
    const tx = box.left + fe.clientLeft + x, ty = box.top + fe.clientTop + y, top = parent.document.elementFromPoint(tx, ty);
    if (top === fe) return { x: tx, y: ty };
    misses.push({ where: "top", hit: top });
  }
  SHARED
  const layer = "a.oi-state-backdrop, " + modal;
  const up = (h) => { for (; h; h = h.getRootNode().host) if (h.closest(layer)) return true; return false; };
  const parkedIn = (e) => { for (let p = e; p; p = p.parentElement) if (getComputedStyle(p).position === "fixed") { const q = p.getBoundingClientRect(); return q.right <= 0 || q.left >= innerWidth || q.bottom <= 0 || q.top >= innerHeight ? p : null; } return null; };
  const mid = up(deepAt(innerWidth / 2, innerHeight / 2));
  const m0 = misses.find((m) => m.hit) || misses[0], parked = m0.hit ? null : parkedIn(e), h = m0.hit || parked;
  return { why: "covered", where: parked ? "parked" : m0.where, by: h ? { tag: h.localName, classes: [...h.classList], landmark: landOf(h, modal) } : null,
    behind: !e.closest(layer) && misses.every((m) => m.where === "frame" && (m.hit ? up(m.deep) : mid)) };
}""".replace("SHARED", SHARED)

SNAP="""() => { let n = 0, h = 0;
  const endless = document.getAnimations().filter((a) => a.effect?.getComputedTiming().iterations === Infinity).map((a) => a.effect.target);
  for (const e of document.body.querySelectorAll("*")) {
    if (endless.some((t) => t?.contains(e))) continue;
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const r = e.getBoundingClientRect(); n++;
    const k = `${Math.round(r.x + scrollX)},${Math.round(r.y + scrollY)},${Math.round(r.width)},${Math.round(r.height)},${e.getAttribute("class")},${e.getAttribute("aria-selected")},${e.getAttribute("aria-expanded")};`;
    for (let i = 0; i < k.length; i++) h = (h * 31 + k.charCodeAt(i)) % 1000000007;
  }
  return n + ":" + h + ":" + [...document.querySelectorAll("input[type=checkbox], input[type=radio]")].map((i) => +i.checked).join("") + ":" + location.href.split("#")[0];
}"""

def signature(tag, classes, landmark):
    keep=sorted(c for c in classes if not c.startswith("oi-") and not re.search(r"[:\[\]/]", c))[:4]
    return f"{tag}{''.join('.'+c for c in keep)} [{landmark}]"

QUIET_MS=800
HOVER_S=3
FRAME_ERR=re.compile(r"detached|context was destroyed|Cannot find context|of null")
class NoFrame(Exception): pass
class Retry(Exception): pass
def frame_err(e): return isinstance(e, Retry) or bool(FRAME_ERR.search(str(e)))
def reason(e): return (str(e).splitlines() or [type(e).__name__])[0][:120]

def go(pg, url):
    for left in (3, 2, 1, 0):
        try: return pg.goto(url, wait_until="load", timeout=90000)
        except Exception as e:
            if not left or not re.search(r"interrupted by another navigation|net::ERR_ABORTED", str(e)): raise
            try: pg.wait_for_load_state("load", timeout=30000)
            except Exception: pass
            pg.wait_for_timeout(500)

def settled(pg, key, timeout=20):
    last=None; since=time.time(); end=since+timeout
    while time.time()<end:
        fr=mirror_frame(pg, key, 1000)
        if fr is None or fr is not last or fr.is_detached(): last=fr; since=time.time()
        elif time.time()-since>=QUIET_MS/1000: return fr
        pg.wait_for_timeout(100)
    return None

def worker(jobs, results, claims, lock):
    failures=[]
    def fail(where, msg): failures.append(f"{where}: {msg}")
    relay=Relay(fail); hits={"n":0}; ctxs={}; navigations={}; flying=set()
    def page_for(vp):
        if vp not in ctxs:
            ctx=new_context(b, relay, **VIEWPORTS[vp]); pg=ctx.new_page()
            ctx.on("page", lambda np: np is not pg and (hits.__setitem__("n", hits["n"]+1), np.close()))
            def started(request):
                if request.is_navigation_request():
                    navigations[request.frame] = (request, None)
                    if request.frame == pg.main_frame:
                        hits["n"] += 1
                elif not navigations and request.resource_type != "eventsource":
                    flying.add(request)

            def finished(request):
                response = request.response() if request.is_navigation_request() else None
                if response and navigations.get(request.frame, (None,))[0] == request:
                    navigations[request.frame] = (request, response)

            watch(pg, relay)
            pg.on("request", started)
            pg.on("requestfinished", finished)
            for ended in ("requestfinished", "requestfailed"): pg.on(ended, lambda request: flying.discard(request))
            pg.on("filechooser", lambda fc: hits.__setitem__("n", hits["n"]+1))
            pg.on("dialog", lambda d: (hits.__setitem__("n", hits["n"]+1), d.dismiss()))
            sign_in(pg, f"{M}/home?creator={CREATOR}"); ctxs[vp]=pg
            wide=pg.evaluate("document.documentElement.clientWidth") if VIEWPORTS[vp].get("is_mobile") else None
            if wide and wide!=VIEWPORTS[vp]["viewport"]["width"]: raise RuntimeError(f"{vp}: the page is laid out {wide} px wide, so this is no phone run")
        return ctxs[vp]
    def run(job):
        vp, key=job; relay.current=f"{vp} {key}"
        pg=page_for(vp); rows=[]; behind=[]; here={"fr":None,"cur":[],"stale":False,"retries":0}
        path=href_of(key)
        def load():
            go(pg, f"{BASE}{path}?creator={CREATOR}")
            if not mirror_frame(pg, key): go(pg, f"{BASE}{path}?creator={CREATOR}")
            return settled(pg, key)
        def find(): return settled(pg, key, 10)
        def collect(fr):
            seen={}; out=[]
            for c in fr.evaluate(COLLECT, [MODAL, None]):
                sig=signature(c["tag"], c["classes"], c["landmark"]); k=(sig, c["label"]); seen[k]=seen.get(k,0)+1
                out.append({"sig":sig,"label":c["label"],"ord":seen[k],"modal":c["modal"],"chrome":c["chrome"],"select":c["select"],"same":c["same"],"wiring":c["wiring"]})
            return out
        def fresh(reload):
            fr=(None if reload else find()) or load()
            if not fr: raise NoFrame()
            here.update(fr=fr, cur=collect(fr), stale=False)
        def probe(fr, idx):
            at=fr.evaluate(PROBE, [idx, MODAL])
            if at.get("stale"): raise Retry()
            return at
        def prep(fr, idx):
            at=probe(fr, idx)
            if "x" in at:
                for _ in range(3):
                    pg.mouse.move(at["x"], at["y"]); pg.wait_for_timeout(120)
                    again=probe(fr, idx)
                    if "x" not in again or (again["x"], again["y"])==(at["x"], at["y"]): at=again; break
                    at=again
                else: raise RuntimeError("target moves under the pointer")
            if "x" not in at: return at, None
            before=fr.evaluate(SNAP); end=time.time()+HOVER_S
            while time.time()<end:
                pg.wait_for_timeout(120); last, before = before, fr.evaluate(SNAP)
                if before==last: break
            return at, before
        def moved(top, n0): return hits["n"]!=n0 or pg.url.split("#")[0]!=top
        def reacted(fr, before, top, n0, furl):
            if moved(top, n0): return True
            try:
                ok=fr.evaluate("() => !!window.__oiCA")
                snap=fr.evaluate(SNAP) if ok else None
            except Exception as e:
                if not frame_err(e): raise
                if not fr.is_detached() and fr.url.split("#")[0]!=furl: return True
                again=find()
                if moved(top, n0): return True
                if not again: raise NoFrame()
                raise Retry()
            if not ok:
                if fr.url.split("#")[0]!=furl: return True
                raise Retry()
            return snap!=before
        def settle(before, top, n0, furl, modal):
            fr=here["fr"]; end=time.time()+SETTLE_MS/1000; changed=False
            navigation=lambda: (navigations.get(pg.main_frame) or navigations.get(fr)) if modal else None
            while time.time()<end and (modal or not changed):
                pg.wait_for_timeout(100)
                if not changed and not navigation(): changed=reacted(fr, before, top, n0, furl)
            landed=lambda req, res: (res is not None and res.status<400 and req.redirected_to is None
                                     and req.frame.url.split("#")[0]==res.url)
            nav=navigation(); end=time.time()+NAV_WAIT_S
            while nav and not landed(*nav) and (nav[1] is None or nav[1].status<400) and time.time()<end:
                pg.wait_for_timeout(100); nav=navigation()
            if not nav: return changed, False
            return landed(*nav), True
        def attempt(ident, claim, modal):
            mine=False
            def give_up(out, at):
                if mine:
                    with lock: claims.pop(claim, None)
                return out, at
            for tries in (0, 1):
                try:
                    if tries: here["retries"]+=1; fresh(False)
                    elif here["stale"]: fresh(True)
                    idx=next((j for j,d in enumerate(here["cur"]) if (d["sig"],d["label"],d["ord"])==ident), None)
                    if idx is None: return give_up("gone", None)
                    try:
                        at, before=prep(here["fr"], idx)
                        if "x" not in at: return give_up("unreachable", at)
                        if not mine:
                            with lock:
                                if claim in claims: return "claimed", None
                                claims[claim]=mine=1
                        top=pg.url.split("#")[0]; n0=hits["n"]; furl=here["fr"].url.split("#")[0]
                        navigations.clear(); flying.clear()
                        if vp=="phone": pg.touchscreen.tap(at["x"], at["y"])
                        else: pg.mouse.click(at["x"], at["y"])
                        alive, nav=settle(before, top, n0, furl, modal)
                        end=time.time()+ANSWER_S
                        while flying and time.time()<end: pg.wait_for_timeout(50)
                        return ("alive" if alive else "dead"), nav
                    finally:
                        try: pg.mouse.move(0, 0)
                        except Exception: pass
                except Exception as e:
                    if tries or not frame_err(e): raise
        try:
            try: fresh(True)
            except Exception as e:
                if not frame_err(e): raise
                here["retries"]+=1; fresh(True)
        except NoFrame: return {"rows":[{"viewport":vp,"page":key,"signature":"-","label":"-","result":"no-frame"}],"behind":[],"retries":here["retries"]}
        cands=here["cur"]; seen=set(); dupes={}
        if not cands and WORDS_ONLY is not None: return {"rows":[{"viewport":vp,"page":key,"signature":"-","label":"-",**no_controls(vp, key, here["fr"].evaluate("() => document.body.innerText"))}],"behind":[],"retries":here["retries"]}
        for c in cands: dupes[(c["sig"],c["label"])]=dupes.get((c["sig"],c["label"]),0)+1
        for c in cands:
            ident=(c["sig"], c["label"], c["ord"]); modal=c["modal"] and is_state(key)
            claim=(vp, "" if c["chrome"] and not modal else key, *same_control(c))
            with lock:
                if claim in claims: continue
            row={"viewport":vp,"page":key,"signature":c["sig"],"label":c["label"],"chrome":c["chrome"],"modal":modal,"dupes":dupes[(c["sig"],c["label"])]}
            r0=here["retries"]
            try: out, at=attempt(ident, claim, modal)
            except NoFrame: out, at="no-frame", None
            except Exception as e: out, at="error", reason(e)
            if here["retries"]>r0: row["retried"]=here["retries"]-r0
            if out=="no-frame": rows.append({**row,"result":"no-frame"}); break
            if out=="error": rows.append({**row,"result":"error","why":at}); here["stale"]=True; continue
            if out=="claimed": continue
            if out=="unreachable":
                if at.get("behind") and is_state(key):
                    behind.append({k:row[k] for k in ("viewport","page","signature","label","chrome")}); continue
                extra={"covered_by":f"{at['where']} {signature(**at['by'])}" if at.get("by") else f"{at['where']} offscreen"} if at["why"]=="covered" else {}
                hidden=(claim, at["why"], extra.get("covered_by"))
                if hidden not in seen: seen.add(hidden); rows.append({**row,"result":"unreachable","why":at["why"],**extra})
                continue
            if out=="gone": rows.append({**row,"result":"gone"}); continue
            if out=="alive" or at: here["stale"]=True
            if c["same"]: row["same_page"]=True
            rows.append({**row,"result":"alive" if out=="alive" or (not at and (c["select"] or c["same"])) else "dead"})
        return {"rows":rows,"behind":behind,"retries":here["retries"]}
    with sync_playwright() as p:
        b=p.chromium.launch(args=LAUNCH)
        while (job:=jobs.get()) is not None:
            t0=time.time()
            try: out=run(job)
            except Exception as e:
                out={"rows":[{"viewport":job[0],"page":job[1],"signature":"-","label":"-","result":"error","why":reason(e)}],"behind":[],"retries":0}
                pg=ctxs.pop(job[0], None)
                if pg: pg.context.close()
            results.put({**out,"failures":failures[:],"done":f"{job[0]} {job[1]}","secs":round(time.time()-t0,1)}); failures.clear()
        relay.current="teardown"
        for pg in ctxs.values(): pg.context.close()
        b.close()
    results.put({"exit":True,"failures":failures})

def sweep(work, n, worker):
    if n<1: sys.exit(f"FAIL: --jobs {n} would click nothing; give at least 1")
    sp=mp.get_context("spawn"); man=sp.Manager(); claims=man.dict(); lock=man.Lock(); jobs=sp.Queue(); results=sp.Queue()
    for w in work: jobs.put(w)
    for _ in range(n): jobs.put(None)
    procs=[sp.Process(target=worker, args=(jobs, results, claims, lock)) for _ in range(n)]
    for pr in procs: pr.start()
    rows=[]; behind=[]; failures=[]; done=0; exited=0; retries=0; t0=time.time()
    while exited<n:
        try: r=results.get(timeout=10)
        except Exception:
            if not any(pr.is_alive() for pr in procs): failures.append("every worker exited without finishing"); break
            continue
        failures+=r["failures"]
        if r.get("exit"): exited+=1; continue
        rows+=r["rows"]; behind+=r["behind"]; retries+=r["retries"]; done+=1
        print(f"[{done}/{len(work)} {round(time.time()-t0)}s] {r['done']}: {sum(x['result']=='alive' for x in r['rows'])} alive, {sum(x['result']=='dead' for x in r['rows'])} no reaction, {r['retries']} retries ({r['secs']}s)", flush=True)
    for pr in procs: pr.join()
    return rows, [dict(t) for t in sorted({tuple(x.items()) for x in behind})], failures, retries

def globs(e): return (e["pages"],) if isinstance(e["pages"], str) else tuple(e["pages"])

def matches(e, r):
    return (r["viewport"] in e["viewports"] and r["signature"]==e["sig"] and e["label"] in (None, r["label"])
            and any(fnmatchcase(r["page"], g) for g in globs(e)))

def classify(rows, inert, swept):
    used=set()
    for r in rows:
        if "chrome" not in r: continue
        hit=[(i,e) for i,e in enumerate(inert) if matches(e, r)]
        for _,e in hit:
            if "*" in globs(e) and not r["chrome"]:
                raise ValueError(f"inert entry {e['sig']!r} has pages '*' but matched page content on {r['page']}")
            if "*" not in globs(e) and r["chrome"]:
                raise ValueError(f"inert entry {e['sig']!r} matched shared chrome on {r['page']}; chrome is claimed once per viewport, so list it with pages '*'")
        if r["result"]=="unreachable":
            for i,e in hit:
                if e["kind"]=="covered" and r.get("covered_by")==e["covered_by"]: used.add(i); r.update({"kind":e["kind"],"reason":e["reason"]}); break
            continue
        hit=[(i,e) for i,e in hit if e["kind"]!="covered"]
        if r["result"]!="dead": continue
        if not hit: r["result"]="dead-broken"; continue
        i,e=hit[0]
        used.add(i); r.update({"result":"inert-by-design","kind":e["kind"],"reason":e["reason"]})
    def looked(e): return any(vp in e["viewports"] and any(fnmatchcase(pg, g) for g in globs(e)) for vp,pg in swept)
    for e in inert:
        if e["sig"] is None and looked(e): raise ValueError(f"inert entry for {e['pages']} has no sig but its page was swept: phone-menu State now swept; list its controls")
    return [e for i,e in enumerate(inert) if i not in used and looked(e)]

def exit_code(summary, failures, strict, strict_states):
    total=lambda k: sum(v[k] for v in summary["viewports"].values())
    if failures: return 1
    if strict and (any(total(k) for k in ("dead-broken","error","no-frame","gone")) or summary["unused_inert"] or summary["uncovered_unreachable"]): return 1
    if strict_states and summary["dead_broken_in_state_modals"]: return 1
    return 0

def scrub(rows, failures, inert, capture, plan):
    texts=[{"where":f"row {i} {k}","text":r[k]} for i,r in enumerate(rows) for k in ("label","signature","covered_by","why") if r.get(k)]
    texts+=[{"where":f"failure {i}","text":m} for i,m in enumerate(failures)]
    texts+=[{"where":f"inert {i} {k}","text":e[k]} for i,e in enumerate(inert) for k in ("sig","label","reason") if e.get(k)]
    hits=json.loads(subprocess.run(["node",os.path.join(HERE,"kinds.mjs"),"--capture",capture,"--plan",plan],input=json.dumps(texts),capture_output=True,text=True,check=True).stdout)
    masked=0
    for h in hits:
        what, i, *k=h["where"].split(" ")
        if what=="row": rows[int(i)][k[0]]="[redacted]"; masked+=1
        elif what=="failure": failures[int(i)]="[redacted]"; masked+=1
        else:
            inert[int(i)][k[0]]="[redacted]"
            failures.append(f"inert entry {i} {k[0]} holds an identity value ({', '.join(h['kinds'])})")
    return masked

RESULTS=("alive","dead-broken","inert-by-design","unreachable","gone","error","no-frame","words-only")

WORDS_ONLY=None

def no_controls(vp, key, words):
    return {"result":"words-only"} if words.strip() and (vp, key) in WORDS_ONLY else {"result":"error","why":"no control on the page"}

def groups(rows, result, extra=()):
    g={}
    for r in rows:
        if r["result"]==result: g.setdefault((r["viewport"], r["signature"], r["label"])+tuple(r[k] for k in extra), []).append(r["page"])
    return sorted(g.items())

def summarize(rows, unused, vps):
    return {"viewports":{vp:{k:sum(r["result"]==k and r["viewport"]==vp for r in rows) for k in RESULTS} for vp in vps},
            "unused_inert":[{"pages":e["pages"],"sig":e["sig"],"label":e["label"],"kind":e["kind"]} for e in unused],
            "dead_broken_in_state_modals":sum(r["result"]=="dead-broken" and bool(r.get("modal")) for r in rows),
            "uncovered_unreachable":sum(r["result"]=="unreachable" and r.get("kind")!="covered" for r in rows)}

def strict_state_failures(rows, viewports):
    failures = []
    clicked = set()
    for row in rows:
        if not is_state(row["page"]):
            continue
        result = row["result"]
        if row.get("modal") and result in ("alive", "dead", "dead-broken", "inert-by-design"):
            clicked.add(row["viewport"])
        if result in ("error", "no-frame") or (row.get("modal") and result in ("dead", "gone", "unreachable") and row.get("kind")!="covered"):
            failures.append(f'{row["viewport"]} {row["page"]} {row["signature"]} {row["label"]}: {result}')
    failures.extend(f"{vp}: no State modal controls clicked" for vp in viewports if vp not in clicked)
    return failures

def unjudged(rows, vps):
    return [f"{vp}: no control was judged" for vp in vps if not any(r["viewport"]==vp and r["result"] in ("alive","dead","dead-broken","inert-by-design") for r in rows)]

def report(rows, behind, failures, retries, unused, summary, vps, strict, strict_states, masked=None):
    modal=[r for r in rows if r["result"]=="dead-broken" and r.get("modal")]
    with open(os.path.join(OUT,"report.json"),"w") as f: json.dump({"rows":rows,"failures":failures,"summary":summary,"behind":behind}, f, indent=1)
    cell=lambda t: str(t).replace("|","/")
    with open(os.path.join(OUT,"report.md"),"w") as f:
        f.write("## Dead-broken\n\n| viewport | signature | label | pages | count |\n|---|---|---|---|---|\n")
        for (vp, sig, label), pgs in groups(rows, "dead-broken"):
            f.write(f"| {vp} | `{sig}` | {cell(label)} | {', '.join(sorted(set(pgs)))} | {len(pgs)} |\n")
        f.write("\n## Inert by design\n\n| viewport | signature | label | kind | reason | pages | count |\n|---|---|---|---|---|---|---|\n")
        for (vp, sig, label, kind, reason), pgs in groups(rows, "inert-by-design", ("kind","reason")):
            f.write(f"| {vp} | `{sig}` | {cell(label)} | {kind} | {cell(reason)} | {', '.join(sorted(set(pgs)))} | {len(pgs)} |\n")
        f.write("\n## All rows\n\n| viewport | page | signature | label | result |\n|---|---|---|---|---|\n")
        for r in sorted(rows, key=lambda r: (r["viewport"], r["page"], r["result"])):
            f.write(f"| {r['viewport']} | {r['page']} | `{r['signature']}` | {cell(r['label'])} | {r['result']}{' (modal)' if r.get('modal') else ''} |\n")
    print(f"{'' if masked is None else f'masked: {masked}; '}report {os.path.relpath(OUT, REPO)}/report.md")
    line=lambda v: f"clickables: {sum(v[k] for k in ('alive','dead-broken','inert-by-design'))}, alive: {v['alive']}, dead-broken: {v['dead-broken']}, inert-by-design: {v['inert-by-design']}, unreachable: {v['unreachable']}"
    total={k:sum(v[k] for v in summary["viewports"].values()) for k in RESULTS}
    for vp in vps: print(f"  {vp}: {line(summary['viewports'][vp])}")
    print(line(total))
    print(f"not counted: unreachable {total['unreachable']} (uncovered {summary['uncovered_unreachable']}), gone {total['gone']}, error {total['error']}, no-frame {total['no-frame']}, pages of words only {total['words-only']}")
    print(f"retries: {retries}; behind a State's overlay, not rows: {len(behind)}")
    print(f"unused inert entries: {len(unused)}")
    for e in summary["unused_inert"]: print(f"unused inert entry: {e['pages']} {e['sig']} {e['label']} {e['kind']}")
    print(f"dead-broken in State modals: {len(modal)}")
    for r in modal: print(f"dead-broken in a State's modal: {r['viewport']} {r['page']} {r['signature']} {r['label']}")
    for m in failures: print("FAIL:", m)
    sys.exit(exit_code(summary, failures, strict, strict_states))

def main():
    args=sys.argv[1:]
    def opt(name, default=None):
        if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
        if default is None: sys.exit("usage: clickall.py --capture <capture dir> [--plan <mirror_plan.json>] [--jobs 4] [--viewports desktop,phone] [--pages <glob>] [--strict] [--strict-states] [--real-tree]")
        return default
    capture=opt("--capture"); plan=opt("--plan", os.path.join(REPO,"fansly/capture/mirror_plan.privacy.json"))
    n=int(opt("--jobs","4")); vps=opt("--viewports","desktop,phone").split(","); only=opt("--pages","*")
    strict="--strict" in args; strict_states="--strict-states" in args; inert=inert_for(args)
    os.makedirs(OUT, exist_ok=True)
    pages=mirror_pages()
    if not pages: sys.exit("FAIL: the pages table lists no routable mirror page")
    work=[(vp,k) for vp in vps for k in pages if fnmatchcase(k, only)]
    if not work: sys.exit(f"FAIL: --pages {only} matches no page")
    rows, behind, failures, retries=sweep(work, n, worker)
    masked=scrub(rows+behind, failures, inert, capture, plan)
    unused=classify(rows, inert, {(vp,k) for vp,k in work})
    if strict_states: failures.extend(strict_state_failures(rows, vps))
    failures.extend(unjudged(rows, vps))
    summary=summarize(rows, unused, vps)
    report(rows, behind, failures, retries, unused, summary, vps, strict, strict_states, masked)

if __name__=="__main__": main()
