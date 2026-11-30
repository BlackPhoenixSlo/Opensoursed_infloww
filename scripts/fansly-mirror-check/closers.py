import json, os, re, sys
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright
from clickall import VIEWPORTS, class_sig
from mocks import BASE, M, Relay, href_of, is_state, key_of, mirror_frame, mirror_pages, new_context, press, sign_in
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
OUT=os.path.join(REPO,".scratch/fansly-mirror-check/closers")
WIRE="a.oi-state-link, a.oi-state-backdrop"
DIAG="oi-closer-diag"


def press_wire(fr, i, vp):
    probe = press(fr, WIRE, i, vp)
    if probe is None: return True
    if probe.get("why") == "hover-failed": raise RuntimeError("hover failed")
    if not fr.evaluate("([s, i]) => !!document.querySelectorAll(s)[i]", [WIRE, i]): raise RuntimeError("wire gone")
    return False


def parent_of(key): return href_of(key).rsplit("/",1)[0]

def discover(key, wires):
    parent=parent_of(key); out=[]; seen={}
    for i,w in enumerate(wires):
        if not (w["backdrop"] or (w["label"]!="Open" and (w["path"]==parent or w["label"] in ("Close","Toggle")))): continue
        sig="backdrop" if w["backdrop"] else class_sig(w["tag"], w["classes"])
        seen[sig]=seen.get(sig,0)+1
        if seen[sig]>1: sig=f"{sig}#{seen[sig]}"
        out.append({"i":i,"sig":sig,"path":w["path"],"wrong":not w["backdrop"] and w["path"]!=parent})
    return out

def base(sig): return sig.split("#")[0]

def pick(closers, sig, group):
    if sum(base(c["sig"])==base(sig) for c in closers)!=group: return None
    return next((c for c in closers if c["sig"]==sig and not c["wrong"]), None)

def round_of(reached, landed):
    if reached is False: return "unreachable"
    return "closed" if reached and landed else "not-closed"

def result_of(rounds):
    if all(r=="closed" for r in rounds): return "closed"
    if all(r=="unreachable" for r in rounds): return "unreachable"
    return "not-closed"

def generated(keys): return frozenset(p for k in keys for p in (href_of(k), f"/fansly-mirror/pages/{k}.html"))
def shown(path, known): return path if path is None or path in known else "(other path)"
def at(top, frame, known): return f"(top {shown(top, known)}, frame {shown(frame, known)})"

def row_lines(vp, state, sig, rounds, known, wrong=None):
    who=f"{vp} {state} {sig}"
    if wrong is not None: return [f"FAIL: {who}: wrong target {shown(wrong, known)}"]
    outs=[o for o,_,_ in rounds]; out=[f"repeat {who}: {outs.count('closed')}/{len(rounds)}"] if len(rounds)>1 else []
    if result_of(outs)=="not-closed":
        _, top, frame=next((r for r in reversed(rounds) if r[0]=="not-closed"), rounds[-1])
        out.append(f"FAIL: {who}: not closed {at(top, frame, known)}")
    return out

REACHED=("closed","not-closed")
NO_REACH_ALLOWED=frozenset(("phone", f"home/state-{name}") for name in ("avatar-menu", "balance-menu", "post-create"))

def unchecked(vp, key, rows): return not any(r["viewport"]==vp and r["state"]==key for r in rows)

def no_reach(vp, key, rows):
    if unchecked(vp, key, rows): return f"FAIL: {vp} {key}: no Closer checked"
    if (vp, key) not in NO_REACH_ALLOWED and not any(r["viewport"]==vp and r["state"]==key and r["result"] in REACHED for r in rows): return f"FAIL: {vp} {key}: no reachable Closer"

def summary(rows, states, log):
    vps=list(dict.fromkeys(vp for vp,_ in states)); out=[]
    count=lambda rs, res: sum(r["result"] in res for r in rs)
    for vp in vps:
        rs=[r for r in rows if r["viewport"]==vp]
        out.append(f"closers {vp}: closed {count(rs, ('closed',))}/{count(rs, REACHED)} reachable, unreachable {count(rs, ('unreachable',))}, States {sum(v==vp for v,_ in states)}")
    rs=[r for r in rows if r["viewport"] in vps]
    out.append(f"closers: closed {count(rs, ('closed',))}/{count(rs, REACHED)} ({'+'.join(vps)})")
    out.append(f"requests: {len(log)} logged, {sum('aborted' in e for e in log)} aborted")
    return out

def exit_code(rows, states, log, failures):
    bad=any(r["result"] in ("not-closed","wrong-target") for r in rows) or any(no_reach(vp, k, rows) for vp,k in states)
    return 1 if bad or not states or not log or failures else 0

