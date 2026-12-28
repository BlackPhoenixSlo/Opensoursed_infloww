import json, os, re, subprocess, sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, CREATOR, HERE, LAUNCH, M, ME, MIRROR, NO_CREATOR_HINT, NOT_YET, OVERLAY, OVERLAY_OUTSIDE, PLANTS, PLATFORM_LABEL, RENDER_ARGS, SCRATCH, Relay, deep, deep_links, frame_src, hidden_openers, href_of, is_state, key_of, kinds_args, mirror_frame, mirror_pages, new_context, not_yet, planter, private, reach, refs, shut_backdrops, sign_in, state_openers, state_ways, text, watch
REPO=os.path.dirname(os.path.dirname(HERE))
SHOTS=os.path.join(REPO,SCRATCH,"render")
os.makedirs(SHOTS, exist_ok=True)
args=sys.argv[1:]
def switch(name): return name in args and not args.remove(name)
EMPTY=switch("--empty-table")
def opt(name, default=None):
    if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
    if default is None: sys.exit(f"usage: render.py {RENDER_ARGS} {' '.join(f'[--plant-{n}]' for n in PLANTS)} [--empty-table]")
    return default
KINDS=kinds_args(opt); SHUT, REASONS=not_yet(args)
NAMES=[n for n in PLANTS if switch(f"--plant-{n}")]
pages=mirror_pages(EMPTY)
failures={}; texts=[]; edges=set(); declared=set(); unreachable={}
def fail(where, msg):
    failures.setdefault(where, []).append(msg); print("FAIL:", where, msg)
if not pages:
    print("pages checked: 0, failed: 0"); print("FAIL: the pages table lists no routable mirror page"); sys.exit(1)
relay=Relay(fail)
relay.extra=planter(NAMES, pages[0])
APP_TEXT=[NO_CREATOR_HINT, *(f"@{m['username']}" for m in ME.values())]
def grab(pg, fr, where):
    for label, doc in [("top", pg), ("frame", fr)]:
        if not doc: continue
        seen=text(doc)
        if label=="top":
            for h in APP_TEXT: seen=seen.replace(h, "")
            seen=re.sub(rf"(?m)^{re.escape(PLATFORM_LABEL)}$", "", seen)
        texts.append({"where":f"{where} ({label})","text":seen})
def goto(pg, path):
    pg.goto(f"{BASE}{path}{'&' if '?' in path else '?'}creator={CREATOR}", wait_until="load", timeout=90000)
