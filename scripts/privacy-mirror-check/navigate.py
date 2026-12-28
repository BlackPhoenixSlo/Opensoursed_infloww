import os, sys, time
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, CREATOR, LAUNCH, LOGIN_PROMPT, M, MIRROR as MIRROR_TREE, OVERLAY, OVERLAY_OUTSIDE, SHOWN, TAB_BAR, TOP_BAR, DEEP, Relay, click_first, deep, frame_src, href_of, is_state, key_of, links, mirror_frame, mirror_pages, new_context, reach, sign_in, watch
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
SHOTS=os.path.join(REPO,".scratch/privacy-mirror-check/navigate")
os.makedirs(SHOTS, exist_ok=True)
args=sys.argv[1:]
FRAME_FLAG_OFF="--frame-flag-off" in args
STRICT="--strict" in args
failures=[]; steps=[0]
def fail(where, msg):
    failures.append(f"{where}: {msg}"); print("FAIL:", where, msg)
def lenient(where, msg): fail(where, msg) if STRICT else print(f"  {where}: {msg}")
def at(pg): u=urlsplit(pg.url); return u.path, parse_qs(u.query).get("creator", [None])[0]
PAGES=mirror_pages(); MIRROR={href_of(k) for k in PAGES}; HOME=f"{M}/home"
PLAIN="a[target=_top]:not(.oi-state-link):not(.oi-state-backdrop)"
HAS_OVERLAY=f"async p => {{ const d = new DOMParser().parseFromString(await (await fetch(p)).text(), 'text/html'); const has = (r, s) => !!r.querySelector(s) || [...r.querySelectorAll('template')].some(t => has(t.content, s)); return !!d.querySelector('a.oi-state-backdrop') && has(d, '{OVERLAY}'); }}"
def first_reachable(fr, cand): return next((i for i in cand if "x" in reach(fr, PLAIN, i)[1]), None)
def to_page(pg, k, ok):
    fr=mirror_frame(pg, k)
    if not fr: raise RuntimeError(f"no frame on {k}")
    fr.wait_for_function(f"() => {{ {DEEP} return deepAll('a[href^=\"{M}/\"]').every(a => a.getAttribute('href').includes('creator=')); }}", timeout=10000)
    return fr, [i for i,l in enumerate(links(fr, PLAIN)) if ok(l["path"])]
def step(pg, label, act, path, key, creator=CREATOR):
    steps[0]+=1
    try: act(); path and pg.wait_for_function("p => location.pathname === p", arg=path, timeout=15000)
    except Exception as e: fail(label, str(e).splitlines()[0][:160])
    fr=mirror_frame(pg, key, timeout=15000) if key else None
    got, cr=at(pg); spa=pg.evaluate("window.__marker === 1")
    print(f"{label} -> {pg.url.replace(BASE,'')} | frame: {fr.url.replace(BASE,'') if fr else None} | spa: {spa}")
    if path and got!=path: fail(label, f"url {got}, expected {path}")
    if key and not fr: fail(label, f"no frame on {key}")
    if cr!=creator: fail(label, f"?creator={cr}, expected {creator}")
    if not spa: fail(label, "full page reload (client-side navigation lost)")
    return fr
def section(name, run):
    try: run()
    except Exception as e: fail(name, f"stopped: {str(e).splitlines()[0][:160]}")
def home(pg):
    if at(pg)==(HOME,CREATOR) and mirror_frame(pg, "home/index", timeout=5000): return
    print(f"  back to {HOME} after a failed step (reload; the SPA marker is set again)")
    pg.goto(f"{BASE}{HOME}?creator={CREATOR}", wait_until="load", timeout=90000); pg.evaluate("window.__marker = 1"); mirror_frame(pg, "home/index")