FIELDS=("viewport","state","sig","result","top","frame","default_prevented","href_has_creator","frame_ready_state","top_before","top_after")
def public(r): return {k:r.get(k) for k in FIELDS}

X_WIRE=re.compile(r'(<i\b[^>]*\bfa-xmark\b[^>]*>\s*<a class="oi-state-link" href=)"[^"]*"')
def plant_x(html): return X_WIRE.subn(r'\1"#"', html)

WIRES="""sel => [...document.querySelectorAll(sel)].map((a) => ({ backdrop: a.classList.contains("oi-state-backdrop"), label: a.getAttribute("aria-label"),
  path: new URL(a.getAttribute("href") ?? "", location.href).pathname, tag: a.parentElement?.localName ?? "", classes: [...(a.parentElement?.classList ?? [])] }))"""

ARM="""([sel, i, key]) => {
  const has = (a) => !!a && new URL(a.getAttribute("href") ?? "", location.href).searchParams.has("creator");
  const a = document.querySelectorAll(sel)[i];
  sessionStorage.removeItem(key);
  const on = (e) => {
    if (e.target.closest?.("a") !== a) return;
    removeEventListener("click", on);
    sessionStorage.setItem(key, JSON.stringify({ default_prevented: e.defaultPrevented, href_has_creator: has(a), frame_ready_state: document.readyState }));
  };
  addEventListener("click", on);
}"""

FRAME_PATH="""() => { for (const f of document.querySelectorAll("iframe")) { try { const p = f.contentWindow?.location.pathname; if (p?.startsWith("/fansly-mirror/")) return p; } catch {} } return null; }"""

def where(pg):
    try: return urlsplit(pg.url).path, pg.evaluate(FRAME_PATH)
    except Exception: return urlsplit(pg.url).path, None

def landed(pg, path):
    try: pg.wait_for_url(lambda u: urlsplit(u).path==path and parse_qs(urlsplit(u).query).get("creator")==["fa1"], timeout=20000)
    except Exception: return False
    return mirror_frame(pg, key_of(path), 20000) is not None

def attempt(pg, vp, key, sig, group):
    d={"default_prevented":None,"href_has_creator":None,"frame_ready_state":None,"top_before":None}
    reached=None; ok=False; armed=False
    try:
        pg.goto(f"{BASE}{href_of(key)}?creator=fa1", wait_until="load", timeout=90000)
        fr=mirror_frame(pg, key)
        c=fr and pick(discover(key, fr.evaluate(WIRES, WIRE)), sig, group)
        if c:
            d["top_before"]=urlsplit(pg.url).path
            fr.evaluate(ARM, [WIRE, c["i"], DIAG]); armed=True
            reached=press_wire(fr, c["i"], vp)
            if reached: ok=landed(pg, parent_of(key))
    except Exception: pass
    if armed:
        try: got=pg.evaluate("k => sessionStorage.getItem(k)", DIAG)
        except Exception: got=None
        if got: d.update(json.loads(got))
    d["top"], d["frame"]=where(pg); d["top_after"]=d["top"]
    return round_of(reached, ok), d

def check_state(pg, vp, key, n, known):
    pg.goto(f"{BASE}{href_of(key)}?creator=fa1", wait_until="load", timeout=90000)
    fr=mirror_frame(pg, key, 120000)
    if not fr: return []
    closers=discover(key, fr.evaluate(WIRES, WIRE)); top, frame=where(pg); rows=[]
    for c in closers:
        r={"viewport":vp,"state":key,"sig":c["sig"]}; rounds=[]
        if c["wrong"]:
            r.update(result="wrong-target", top=top, frame=frame)
        else:
            group=sum(base(o["sig"])==base(c["sig"]) for o in closers)
            for _ in range(n):
                o, d=attempt(pg, vp, key, c["sig"], group); rounds.append((o, d["top"], d["frame"])); r.update(d)
            r["result"]=result_of([o for o,_,_ in rounds])
        for line in row_lines(vp, key, c["sig"], rounds, known, c["path"] if c["wrong"] else None): print(line, flush=True)
        rows.append(r)
    return rows

