import json, multiprocessing as mp, os, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, BUILT, Relay, href_of, is_state, mirror_frame, mirror_pages, new_context, sign_in
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
OUT=os.path.join(REPO,".scratch/fansly-mirror-check/clickall")
VIEWPORTS={"desktop":{"viewport":{"width":1440,"height":900}},"phone":{"viewport":{"width":390,"height":844},"is_mobile":True,"has_touch":True}}
WIRE = Path(REPO, "scripts/fansly-mirror/wire.mjs")
MODAL = json.loads(subprocess.check_output([
    "node", "--input-type=module", "--eval",
    "const { MODAL } = await import(process.argv[1]); console.log(JSON.stringify(MODAL));",
    WIRE.as_uri(),
], text=True))
RISKY=re.compile(r"\b(?:delete|remove|cancel subscription|unsend|send|post|publish|pay|withdraw|log ?out|sign ?out)\b", re.I)
SETTLE_MS=600

COLLECT="""([modal, scope]) => {
  const root = (scope && document.querySelector(scope)) || document.body;
  const cur = (e) => e && e.nodeType === 1 ? getComputedStyle(e).cursor : "";
  const set = new Set();
  for (const e of root.querySelectorAll("a, button, [role=button], .btn, input[type=checkbox], input[type=radio], select, [tabindex]:not([tabindex='-1'])"))
    set.add(e.matches("a.oi-state-link") && e.parentElement !== root ? e.parentElement : e);
  for (const e of root.querySelectorAll("*")) if (cur(e) === "pointer" && cur(e.parentElement) !== "pointer") set.add(e.matches("a.oi-state-link") ? e.parentElement : e);
  const same = (a, b) => { const r = a.getBoundingClientRect(), s = b.getBoundingClientRect(); return Math.abs(r.x - s.x) < 3 && Math.abs(r.y - s.y) < 3 && Math.abs(r.width - s.width) < 3 && Math.abs(r.height - s.height) < 3; };
  const els = [...set].filter((e) => {
    for (let p = e.parentElement; p; p = p.parentElement) if (set.has(p) && (p.matches("a[href], button") || same(p, e))) return false;
    const r = e.getBoundingClientRect();
    return e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && r.width >= 1 && r.height >= 1;
  });
  window.__oiCA = els;
  const seen = {};
  return els.map((e) => {
    const own = e.matches("a.oi-state-backdrop") ? "backdrop" : (e.getAttribute("aria-label") || e.textContent || e.getAttribute("title") || "").replace(/\\s+/g, " ").trim().slice(0, 40);
    const land = e.closest(modal + ", header, nav, footer, aside, [data-oi-nav]");
    const where = land ? land.localName + (land.classList[0] ? "." + land.classList[0] : "") : "page";
    const sig = `${e.localName}${[...e.classList].filter((c) => !c.startsWith("oi-") && !/[:\\[\\]\\/]/.test(c)).sort().slice(0, 4).map((c) => "." + c).join("")} [${where}]`;
    const k = sig + "|" + own; seen[k] = (seen[k] || 0) + 1;
    return { sig, label: own, ord: seen[k], modal: !!e.closest(modal), select: e.localName === "select" && !e.disabled };
  });
}"""

PROBE="""(i) => {
  const e = window.__oiCA?.[i];
  if (!e || !e.isConnected || !e.checkVisibility()) return { why: "hidden" };
  e.scrollIntoView({ block: "center", inline: "center" });
  const r = e.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return { why: "zero-size" };
  const fe = frameElement, box = fe?.getBoundingClientRect();
  const fs = e.matches("a.oi-state-backdrop") ? [.995, .005, .5, .25, .75] : [.5, .2, .8];
  const clip = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  for (const fy of fs) for (const fx of fs) {
    const x = clip(r.left + r.width * fx, Math.max(r.left, 1), Math.min(r.right, innerWidth) - 1), y = clip(r.top + r.height * fy, Math.max(r.top, 1), Math.min(r.bottom, innerHeight) - 1);
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(hit === e || e.contains(hit))) continue;
    if (!fe) return { x, y };
    const tx = box.left + fe.clientLeft + x, ty = box.top + fe.clientTop + y;
    if (parent.document.elementFromPoint(tx, ty) === fe) return { x: tx, y: ty };
  }
  return { why: "covered" };
}"""

