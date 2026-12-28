import argparse, json, os, sys
from fnmatch import fnmatchcase
from functools import partial
from mocks import PLANTS, REPO, SCRATCH, Relay, is_state, mirror_pages, planter, shared

base=shared("clickall")
CHROME=f"{base.CHROME}, app-header"
base.OUT=os.path.join(REPO,SCRATCH,"clickall")
DIALOG=".cdk-overlay-container, .cdk-overlay-pane, mat-dialog-container, [role=dialog], [role=menu]"
base.MODAL=f"{DIALOG}, body:not(:has(.cdk-overlay-pane, mat-dialog-container, [role=dialog])) app-menu-model"
base.SETTLE_MS=4000
base.WORDS_ONLY={("phone","scheduled-posts")}
base.settled=lambda pg, key, timeout=60, settled=base.settled: settled(pg, key, timeout)
def patched(js, *needles):
    if gone:=[n for n in needles if n not in js]: raise SystemExit(f"FAIL: Privacy's clickall JS no longer contains {gone}; the LoyalFans patch would not apply")
    return js.replace(base.CHROME, CHROME).replace(base.CONTROLS, f"{base.CONTROLS}:not(.cdk-visually-hidden), .oi-dead").replace(base.CURRENT, ":not(*)")
base.COLLECT, base.PROBE=patched(base.COLLECT, base.CHROME, base.CONTROLS, base.CURRENT), patched(base.PROBE, base.CHROME)
base.same_control=lambda c: (c["sig"], c["wiring"])

BUTTON='<button {} style="position:fixed;left:40%;top:40%;width:80px;height:40px;z-index:9">Planted</button>'
PLANTS["dead"]=BUTTON.format('class="planted-dead"')
PLANTS["click-post"]=BUTTON.format('''onclick="fetch('/admin/oi-plant', {method: 'POST', body: '{}'}).catch(() => {})"''')
PLANTS["broken-answer"]=BUTTON.format('class="planted-broken" onclick="this.style.width=\'99px\'; fetch(\'/loyalfans-mirror/pages/oi-plant-missing.html\')"')
PLANTS["twin"]=BUTTON.format('class="planted-twin" onclick="this.style.width=\'99px\'"')+BUTTON.format('class="planted-twin"').replace("top:40%","top:60%")
PLANTS["selected"]=BUTTON.format('class="planted-selected" role="tab" aria-selected="true"')
PLANTS["input"]='<input type="button" value="Planted" class="planted-input" style="position:fixed;left:40%;top:40%;z-index:9;cursor:default">'
SWITCHES=("dead","click-post","broken-answer","twin","selected","input")

KINDS=("site-disabled","not-yet","covered")
def entry(pages, sig, kind, reason, viewports=base.BOTH, **more): return {"pages":pages, "sig":sig, "label":None, "viewports":viewports, "kind":kind, "reason":reason, **more}
INERT=[
    entry("*", "button.notifications [app-header]", "not-yet", "the notifications list is left out of the capture"),
    entry(("home","home/*"), "button.publish [page]", "site-disabled", "Post now is disabled until something is written"),
    entry(("home","home/*"), "button.active.tab [page]", "site-disabled", "the tab already shown does nothing on the live site either"),
    entry(("home","home/*"), "a.username [page]", "not-yet", "fan profiles are not mirrored"),
    entry("home/state-media-cloud", "button.new-folder [mat-dialog-container.file-actions]", "not-yet", "the New folder dialog is not in the fixture capture"),
]
def load_inert(path):
    with open(path) as f: groups=json.load(f)
    return [entry(page, sig, g["kind"], g["reason"], **({"covered_by":g["covered_by"]} if "covered_by" in g else {}))
            for g in groups for sig, pages in g["controls"].items() for page in pages]
INERT_REAL=load_inert(os.path.join(os.path.dirname(os.path.abspath(__file__)), "inert_real.json"))

def check_inert(inert):
    for e in inert:
        if e["kind"] not in KINDS: raise ValueError(f"inert entry {e['sig']}: kind {e['kind']!r} is not one of {', '.join(KINDS)}")
        if not e["reason"].strip(): raise ValueError(f"inert entry {e['sig']}: no reason")
        if (e["kind"]=="covered")!=("covered_by" in e): raise ValueError(f"inert entry {e['sig']}: covered_by goes with kind 'covered'")
        if e.get("covered_by","").endswith("offscreen"): raise ValueError(f"inert entry {e['sig']}: off screen is a fault, not a reason")
    return inert

def pages_of(rows): return ["*"] if any(r["chrome"] for r in rows) else sorted({r["page"] for r in rows})

def unlisted(rows):
    groups={}
    for r in rows:
        if r["result"]=="dead-broken" or (r["result"]=="unreachable" and r.get("kind")!="covered"):
            groups.setdefault((r["signature"], "dead" if r["result"]=="dead-broken" else r.get("covered_by") or r["why"]), []).append(r)
    return sorted(((sig, how, pages_of(rs), sorted({r["viewport"] for r in rs}), len(rs)) for (sig, how), rs in groups.items()), key=lambda g: (-g[4], g[0]))

def without_text(rows):
    for r in rows:
        if "label" in r: r["label"]="-"
        if r.get("result")=="error": r["why"]="error"

def worker(plants, jobs, results, claims, lock):
    if plants:
        def planted(fail):
            relay=Relay(fail); relay.extra=planter(plants, "home"); return relay
        base.Relay=planted
    base.worker(jobs, results, claims, lock)

def main(argv=None):
    ap=argparse.ArgumentParser(prog="clickall.py")
    ap.add_argument("--jobs", type=int, default=2); ap.add_argument("--viewports", default="desktop,phone"); ap.add_argument("--pages", default="*"); ap.add_argument("--real-tree", action="store_true")
    for name in SWITCHES: ap.add_argument(f"--plant-{name}", action="store_true")
    args=ap.parse_args(argv); vps=args.viewports.split(",")
    plants=[n for n in SWITCHES if getattr(args, f"plant_{n.replace('-','_')}")]
    inert=check_inert(INERT_REAL if args.real_tree else INERT)
    os.makedirs(base.OUT, exist_ok=True)
    pages=mirror_pages()
    if not pages: sys.exit("FAIL: the pages table lists no routable mirror page")
    work=[(vp,k) for vp in vps for k in pages if fnmatchcase(k, args.pages)]
    if not work: sys.exit(f"FAIL: --pages {args.pages} matches no page")
    if plants and "home" not in {k for _,k in work}: sys.exit("FAIL: the plants go on home; --pages leaves it out")
    rows, behind, failures, retries=base.sweep(work, args.jobs, partial(worker, plants))
    unused=base.classify(rows, inert, set(work))
    if args.real_tree: without_text(rows); without_text(behind)
    if any(is_state(k) for _,k in work): failures+=base.strict_state_failures(rows, vps)
    failures+=base.unjudged(rows, vps)
    if args.real_tree:
        for sig, how, globs, on, count in unlisted(rows): print(f"unlisted: {sig} | {how} | {' '.join(globs)} | {','.join(on)} | {count}")
    base.report(rows, behind, failures, retries, unused, base.summarize(rows, unused, vps), vps, True, True)

if __name__=="__main__": main()