def shoot(pg, vp, key, out, fails, known):
    path=href_of(key); parent=parent_of(key); stem=os.path.join(out, f"{vp}-{key.replace('/','__')}")
    for s in ("1-open","2-closed"):
        if os.path.exists(f"{stem}-{s}.png"): os.remove(f"{stem}-{s}.png")
    def fail(msg): fails.append(f"FAIL: {vp} {key}{msg}"); print(fails[-1], flush=True)
    try:
        pg.goto(f"{BASE}{parent}?creator=fa1", wait_until="load", timeout=90000)
        fr=mirror_frame(pg, key_of(parent))
        if not fr: return fail(f": shots: no frame on the parent {shown(parent, known)}")
        if not any(press_wire(fr, i, vp) for i,w in enumerate(fr.evaluate(WIRES, WIRE)) if w["path"]==path): return fail(": shots: no reachable opener")
        if not landed(pg, path): return fail(f": shots: opener did not open the State {at(*where(pg), known)}")
        pg.wait_for_timeout(500); pg.screenshot(path=f"{stem}-1-open.png")
        fr=mirror_frame(pg, key); ws=fr.evaluate(WIRES, WIRE); cl=[c for c in discover(key, ws) if not c["wrong"]]
        c=next((c for c in cl if "fa-xmark" in c["sig"]), None) or next((c for c in cl if ws[c["i"]]["label"]=="Close"), None)
        if not c: return fail(": shots: no Closer")
        if not press_wire(fr, c["i"], vp): return fail(f" {c['sig']}: shots: unreachable")
        if not landed(pg, parent): return fail(f" {c['sig']}: shots: not closed {at(*where(pg), known)}")
        pg.wait_for_timeout(500); pg.screenshot(path=f"{stem}-2-closed.png")
    except Exception as e: fail(f": shots: {type(e).__name__}")

def plant_closer(route, entry, relay_fail):
    if urlsplit(route.request.url).path!="/fansly-mirror/pages/profile/state-edit.html": return False
    r=route.fetch(max_redirects=0)
    if urlsplit(r.url).hostname not in ("localhost", "127.0.0.1") or r.status!=200:
        relay_fail.append("plant: expected a local HTTP 200 response for profile/state-edit")
        route.abort(); return True
    html, hits=plant_x(r.text()); entry["planted"]=hits
    if not hits: relay_fail.append("plant: no fa-xmark Closer on profile/state-edit")
    route.fulfill(response=r, body=html); return True

def plant_failures(log):
    return [] if any(e.get("planted") for e in log) else ["plant: no Closer planted; profile/state-edit was never served"]

def main():
    args=sys.argv[1:]
    def opt(name, default):
        if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
        return default
    vps=opt("--viewports","desktop,phone").split(","); only=opt("--only",None)
    n=int(opt("--repeat","1")); hold=int(opt("--hold-ms","0")); out=opt("--out",OUT)
    shots="--shots" in args; plant="--plant-dead-closer" in args
    if any(vp not in VIEWPORTS for vp in vps) or n<1: sys.exit("usage: closers.py [--viewports desktop,phone] [--only <state key>[,...]] [--repeat N] [--hold-ms N] [--shots] [--plant-dead-closer] [--out DIR]")
    pages=mirror_pages(); states=[k for k in pages if is_state(k)]; known=generated(pages)
    keys=list(dict.fromkeys(only.split(","))) if only else states
    for k in keys:
        if k not in states: sys.exit(f"FAIL: --only {k}: not a routable State page")
    os.makedirs(out, exist_ok=True)
    relay_fail=[]; shot_fail=[]
    relay=Relay(lambda where, msg: relay_fail.append(msg))
    if hold: relay.delay={"fa1":hold}
    if plant: relay.extra=lambda route, entry: plant_closer(route, entry, relay_fail)
    rows=[]; checked=[]
    with sync_playwright() as p:
        b=p.chromium.launch()
        for vp in vps:
            ctx=new_context(b, relay, **VIEWPORTS[vp]); pg=ctx.new_page()
            relay.current=f"{vp} sign-in"; sign_in(pg, f"{M}/home?creator=fa1")
            for key in keys:
                relay.current=f"{vp} {key}"
                try: got=check_state(pg, vp, key, n, known)
                except Exception: got=[]
                rows+=got; checked.append((vp, key))
                line=no_reach(vp, key, rows)
                if line: print(line, flush=True)
            if shots:
                for key in (keys if only else ["profile/state-edit"]):
                    relay.current=f"{vp} {key} shots"; shoot(pg, vp, key, out, shot_fail, known)
            ctx.unroute_all(behavior="ignoreErrors"); ctx.close()
        relay.current="teardown"; b.close()
    if plant: relay_fail+=plant_failures(relay.log)
    with open(os.path.join(out,"closers.json"),"w") as f: json.dump([public(r) for r in rows], f, indent=1)
    with open(os.path.join(out,"requests.json"),"w") as f: json.dump(relay.log, f, indent=1)
    for line in summary(rows, checked, relay.log): print(line)
    if relay_fail: print(f"FAIL: relay recorded {len(relay_fail)} failure(s)")
    sys.exit(exit_code(rows, checked, relay.log, relay_fail+shot_fail))

if __name__=="__main__": main()
