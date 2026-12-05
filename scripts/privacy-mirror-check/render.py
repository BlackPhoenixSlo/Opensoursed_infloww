import json, os, re, subprocess, sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, CREATOR, HOST, M, ME, MIRROR, NO_CREATOR_HINT, OVERLAY, OVERLAY_OUTSIDE, PLATFORM_LABEL, Relay, deep, frame_src, href_of, is_state, key_of, mirror_frame, mirror_pages, new_context, reach, sign_in, text, watch
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
SHOTS=os.path.join(REPO,".scratch/privacy-mirror-check/render")
os.makedirs(SHOTS, exist_ok=True)
args=sys.argv[1:]
def switch(name): return name in args and not args.remove(name)
PLANT_IMG, PLANT_POST, PLANT_IP, PLANT_NAME, PLANT_FORM, PLANT_PRECONNECT, PLANT_SRCDOC, EMPTY = (switch(s) for s in ["--plant-remote-img","--plant-post","--plant-ip","--plant-name","--plant-form","--plant-preconnect","--plant-srcdoc-post","--empty-table"])
def opt(name, default=None):
    if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
    if default is None: sys.exit("usage: render.py --capture <capture dir> [--plan <mirror_plan.json>] [--plant-remote-img] [--plant-post] [--plant-ip] [--plant-name] [--plant-form] [--plant-preconnect] [--plant-srcdoc-post] [--empty-table]")
    return default
CAPTURE=opt("--capture"); PLAN=opt("--plan", os.path.join(REPO,"fansly/capture/mirror_plan.privacy.json"))
PLANTS="".join(p for on, p in [(PLANT_IMG,'<img src="https://example.org/oi-plant.png" alt="">'),(PLANT_POST,"<script>fetch('/admin/oi-plant', {method: 'POST', body: '{}'}).catch(() => {})</script>"),(PLANT_IP,"<p>198.51<span hidden>x</span>.100.7</p>"),(PLANT_NAME,"<p>brisa<span hidden>x</span>luar</p>"),(PLANT_FORM,'<form method="post" target="_top" action="/admin/oi-plant"></form><script>document.forms[document.forms.length - 1].submit()</script>'),(PLANT_PRECONNECT,'<link rel="preconnect" href="https://example.org">'),(PLANT_SRCDOC,"<iframe srcdoc=\"<script>fetch('/admin/oi-plant', {method: 'POST', body: '{}'}).catch(() => {})</script>\"></iframe>")] if on)
pages=mirror_pages(EMPTY)
failures={}; texts=[]; edges=set(); unreachable={}
def fail(where, msg):
    failures.setdefault(where, []).append(msg); print("FAIL:", where, msg)
if not pages:
    print("pages checked: 0, failed: 0"); print("FAIL: the pages table lists no routable Privacy mirror page"); sys.exit(1)
relay=Relay(fail)
def plant(route, entry):
    if not PLANTS or urlsplit(route.request.url).path!=frame_src(pages[0]): return False
    r=route.fetch(); entry["planted"]=True
    route.fulfill(response=r, body=r.text().replace("</body>", PLANTS+"</body>", 1)); return True
relay.extra=plant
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
def refs(pg, where):
    for f in pg.frames:
        try: off=f.evaluate(REFS, HOST)
        except Exception as e: fail(where, f"ref sweep failed in {f.url}: {str(e).splitlines()[0][:120]}"); continue
        for u in sorted(set(off)): fail(where, f"off-host ref in {f.url}: {u}")