SNAP="""() => { let n = 0, h = 0;
  for (const e of document.body.querySelectorAll("*")) {
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const r = e.getBoundingClientRect(); n++;
    const k = `${Math.round(r.x + scrollX)},${Math.round(r.y + scrollY)},${Math.round(r.width)},${Math.round(r.height)},${e.getAttribute("class")},${e.getAttribute("aria-selected")},${e.getAttribute("aria-expanded")};`;
    for (let i = 0; i < k.length; i++) h = (h * 31 + k.charCodeAt(i)) % 1000000007;
  }
  return n + ":" + h + ":" + [...document.querySelectorAll("input[type=checkbox], input[type=radio]")].map((i) => +i.checked).join("") + ":" + location.href.split("#")[0];
}"""

def worker(jobs, results, claims, lock):
    failures=[]
    def fail(where, msg): failures.append(f"{where}: {msg}")
    relay=Relay(fail); hits={"n":0}; ctxs={}; navigations={}
    def page_for(vp):
        if vp not in ctxs:
            ctx=new_context(b, relay, **VIEWPORTS[vp]); pg=ctx.new_page()
            ctx.on("page", lambda np: np is not pg and (hits.__setitem__("n", hits["n"]+1), np.close()))
            def started(request):
                if request.is_navigation_request():
                    navigations[request.frame] = (request, None)
                    if request.frame == pg.main_frame:
                        hits["n"] += 1

            def finished(request):
                response = request.response() if request.is_navigation_request() else None
                if response and navigations.get(request.frame, (None,))[0] == request:
                    navigations[request.frame] = (request, response)

            pg.on("request", started)
            pg.on("requestfinished", finished)
            pg.on("filechooser", lambda fc: hits.__setitem__("n", hits["n"]+1))
            pg.on("dialog", lambda d: (hits.__setitem__("n", hits["n"]+1), d.dismiss()))
            sign_in(pg, f"{href_of('home/index')}?creator=fa1"); ctxs[vp]=pg
        return ctxs[vp]
    def run(job):
        vp, key, built=job; relay.current=f"{vp} {key}"
        pg=page_for(vp); rows=[]
        path=key if built else href_of(key)
        def load():
            pg.goto(f"{BASE}{path}?creator=fa1", wait_until="load", timeout=90000)
            if built:
                try: pg.get_by_role("heading", name=BUILT[key][1], exact=True).first.wait_for(timeout=15000)
                except Exception: pass
                pg.wait_for_timeout(500); return pg.main_frame
            fr=mirror_frame(pg, key)
            if not fr: pg.goto(f"{BASE}{path}?creator=fa1", wait_until="load", timeout=90000); fr=mirror_frame(pg, key)
            if fr: pg.wait_for_timeout(300)
            return fr
        def collect(fr): return fr.evaluate(COLLECT, [MODAL, "main" if built else None])
        fr=load()
        if not fr:
            return [{"viewport":vp,"page":key,"signature":"-","label":"-","result":"no-frame"}]
        cands=cur=collect(fr); stale=False; seen=set()
        for c in cands:
            ident=(c["sig"], c["label"], c["ord"])
            claim=(vp, key if (is_state(key) and c["modal"]) else "", c["sig"], c["label"])
            if claim in seen: continue
            with lock:
                if claim in claims: continue
            row={"viewport":vp,"page":key,"signature":c["sig"],"label":c["label"],"modal":c["modal"] and is_state(key)}
            if built and RISKY.search(c["label"]):
                with lock: claims[claim]=1
                rows.append({**row,"result":"skipped-risky"}); continue
            if stale:
                fr=load(); stale=False
                if not fr: rows.append({**row,"result":"no-frame"}); break
                cur=collect(fr)
            idx=next((j for j,d in enumerate(cur) if (d["sig"],d["label"],d["ord"])==ident), None)
            if idx is None: rows.append({**row,"result":"gone"}); continue
            at=fr.evaluate(PROBE, idx)
            if "x" not in at: seen.add(claim); rows.append({**row,"result":"unreachable","why":at["why"]}); continue
            with lock:
                if claim in claims: continue
                claims[claim]=1
            top=pg.url.split("#")[0]
            if vp=="desktop": pg.mouse.move(at["x"], at["y"]); pg.wait_for_timeout(120)
            try:
                before=fr.evaluate(SNAP)
                n0=hits["n"]
                navigations.clear()
                if vp=="phone": pg.touchscreen.tap(at["x"], at["y"])
                else: pg.mouse.click(at["x"], at["y"])
                alive=False; end=time.time()+SETTLE_MS/1000
                while time.time()<end and (row["modal"] or not alive):
                    pg.wait_for_timeout(100)
                    navigation = (navigations.get(pg.main_frame) or navigations.get(fr)) if row["modal"] else None
                    if navigation:
                        request, response = navigation
                        alive = (response is not None and response.status < 400
                                 and request.redirected_to is None
                                 and request.frame.url.split("#")[0] == response.url)
                    elif not alive:
                        alive=hits["n"]!=n0 or pg.url.split("#")[0]!=top or fr.evaluate(SNAP)!=before
            except Exception as e:
                why = str(e).partition("\n")[0] or type(e).__name__
                rows.append({**row,"result":"error","why":why[:120]})
                stale=True
                continue
            if not alive and c["select"] and not navigation: alive=True
            rows.append({**row,"result":"alive" if alive else "dead"})
            if alive or navigation: stale=True
            if vp=="desktop": pg.mouse.move(0, 0)
        return rows
    with sync_playwright() as p:
        b=p.chromium.launch()
        while (job:=jobs.get()) is not None:
            t0=time.time()
            try: rows=run(job)
            except Exception as e:
                rows=[{"viewport":job[0],"page":job[1],"signature":"-","label":"-","result":"error","why":str(e).splitlines()[0][:160]}]
                pg=ctxs.pop(job[0], None)
                if pg: pg.context.close()
            results.put({"rows":rows,"failures":failures[:],"done":f"{job[0]} {job[1]}","secs":round(time.time()-t0,1)}); failures.clear()
        relay.current="teardown"
        for pg in ctxs.values(): pg.context.close()
        b.close()
    results.put({"exit":True,"failures":failures})