def gate(b, label, path, panel, setup, land=None):
    steps[0]+=1; relay=Relay(fail); relay.current=label; setup(relay)
    ctx=new_context(b, relay)
    if FRAME_FLAG_OFF and not relay.flag:
        ctx.add_init_script(f"""if (window === top) setInterval(() => {{ if (document.body?.innerText.includes('is not available') && !document.querySelector('iframe')) document.body.append(Object.assign(document.createElement('iframe'), {{ src: '{frame_src("home/index")}' }})); }}, 100);""")
    pg=ctx.new_page(); watch(pg, relay)
    sign_in(pg, f"{path}?creator={CREATOR}"); pg.goto(f"{BASE}{path}?creator={CREATOR}", wait_until="load", timeout=90000)
    try: pg.get_by_text(panel).first.wait_for(timeout=15000)
    except Exception: fail(label, f"no '{panel}' panel")
    pg.wait_for_timeout(1500)
    iframes=pg.locator("iframe").count(); me=[e["url"] for e in relay.log if urlsplit(e["url"]).path.endswith("/users/me")]
    print(f"{label} -> {pg.url.replace(BASE,'')} | panel: {pg.get_by_text(panel).count()} | iframes: {iframes} | /users/me requests: {len(me)}")
    pg.screenshot(path=f"{SHOTS}/{label.replace(' ','-')}.png")
    if at(pg)[0]!=(land or path): fail(label, f"url {at(pg)[0]}, expected {land or path}")
    if iframes: fail(label, f"{iframes} iframe(s) mounted")
    if me: fail(label, f"/users/me requested: {me[0]}")
    ctx.close()
def landing(b, label, setup, want):
    steps[0]+=1; relay=Relay(fail); relay.current=label; setup(relay)
    ctx=new_context(b, relay); pg=ctx.new_page(); watch(pg, relay)
    sign_in(pg, f"{M}?creator={CREATOR}"); pg.goto(f"{BASE}{M}?creator={CREATOR}", wait_until="load", timeout=90000)
    try: pg.wait_for_function("p => location.pathname === p", arg=want, timeout=15000)
    except Exception: pass
    fr=mirror_frame(pg, key_of(want), timeout=15000)
    print(f"{label}: {M}?creator={CREATOR} -> {pg.url.replace(BASE,'')} | frame: {fr.url.replace(BASE,'') if fr else None}")
    pg.screenshot(path=f"{SHOTS}/{label.replace(' ','-')}.png")
    if at(pg)!=(want,CREATOR) or not fr: fail(label, f"{pg.url}, expected {want}?creator={CREATOR} with its frame")
    ctx.close()