WIRE=f"a.oi-state-link, a.oi-state-backdrop, a[target=_top][href^='{M}/'][href*='/state-']"
checked=0
with sync_playwright() as p:
    b=p.chromium.launch(); ctx=new_context(b, relay); pg=ctx.new_page(); watch(pg, relay)
    sign_in(pg, f"{href_of(pages[0])}?creator={CREATOR}")
    for key in pages:
        relay.current=key; checked+=1; path=href_of(key)
        goto(pg, path); fr=mirror_frame(pg, key)
        if not fr: fail(key, f"no frame on {frame_src(key)} (url {pg.url})"); pg.screenshot(path=f"{SHOTS}/{key.replace('/','__')}.png"); continue
        if urlsplit(pg.url).path!=path: fail(key, f"url {pg.url}, expected {path}")
        avatars=deep(fr, "return deepAll(arg).map(e => e.localName === 'img' ? e.getAttribute('src') || '' : e.style.backgroundImage);", "[data-oi-avatar]")
        if any(MIRROR+"static/" not in a for a in avatars): fail(key, f"a [data-oi-avatar] left the local placeholder with no privacy.com.br creator: {avatars}")
        try: pg.get_by_test_id("privacy-no-creator-hint").wait_for(timeout=5000)
        except Exception: fail(key, f"no '{NO_CREATOR_HINT}' hint")
        pg.wait_for_timeout(500)
        if not text(fr).strip(): fail(key, "empty page content")
        grab(pg, fr, key); refs(pg, key)
        pg.screenshot(path=f"{SHOTS}/{key.replace('/','__')}.png")
        wires=deep(fr, "return deepAll(arg).map(a => [a.className, a.getAttribute('href')]);", WIRE); overlay=deep(fr, OVERLAY_OUTSIDE, OVERLAY)
        print(json.dumps({"page":key,"url":pg.url.replace(BASE,""),"frame":fr.url.replace(BASE,""),"wires":len(wires)}))
        moved=False
        for i,(cls,href) in enumerate(wires):
            if moved: goto(pg, path); fr=mirror_frame(pg, key); moved=False
            if not fr: fail(key, f"no frame before wire {i}"); break
            target=href.split("?")[0]; el, at=reach(fr, WIRE, i)
            if "x" not in at:
                unreachable.setdefault(key, []).append(at["why"]); print(json.dumps({"page":key,"unreachable":cls,"href":href,"why":at["why"]}))
                if cls=="oi-state-backdrop" and overlay: fail(key, f"the page has an overlay ({OVERLAY}) with room around its dialog but its backdrop {i} -> {href} is {at['why']}")
                continue
            try: moved=True; el.click(position={"x":at["x"],"y":at["y"]}, timeout=5000)
            except Exception as e: fail(key, f"{cls} {i} -> {href}: cannot click ({str(e).splitlines()[0][:120]})"); continue
            to=mirror_frame(pg, key_of(target))
            got=urlsplit(pg.url)
            print(json.dumps({"page":key,"click":cls,"href":href,"url":pg.url.replace(BASE,""),"frame":to.url.replace(BASE,"") if to else None}))
            if got.path!=target or not to: fail(key, f"{cls} {i} -> {href}: landed on {pg.url.replace(BASE,'')} with frame {to.url if to else None}")
            elif f"creator={CREATOR}" not in (got.query or ""): fail(key, f"{cls} {i} -> {href}: lost ?creator= ({pg.url})")
            else: edges.add((path, target)); grab(pg, to, f"{key} -> {key_of(target)}")
    seen={href_of(k) for k in pages if not is_state(k)}; todo=list(seen)
    while todo:
        f=todo.pop()
        for t in {t for g,t in edges if g==f}-seen: seen.add(t); todo.append(t)
    for key in filter(is_state, pages):
        here=href_of(key); back={here.rsplit("/",1)[0]}|{g for g,t in edges if t==here}
        if here not in seen: fail(key, "no chain of reachable wires from a non-State page opens this State")
        if not any((here,g) in edges for g in back): fail(key, f"no reachable wire goes back to its parent or a page that opens it ({', '.join(sorted(g.removeprefix(M) for g in back))})")
    relay.current="teardown"; ctx.close(); b.close()
kinds=json.loads(subprocess.run(["node",os.path.join(HERE,"kinds.mjs"),"--capture",CAPTURE,"--plan",PLAN],input=json.dumps(texts),capture_output=True,text=True,check=True).stdout)
for hit in kinds: fail(hit["where"].split(" ")[0], f"rendered text kinds {', '.join(hit['kinds'])} in {hit['where']}")
print(f"rendered texts scanned: {len(texts)}")
why=[w for ws in unreachable.values() for w in ws]
print(f"unreachable wires: {len(why)} on {len(unreachable)} page(s) ({', '.join(f'{w} {why.count(w)}' for w in sorted(set(why))) or 'none'})")
with open(os.path.join(SHOTS,"requests.json"),"w") as f: json.dump(relay.log, f, indent=1)
print(f"requests: {len(relay.log)} logged, {sum('aborted' in e for e in relay.log)} aborted, {sum(bool(e.get('mocked')) for e in relay.log)} mocked; log {os.path.relpath(SHOTS, REPO)}/requests.json")
print(f"pages checked: {checked}, failed: {len(failures)}")
if failures:
    print("FAIL:", *[f"{k}: {m}" for k,ms in failures.items() for m in ms], sep="\n  "); sys.exit(1)
print("render ok")
