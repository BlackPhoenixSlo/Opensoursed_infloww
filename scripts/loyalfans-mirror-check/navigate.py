import os, sys
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, CREATOR, M, REPO, SCRATCH, Relay, LAUNCH, click_first, deep, frame_src, href_of, is_state, key_of, mirror_frame, mirror_pages, new_context, private, reach, sign_in, watch

SHOTS=os.path.join(REPO,SCRATCH,"navigate")
HOME=href_of("home")
PLAIN="a[target=_top]:not(.oi-state-link):not(.oi-state-backdrop)"
WIRE="a.oi-state-link, a.oi-state-backdrop"
PANEL_OFF="LoyalFans Manager is not available."
PANEL_DENIED="Your role does not allow this page"
LINKS="return deepAll(arg).map(a => { const u = new URL(a.href, location.href); return {path: u.pathname, creator: u.searchParams.get('creator'), backdrop: a.matches('.oi-state-backdrop'), label: a.getAttribute('aria-label')}; });"

def wires(fr, sel): return deep(fr, LINKS, sel)
def openers(ws, home=HOME):
    out={}
    for i, w in enumerate(ws):
        if not w["backdrop"] and w["path"].startswith(f"{home}/") and is_state(w["path"]): out.setdefault(w["path"], []).append(i)
    return out
def closers(ws, home=HOME):
    rank=lambda w: 1 if w["backdrop"] else 2 if w["label"]=="Toggle" else 0
    return sorted((i for i, w in enumerate(ws) if w["path"]==home), key=lambda i: rank(ws[i]))
def onward(ws, pages, here): return [i for i, w in enumerate(ws) if w["path"] in pages and w["path"] not in here and not is_state(w["path"])]
def reachable(fr, sel, idx): return next((i for i in idx if "x" in reach(fr, sel, i)[1]), None)
def at(pg): u=urlsplit(pg.url); return u.path, parse_qs(u.query).get("creator", [None])[0]