with sync_playwright() as p:
    b=p.chromium.launch(args=LAUNCH); relay=Relay(fail); ctx=new_context(b, relay); pg=ctx.new_page(); watch(pg, relay)
    sign_in(pg, f"{HOME}?creator={CREATOR}")
    pg.goto(f"{BASE}{HOME}?creator={CREATOR}", wait_until="load", timeout=90000); pg.evaluate("window.__marker = 1")
    relay.current="home"; steps[0]+=1
    fr=mirror_frame(pg, "home/index")
    if not fr: fail("home", "no frame"); sys.exit(1)
    bar=fr.evaluate(f"[...document.querySelectorAll('{TOP_BAR}')].map(e => e.checkVisibility())")
    tabs=deep(fr, SHOWN, TAB_BAR)
    openers=lambda name: [i for i,l in enumerate(links(mirror_frame(pg, "home/index"), "a.oi-state-link")) if l["path"]==f"{HOME}/{name}"]
    in_bar=deep(fr, f"return deepAll(arg).map(a => !!a.closest('{TOP_BAR}') && a.checkVisibility());", "a.oi-state-link")
    top={k.removeprefix("home/"): [i for i in openers(k.removeprefix("home/")) if in_bar[i]] for k in PAGES if k.startswith("home/") and is_state(k)}
    top={n: ix for n, ix in top.items() if ix}
    print("top bar visible:", bar, f"| {TAB_BAR} visible:", tabs or "none in this tree", "| top bar openers:", top)
    if not bar or not all(bar): fail("home", f"top bar not shown ({bar})")
    if any(tabs): fail("home", f"{TAB_BAR} shown ({tabs})")
    if not top: fail("home", "no State opener shown in the top bar")
    pg.screenshot(path=f"{SHOTS}/home.png")
    try: pg.wait_for_function("() => window.__oiLoginCancelled > 0", timeout=15000)
    except Exception: fail("home", f"no '{LOGIN_PROMPT}' prompt with no privacy.com.br Creator")

    opener=lambda name: (lambda: click_first(mirror_frame(pg, "home/index"), "a.oi-state-link", openers(name)))
    def close(name):
        fr=mirror_frame(pg, f"home/{name}"); sel="a.oi-state-link"
        back=[i for i,l in enumerate(links(fr, sel)) if l["path"]==HOME]
        toggle=deep(fr, "return deepAll(arg).map(a => a.getAttribute('aria-label') === 'Toggle');", sel)
        try: i=click_first(fr, sel, [i for i in back if not toggle[i]])
        except RuntimeError:
            if not any(toggle[i] for i in back): raise
        else: return print(f"  {name}: clicked close control {i}; opener toggle(s) {[j for j in back if toggle[j]]} excluded")
        print(f"  {name}: no reachable close control in the State; the only way back is the opener toggle, clicked it")
        click_first(fr, sel, [i for i in back if toggle[i]])
    def menus():
        for name in top:
            home(pg)
            step(pg, f"open {name.removeprefix('state-')}", opener(name), f"{HOME}/{name}", f"home/{name}")
            pg.screenshot(path=f"{SHOTS}/{name}.png")
            step(pg, "close it (Close)", lambda: close(name), HOME, "home/index")
        home(pg)
        names=sorted(n for n in (k.removeprefix("home/") for k in PAGES if k.startswith("home/") and is_state(k)) if openers(n))
        hosted=[n for n in names if mirror_frame(pg, "home/index").evaluate(HAS_OVERLAY, frame_src(f"home/{n}"))]
        for n in hosted:
            home(pg)
            if not any("x" in reach(mirror_frame(pg, "home/index"), "a.oi-state-link", i)[1] for i in openers(n)):
                print(f"  {n}: no reachable opener on home (render.py reports it), next State"); continue
            fr=step(pg, f"open {n.removeprefix('state-')}", opener(n), f"{HOME}/{n}", f"home/{n}")
            if fr and deep(fr, OVERLAY_OUTSIDE, OVERLAY):
                return step(pg, "close it (backdrop)", lambda: click_first(mirror_frame(pg, f"home/{n}"), "a.oi-state-backdrop", [0]), HOME, "home/index")
            print(f"  {n}: no shown overlay with room around its dialog, so no backdrop to click")
        lenient("close it (backdrop)", f"skipped, no home State opened from home shows an overlay ({OVERLAY}) with room around its dialog")
    section("menus", menus)

    def in_frame():
        relay.current="in-frame clicks"; home(pg)
        other=lambda *here: (lambda p: p in MIRROR and p not in here and not is_state(key_of(p)))
        pg.wait_for_timeout(1500)
        fr, cand=to_page(pg, "home/index", other(HOME))
        ls=links(fr, PLAIN); i=first_reachable(fr, cand); x=ls[i]["path"] if i is not None else None
        print(f"first in-frame mirror link on home -> {x}")
        if not x: return fail("in-frame clicks", "no in-frame link from home to another mirror page")
        steps[0]+=1
        with ctx.expect_page(timeout=15000) as tab: click_first(fr, PLAIN, [i for i in cand if ls[i]["path"]==x], modifiers=["ControlOrMeta"])
        t=tab.value
        try: t.wait_for_url(f"**{x}?*", timeout=15000)
        except Exception: pass
        u=urlsplit(t.url)
        print(f"modified click {x} -> new tab {t.url.replace(BASE,'')} | this tab {pg.url.replace(BASE,'')}")
        if u.path!=x or parse_qs(u.query).get("creator")!=[CREATOR]: fail("modified click", f"new tab on {t.url}, expected {x}?creator={CREATOR}")
        if at(pg)!=(HOME,CREATOR): fail("modified click", f"this tab moved to {pg.url}")
        t.close()
        xs=list(dict.fromkeys(ls[i]["path"] for i in cand if "x" in reach(fr, PLAIN, i)[1]))
        for x in xs:
            step(pg, f"click {x}", lambda: click_first(mirror_frame(pg, "home/index"), PLAIN, to_page(pg, "home/index", lambda p: p==x)[1]), x, key_of(x))
            fr, cand=to_page(pg, key_of(x), other(HOME, x)); i=first_reachable(fr, cand); y=links(fr, PLAIN)[i]["path"] if i is not None else None
            if y:
                step(pg, f"click {y}", lambda: click_first(mirror_frame(pg, key_of(x)), PLAIN, to_page(pg, key_of(x), lambda p: p==y)[1]), y, key_of(y))
                step(pg, "browser back", lambda: pg.go_back(), x, key_of(x))
                return step(pg, "browser back", lambda: pg.go_back(), HOME, "home/index")
            print(f"  {x} has no reachable in-frame link onward; trying the next page linked from home")
            step(pg, "browser back", lambda: pg.go_back(), HOME, "home/index")
        lenient("in-frame clicks", f"two-hop skipped: none of {xs} links onward; one hop and back checked for each")
    section("in-frame clicks", in_frame)
    ctx.close()

    def switch():
        r=Relay(fail); r.privacy=True; r.current="switch"; steps[0]+=1
        c=new_context(b, r); sp=c.new_page(); watch(sp, r)
        sign_in(sp, f"{HOME}?creator=pa1"); sp.goto(f"{BASE}{HOME}?creator=pa1", wait_until="load", timeout=90000)
        fr=mirror_frame(sp, "home/index")
        if not fr: return fail("switch", "no home frame")
        try: fr.wait_for_function("() => /Paula Alpha|paula_a/.test(document.documentElement.outerHTML)", timeout=10000)
        except Exception: fail("switch", "A's name or handle never shown before the switch")
        if sp.get_by_role("dialog", name=LOGIN_PROMPT).count(): fail("switch", f"'{LOGIN_PROMPT}' prompt with live privacy.com.br Creators")
        r.delay={"pb2":2000}
        sp.get_by_role("combobox", name="Creator").first.click(); sp.get_by_role("option", name="Paula B").first.click(); clicked=time.time()
        sp.wait_for_function("() => new URLSearchParams(location.search).get('creator') === 'pb2'", timeout=10000)
        seen_a=[]; beta_at=None; placeholder=False
        while time.time()-clicked < 4:
            for f in [f for f in sp.frames if MIRROR_TREE in f.url]:
                try: txt=f.evaluate("document.documentElement.outerHTML")
                except Exception: continue
                if "Paula Alpha" in txt or "paula_a" in txt: seen_a.append(round(time.time()-clicked, 2))
                if "Your Model" in txt or "yourmodel" in txt: placeholder=True
                if ("Paula Beta" in txt or "paula_b" in txt) and beta_at is None: beta_at=round(time.time()-clicked, 2)
            sp.wait_for_timeout(100)
        print(f"switch A -> B: url {sp.url.replace(BASE,'')} | A's handle seen at {seen_a[:5]} | placeholder while B loads: {placeholder} | B's name at {beta_at}s")
        sp.screenshot(path=f"{SHOTS}/switch-b.png")
        if at(sp)!=(HOME,"pb2"): fail("switch", f"url {sp.url}, expected {HOME}?creator=pb2")
        if seen_a: fail("switch", f"A's handle shown after the switch to B ({len(seen_a)} sample(s), first at {seen_a[0]}s)")
        if beta_at is None: fail("switch", "B's name or handle never shown")
        elif beta_at < 1.9: fail("switch", f"B's name at {beta_at}s, before its delayed /users/me (2 s) answered")
        c.close()
    section("switch", switch)

    def on(r): pass
    def flag_off(r): r.flag=False
    def no_home(r): r.pages=["/of-manager/profile"]
    def no_pages(r): r.pages=[]
    landing(b, "bare landing", on, HOME)
    landing(b, "bare landing home denied", no_home, f"{M}/profile")
    deep=next((k for k in PAGES if k.startswith("chat/") and is_state(k)), "chat/index")
    gate(b, "flag off bare", M, "Privacy Manager is not available.", flag_off)
    gate(b, "flag off home", HOME, "Privacy Manager is not available.", flag_off)
    gate(b, f"flag off {deep}", href_of(deep), "Privacy Manager is not available.", flag_off)
    gate(b, "denied role bare", M, "Your role does not allow this page", no_pages)
    gate(b, "denied role home", HOME, "Your role does not allow this page", no_home)
    gate(b, f"denied role {deep}", href_of(deep), "Your role does not allow this page", no_home)
    b.close()
print(f"steps checked: {steps[0]}, failed: {len(failures)}")
if failures:
    print("FAIL:", *failures, sep="\n  "); sys.exit(1)
print("navigate ok")