WIRE=f"a.oi-state-link, a.oi-state-backdrop, a[target=_top][href^='{M}/'][href*='/state-']"
checked=0; linked=set()
with sync_playwright() as p:
    b=p.chromium.launch(args=LAUNCH); ctx=new_context(b, relay); pg=ctx.new_page(); watch(pg, relay)
    sign_in(pg, f"{href_of(pages[0])}?creator={CREATOR}")
    for key in pages:
        relay.current=key; checked+=1; path=href_of(key)
        goto(pg, path); fr=mirror_frame(pg, key)
        if not fr: fail(key, f"no frame on {frame_src(key)} (url {private(pg.url)})"); pg.screenshot(path=f"{SHOTS}/{key.replace('/','__')}.png"); continue
        if urlsplit(pg.url).path!=path: fail(key, f"url {private(pg.url)}, expected {path}")
        avatars=deep(fr, "return deepAll(arg).map(e => e.localName === 'img' ? e.getAttribute('src') || '' : e.style.backgroundImage);", "[data-oi-avatar]")
        if any(MIRROR+"static/" not in a for a in avatars): fail(key, f"a [data-oi-avatar] left the local placeholder with no {PLATFORM_LABEL} creator: {[private(a) for a in avatars]}")
        try: pg.get_by_text(NO_CREATOR_HINT).wait_for(timeout=5000)
        except Exception: fail(key, f"no '{NO_CREATOR_HINT}' hint")
        pg.wait_for_timeout(500)
        if not text(fr).strip(): fail(key, "empty page content")
        grab(pg, fr, key); refs(pg, key, fail)
        pg.screenshot(path=f"{SHOTS}/{key.replace('/','__')}.png")
        wires=deep(fr, "return deepAll(arg).map(a => [a.className, a.getAttribute('href')]);", WIRE); overlay=deep(fr, OVERLAY_OUTSIDE, OVERLAY)
        print(json.dumps({"page":key,"url":private(pg.url).replace(BASE,""),"frame":private(fr.url).replace(BASE,""),"wires":len(wires)}))
        linked|={key_of(href.split("?")[0]) for _,href in wires}-{key}; declared|={(path, href.split("?")[0]) for _,href in wires}; moved=False; shut={}
        for i,(cls,href) in enumerate(wires):
            if moved: goto(pg, path); fr=mirror_frame(pg, key); moved=False
            if not fr: fail(key, f"no frame before wire {i}"); break
            target=href.split("?")[0]; href=private(href); el, at=reach(fr, WIRE, i)
            if "x" not in at:
                unreachable.setdefault(key, []).append(at["why"]); print(json.dumps({"page":key,"unreachable":cls,"href":href,"why":at["why"]}))
                if cls=="oi-state-backdrop": shut[i]=at["why"]
                continue
            try: moved=True; el.click(position={"x":at["x"],"y":at["y"]}, timeout=5000)
            except Exception as e: fail(key, f"{cls} {i} -> {href}: cannot click ({private(str(e).splitlines()[0][:120])})"); continue
            to=mirror_frame(pg, key_of(target))
            got=urlsplit(pg.url)
            print(json.dumps({"page":key,"click":cls,"href":href,"url":private(pg.url).replace(BASE,""),"frame":private(to.url).replace(BASE,"") if to else None}))
            if got.path!=target or not to: fail(key, f"{cls} {i} -> {href}: landed on {private(pg.url).replace(BASE,'')} with frame {private(to.url) if to else None}")
            elif f"creator={CREATOR}" not in (got.query or ""): fail(key, f"{cls} {i} -> {href}: lost ?creator= ({private(pg.url)})")
            else: edges.add((path, target)); grab(pg, to, f"{key} -> {key_of(target)}")
        blocked=shut_backdrops([(cls, private(href)) for cls,href in wires], shut)
        if overlay and blocked: fail(key, f"the page has an overlay ({OVERLAY}) with room around its dialog but a backdrop cannot be reached: {'; '.join(blocked)}")
    seen={href_of(k) for k in pages if not is_state(k)}; todo=list(seen)
    while todo:
        f=todo.pop()
        for t in {t for g,t in edges if g==f}-seen: seen.add(t); todo.append(t)
    listed=deep_links(args); alone, problems=state_openers(pages, linked, listed)
    for key, msg in problems: fail(key, msg)
    hidden, one_way=hidden_openers(args)
    for key, msg in state_ways([k for k in pages if is_state(k) and k in linked], edges, declared, seen, hidden, one_way): fail(key, msg)
    for key, label in SHUT:
        relay.current=key; checked+=1
        if not label: fail(key, "not captured, and the route answers 404 instead of a not-yet page"); continue
        goto(pg, href_of(key))
        for what, el in (("label", pg.get_by_role("heading", name=label, exact=True)), ("line", pg.get_by_text(NOT_YET, exact=True))):
            try: el.first.wait_for(timeout=15000)
            except Exception: fail(key, f"the not-yet page does not show its {what}")
        shown=" ".join(pg.locator("body").inner_text().split()).lower()
        if any(r.lower() in shown for r in REASONS): fail(key, "the not-yet page shows why it was not captured")
        if pg.locator("iframe").count(): fail(key, "the not-yet page holds a frame")
        pg.screenshot(path=f"{SHOTS}/{key.replace('/','__')}.png"); print(json.dumps({"page":key,"not yet":label}))
    relay.current="teardown"; ctx.close(); b.close()
kinds=json.loads(subprocess.run(["node",os.path.join(HERE,"kinds.mjs"),*KINDS],input=json.dumps(texts),capture_output=True,text=True,check=True).stdout)
for hit in kinds: fail(hit["where"].split(" ")[0], f"rendered text kinds {', '.join(hit['kinds'])} in {hit['where']}")
print(f"rendered texts scanned: {len(texts)}")
for key in alone: print(f"deep link only: {key} ({listed[key]})")
for key, why in hidden.items(): print(f"hidden opener: {key} ({why})")
why=[w for ws in unreachable.values() for w in ws]
print(f"unreachable wires: {len(why)} on {len(unreachable)} page(s) ({', '.join(f'{w} {why.count(w)}' for w in sorted(set(why))) or 'none'})")
with open(os.path.join(SHOTS,"requests.json"),"w") as f: json.dump(relay.log, f, indent=1)
print(f"requests: {len(relay.log)} logged, {sum('aborted' in e for e in relay.log)} aborted, {sum(bool(e.get('mocked')) for e in relay.log)} mocked; log {os.path.relpath(SHOTS, REPO)}/requests.json")
print(f"pages checked: {checked}, failed: {len(failures)}")
if failures:
    print("FAIL:", *[f"{k}: {m}" for k,ms in failures.items() for m in ms], sep="\n  "); sys.exit(1)
print("render ok")