def main():
    os.makedirs(SHOTS, exist_ok=True)
    frame_flag_off="--frame-flag-off" in sys.argv[1:]
    failures=[]; steps=[0]; pages={href_of(k) for k in mirror_pages()}
    def fail(where, msg): failures.append(f"{where}: {msg}"); print("FAIL:", where, msg)
    def shot(pg, name): pg.screenshot(path=f"{SHOTS}/{name.replace(' ','-').replace('/','__')}.png")
    def visit(pg, path): pg.goto(f"{BASE}{path}?creator={CREATOR}", wait_until="load", timeout=90000)
    def opened(b, label, setup=None, script=None):
        steps[0]+=1; relay=Relay(fail); relay.current=label
        if setup: setup(relay)
        ctx=new_context(b, relay)
        if script and not relay.flag: ctx.add_init_script(script)
        pg=ctx.new_page(); watch(pg, relay); return ctx, pg
    def linked(pg, path):
        fr=mirror_frame(pg, key_of(path), timeout=15000)
        if not fr: raise RuntimeError(f"no frame on {path}")
        for _ in range(40):
            ws=wires(fr, PLAIN)
            if all(w["creator"]==CREATOR for w in ws if w["path"].startswith(f"{M}/")): return fr, ws
            pg.wait_for_timeout(250)
        raise RuntimeError(f"in-frame links on {path} never got ?creator=")
    def step(pg, label, act, path):
        steps[0]+=1; act()
        try: pg.wait_for_function("p => location.pathname === p", arg=path, timeout=15000)
        except Exception: raise RuntimeError(f"{label}: url {private(at(pg)[0])}, expected {path}")
        fr=mirror_frame(pg, key_of(path), timeout=15000)
        print(f"{label} -> {private(pg.url).replace(BASE,'')} | frame: {private(fr.url).replace(BASE,'') if fr else None}")
        if not fr: raise RuntimeError(f"{label}: no frame on {path}")
        if at(pg)[1]!=CREATOR: fail(label, f"?creator={at(pg)[1]}, expected {CREATOR}")
        if not pg.evaluate("window.__marker === 1"): fail(label, "full page reload (client-side navigation lost)"); pg.evaluate("window.__marker = 1")
        return fr
    def section(name, run):
        try: run()
        except RuntimeError as e: fail(name, str(e))
        except Exception as e: fail(name, private(str(e).splitlines()[0][:200]))

    with sync_playwright() as p:
        b=p.chromium.launch(args=LAUNCH)
        def states():
            ctx, pg=opened(b, "home"); sign_in(pg, f"{HOME}?creator={CREATOR}"); visit(pg, HOME); pg.evaluate("window.__marker = 1")
            fr, _=linked(pg, HOME); shot(pg, "home"); done=[]
            for path, idx in openers(wires(fr, WIRE)).items():
                fr=mirror_frame(pg, "home"); i=reachable(fr, WIRE, idx)
                if i is None: print(f"  {path}: no reachable opener on home (render.py reports it)"); continue
                fr=step(pg, f"open {key_of(path)}", lambda: click_first(fr, WIRE, [i]), path); shot(pg, key_of(path))
                step(pg, f"close {key_of(path)}", lambda: click_first(fr, WIRE, closers(wires(fr, WIRE))), HOME); done.append(path)
            if not done: fail("home", "no State opens from home")
            ctx.close()
        section("states", states)

        def in_frame():
            ctx, pg=opened(b, "in-frame links"); sign_in(pg, f"{HOME}?creator={CREATOR}"); visit(pg, HOME); pg.evaluate("window.__marker = 1")
            fr, ws=linked(pg, HOME); tried=[]
            for i in onward(ws, pages, {HOME}):
                x=ws[i]["path"]
                if x in tried or "x" not in reach(fr, PLAIN, i)[1]: continue
                tried.append(x); step(pg, f"click {x}", lambda: click_first(fr, PLAIN, [i]), x)
                fx, wx=linked(pg, x); j=reachable(fx, PLAIN, onward(wx, pages, {HOME, x}))
                if j is not None:
                    y=wx[j]["path"]; step(pg, f"click {y}", lambda: click_first(fx, PLAIN, [j]), y); step(pg, "browser back", pg.go_back, x)
                step(pg, "browser back", pg.go_back, HOME)
                if j is not None: return ctx.close()
                fr, ws=linked(pg, HOME)
            raise RuntimeError(f"no two in-frame links in a row from home (one hop: {tried or 'none'})")
        section("in-frame links", in_frame)

        def lands(label, path, want, setup=None):
            def run():
                ctx, pg=opened(b, label, setup); sign_in(pg, f"{path}?creator={CREATOR}"); visit(pg, path)
                try: pg.wait_for_function("p => location.pathname === p", arg=want, timeout=15000)
                except Exception: pass
                fr=mirror_frame(pg, key_of(want), timeout=15000); print(f"{label}: {path} -> {private(pg.url).replace(BASE,'')}"); shot(pg, label)
                if at(pg)!=(want, CREATOR) or not fr: fail(label, f"{private(pg.url)}, expected {want}?creator={CREATOR} with its frame")
                ctx.close()
            section(label, run)
        def no_home(r): r.pages=["/of-manager/messages"]
        lands("bare landing", M, HOME)
        lands("bare landing home denied", M, href_of("messages"), no_home)
        lands("settings redirect", href_of("settings"), href_of("settings/profile"))

        plant=f"if (window === top) setInterval(() => {{ if (document.body?.innerText.includes('is not available') && !document.querySelector('iframe')) document.body.append(Object.assign(document.createElement('iframe'), {{src: '{frame_src('home')}'}})); }}, 100);"
        def gate(label, path, panel, setup):
            def run():
                ctx, pg=opened(b, label, setup, plant if frame_flag_off else None); sign_in(pg, f"{path}?creator={CREATOR}"); visit(pg, path)
                try: pg.get_by_text(panel).first.wait_for(timeout=15000)
                except Exception: fail(label, f"no '{panel}' panel")
                pg.wait_for_timeout(1500); iframes=pg.locator("iframe").count(); print(f"{label}: {path} -> {private(pg.url).replace(BASE,'')} | iframes: {iframes}"); shot(pg, label)
                if at(pg)[0]!=path: fail(label, f"url {private(at(pg)[0])}, expected {path}")
                if iframes: fail(label, f"{iframes} iframe(s) mounted")
                ctx.close()
            section(label, run)
        def flag_off(r): r.flag=False
        def no_pages(r): r.pages=[]
        state=next((k for k in sorted(map(key_of, pages)) if k.startswith("home/") and is_state(k)), "home")
        for label, path, panel, setup in (("flag off bare", M, PANEL_OFF, flag_off), ("flag off home", HOME, PANEL_OFF, flag_off), ("flag off state", href_of(state), PANEL_OFF, flag_off),
                                          ("denied role bare", M, PANEL_DENIED, no_pages), ("denied role home", HOME, PANEL_DENIED, no_home), ("denied role state", href_of(state), PANEL_DENIED, no_home)):
            gate(label, path, panel, setup)
        b.close()
    print(f"steps checked: {steps[0]}, failed: {len(failures)}")
    if failures: print("FAIL:", *failures, sep="\n  "); sys.exit(1)
    print("navigate ok")

if __name__=="__main__": main()