def scrub(rows, capture, plan):
    texts=[{"where":f"{i} label","text":r["label"]} for i,r in enumerate(rows)]+[{"where":f"{i} sig","text":r["signature"]} for i,r in enumerate(rows)]
    hits=json.loads(subprocess.run(["node",os.path.join(HERE,"kinds.mjs"),"--capture",capture,"--plan",plan],input=json.dumps(texts),capture_output=True,text=True,check=True).stdout)
    for h in hits:
        i, part=h["where"].split(" "); r=rows[int(i)]
        if part=="label": r["label"]="[redacted]"
        else: r["signature"]="[redacted]"
    return len(hits)

def strict_state_failures(rows, viewports):
    failures = []
    clicked = set()
    for row in rows:
        if not is_state(row["page"]):
            continue
        result = row["result"]
        if row.get("modal") and result in ("alive", "dead"):
            clicked.add(row["viewport"])
        if result in ("error", "no-frame") or (row.get("modal") and result in ("dead", "gone", "unreachable")):
            failures.append(f'{row["viewport"]} {row["page"]} {row["signature"]} {row["label"]}: {result}')
    failures.extend(f"{vp}: no State modal controls clicked" for vp in viewports if vp not in clicked)
    return failures


def main():
    args=sys.argv[1:]
    def opt(name, default=None):
        if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
        if default is None: sys.exit("usage: clickall.py --capture <capture dir> [--plan <mirror_plan.json>] [--jobs 4] [--viewports desktop,phone] [--strict-states]")
        return default
    capture=opt("--capture"); plan=opt("--plan", os.path.join(REPO,"fansly/capture/mirror_plan.json"))
    n=int(opt("--jobs","4")); vps=opt("--viewports","desktop,phone").split(","); strict="--strict-states" in args
    os.makedirs(OUT, exist_ok=True)
    pages=mirror_pages()
    if not pages: sys.exit("FAIL: the pages table lists no routable Fansly mirror page")
    work=[(vp,k,False) for vp in vps for k in pages]+[(vp,k,True) for vp in vps for k in BUILT]
    sp=mp.get_context("spawn"); man=sp.Manager(); claims=man.dict(); lock=man.Lock(); jobs=sp.Queue(); results=sp.Queue()
    for w in work: jobs.put(w)
    for _ in range(n): jobs.put(None)
    procs=[sp.Process(target=worker, args=(jobs, results, claims, lock)) for _ in range(n)]
    for pr in procs: pr.start()
    rows=[]; failures=[]; done=0; exited=0; t0=time.time()
    while exited<n:
        try: r=results.get(timeout=10)
        except Exception:
            if not any(pr.is_alive() for pr in procs): failures.append("every worker exited without finishing"); break
            continue
        failures+=r["failures"]
        if r.get("exit"): exited+=1; continue
        rows+=r["rows"]; done+=1
        if "done" in r: print(f"[{done}/{len(work)} {round(time.time()-t0)}s] {r['done']}: {sum(x['result']=='alive' for x in r['rows'])} alive, {sum(x['result']=='dead' for x in r['rows'])} dead ({r['secs']}s)", flush=True)
    for pr in procs: pr.join()
    masked=scrub(rows, capture, plan)
    if strict: failures.extend(strict_state_failures(rows, vps))
    counted=[r for r in rows if r["result"] in ("alive","dead","skipped-risky")]
    alive, dead, skipped=(sum(r["result"]==k for r in counted) for k in ("alive","dead","skipped-risky"))
    other={k: sum(r["result"]==k for r in rows) for k in ("unreachable","gone","error","no-frame")}
    with open(os.path.join(OUT,"report.json"),"w") as f: json.dump({"rows":rows,"failures":failures}, f, indent=1)
    with open(os.path.join(OUT,"report.md"),"w") as f:
        f.write("| viewport | page | signature | label | result |\n|---|---|---|---|---|\n")
        for r in sorted(rows, key=lambda r: (r["viewport"], r["page"], r["result"])):
            f.write(f"| {r['viewport']} | {r['page']} | `{r['signature']}` | {r['label'].replace('|','/')} | {r['result']}{' (modal)' if r.get('modal') else ''} |\n")
    print(f"labels masked: {masked}; not counted: {', '.join(f'{k} {v}' for k,v in other.items())}; report {os.path.relpath(OUT, REPO)}/report.md")
    for vp in vps:
        v=[r for r in counted if r["viewport"]==vp]
        print(f"  {vp}: clickables: {len(v)}, alive: {sum(r['result']=='alive' for r in v)}, dead: {sum(r['result']=='dead' for r in v)}, skipped: {sum(r['result']=='skipped-risky' for r in v)}")
    print(f"clickables: {len(counted)}, alive: {alive}, dead: {dead}, skipped: {skipped}")
    bad=[r for r in rows if r["result"]=="dead" and r.get("modal")]
    print(f"dead in State modals: {len(bad)}")
    for r in bad: print(f"dead in a State's modal: {r['viewport']} {r['page']} {r['signature']} {r['label']}")
    for m in failures: print("FAIL:", m)
    if failures: sys.exit(1)

if __name__=="__main__": main()
