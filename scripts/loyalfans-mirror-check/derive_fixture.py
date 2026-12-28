import hashlib, json, shutil, sys
from pathlib import Path

REPO=Path(__file__).resolve().parents[2]
SITE="https://www.loyalfans.com"
HASH="AB12CD34"
CREATOR={"role":"creator","username":"brisaluar","displayName":"Brisa Luar","accountId":"70000111"}
FAN={"role":"fan","username":"caiomareviva","displayName":"Caio Mareviva","accountId":"70000222"}
SUPPLIED={"names":[p[k] for p in (CREATOR, FAN) for k in ("username","displayName")], "ids":[CREATOR["accountId"], FAN["accountId"]],
          "texts":["boa noite, Caio","oi, tudo bem?","boa noite"], "amounts":["$4.99"], "common":[]}

CSS="""body{margin:0;font-family:sans-serif;background:#fff;color:#222}
body.darkMode{background:#121212;color:#eee}
html.dark{color-scheme:dark}
app-header{display:flex;gap:16px;align-items:center;padding:8px 16px}
app-header nav{display:flex;gap:12px}
.notifications,.user-avatar-wrapper{width:40px;height:40px}
.user-avatar-wrapper{cursor:pointer}
.user-avatar-wrapper img{width:40px;height:40px;border:1px solid #888;border-radius:50%}
.user-menu{position:fixed;top:56px;left:80px;z-index:1000;width:180px;padding:12px;background:#ddd;color:#222}
body.darkMode .user-menu,body.darkMode mat-dialog-container{background:#333;color:#eee}
.page{padding:16px;display:flex;flex-direction:column;align-items:flex-start;gap:12px}
.profile-tabs{display:flex;gap:12px}
.tab,.publish,.new-folder,.cloud,.emoji-btn,.invite,.close-modal{min-width:80px;min-height:32px}
.tab.active{font-weight:700}
.username,.last-message,.price,.open-page,.photos-grid,.emoji-picker{color:inherit}
.cdk-overlay-container{position:fixed;top:0;left:0;right:0;bottom:0;z-index:1000}
.cdk-overlay-backdrop{position:absolute;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.4)}
.cdk-overlay-pane{position:absolute;top:120px;left:60px;z-index:1000;width:260px}
mat-dialog-container{display:flex;flex-direction:column;gap:12px;padding:16px;background:#fff;color:#222}
"""
UI_TEXT=["Home","Messages","Subscribers","Followers","Media Cloud","New folder","Post now","Posts","Photos","Close","Emoji","Notifications","Subscribe for {price}","Email me","Save","Settings"]

HEADER='<app-header><nav class="logo"><a href="/profile">Home</a><a href="/messages">Messages</a><a href="/fans/subscribers">Subscribers</a></nav><button class="notifications" aria-label="Notifications"></button><div class="user-avatar-wrapper"><img src="/a.jpg" alt="brisaluar"></div></app-header>'
MENU='<app-menu-model><div class="user-menu active"><section>Brisa Luar</section><button class="cloud">Media Cloud</button><a class="open-page" href="/settings/profile">Settings</a></div></app-menu-model>'
def overlay(body): return f'<div class="cdk-overlay-container"><div class="cdk-overlay-backdrop"></div><div class="cdk-overlay-pane">{body}</div></div>'
CLOUD=overlay('<mat-dialog-container class="file-actions"><p>Media Cloud</p><button class="new-folder">New folder</button><button class="lf-close close-modal">Close</button></mat-dialog-container>')
EMOJI=overlay('<div role="dialog" class="emoji-picker"><button class="lf-close close-modal">Close</button><p>Emoji</p></div>')
def link(href, text): return f'<a class="open-page" href="{href}">{text}</a>'
def profile(photos=False):
    tabs="".join(f'<button class="tab{" active" if on else ""}">{name}</button>' for name, on in (("Posts", not photos), ("Photos", photos)))
    feed='<div class="photos-grid">Photos</div>' if photos else '<app-post><a class="username" href="/caiomareviva">Caio Mareviva</a><p class="post-text">boa noite, Caio</p><span class="price">$4.99</span></app-post>'
    return f'<div class="page"><div class="profile-tabs">{tabs}</div><button class="publish" disabled>Post now</button><p>Subscribe for $4.99</p>{link("/messages","Messages")}{link("/fans/subscribers","Subscribers")}{feed}</div>'
def thread(extra=""): return f'<div class="page">{link("/messages","Messages")}<app-conversation><p class="post-text">oi, tudo bem?</p></app-conversation><button class="emoji-btn">Emoji</button></div>{extra}'
def page(body, dark=False):
    return f'<!DOCTYPE html><html lang="en" class="{"dark" if dark else ""}"><head><meta charset="utf-8"><base href="/"><title>Brisa Luar</title><link rel="stylesheet" href="styles-AAAA1111.css"><script src="main-{HASH}.js" type="module"></script></head><body class="{"darkMode" if dark else ""}"><app-root>{HEADER}{body}</app-root></body></html>'

ROWS=[
    ("home","/profile",{},page(profile())),
    ("home/state-main-menu","/profile",{},page(profile()+MENU)),
    ("home/state-media-cloud","/profile",{},page(profile()+MENU+CLOUD)),
    ("home/state-photos","/profile",{},page(profile(photos=True))),
    ("home/state-dark","/profile",{"variant":"dark","optional":True},page(profile(), dark=True)),
    ("messages","/messages",{},page('<div class="page"><app-inbox><a class="open-page" href="/messages/w/caiomareviva"><div class="last-message">boa noite</div></a></app-inbox></div>')),
    ("messages/thread","/messages/w/{slug}",{},page(thread())),
    ("messages/thread/state-emoji-picker","/messages/w/{slug}",{},page(thread(EMOJI))),
    ("fans","/fans/subscribers",{},page(f'<div class="page">{link("/fans/followers","Followers")}</div>')),
    ("fans/followers","/fans/followers",{},page(f'<div class="page">{link("/fans/subscribers","Subscribers")}<button class="invite">Messages</button></div>')),
    ("settings/profile","/settings/profile",{},page(f'<div class="page"><p>Settings</p><label><input type="checkbox"> Email me</label>{link("/profile","Home")}</div>')),
    ("notifications","/notifications",{"optional":True},None),
]
OPENERS={
    "home/state-main-menu":{"click":["app-header .user-avatar-wrapper"],"settled":".user-menu.active","reset":"key:Escape","gone":".user-menu.active"},
    "home/state-media-cloud":{"click":["app-header .user-avatar-wrapper","app-menu-model button.cloud"],"settled":".file-actions","reset":"mat-dialog-container button.close-modal","gone":".file-actions"},
    "home/state-photos":{"click":[".profile-tabs button:nth-child(2)"],"settled":".photos-grid","reset":"nav","gone":".photos-grid"},
    "messages/thread/state-emoji-picker":{"click":[".emoji-btn"],"settled":".emoji-picker","reset":"key:Escape","gone":".emoji-picker"},
}

LINKS=[{"pages":["fans/followers"],"sel":"button.invite","to":"messages"}]

def plan_row(key, url, more):
    parent=key.rsplit("/",1)[0]
    return {"id":key, "url":url, **({"kind":"state","parent":parent} if key.rsplit("/",1)[-1].startswith("state-") else {"kind":"page"}), **more}

def derive(dst):
    shutil.rmtree(dst, ignore_errors=True)
    def put(rel, data):
        f=dst/rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(data); return rel
    plan=[plan_row(*row[:3]) for row in ROWS]; entries=[]
    for row, (key, url, more, html) in zip(plan, ROWS):
        if html is None: continue
        at=SITE+url.replace("{slug}", FAN["username"]); file=put(f"pages/{key}.html", html)
        entries.append({"id":key,"kind":row["kind"],"url":at,"final_url":at,"bundle_hash":HASH,"theme":more.get("variant","light"),"session":"s1","file":file,"sha256":{"file":hashlib.sha256(html.encode()).hexdigest()}})
    css=f"{SITE}/styles-AAAA1111.css"
    put("manifest.json", json.dumps({"audit":{"passed":True,"sessions":[{"id":"s1","verdict":"pass"}]},"bundle_hash":HASH,"theme":"light","complete":True,"identities":[CREATOR,FAN],"identity_conflicts":0,
        "entries":entries,"skipped":[],"not_in_plan":[],"assets":[{"url":css,"file":put("static/www.loyalfans.com/styles-AAAA1111.css", CSS)}],"asset_gaps":[],"missing":[]}))
    put("sessions/s1/http.jsonl", json.dumps({"url":f"{SITE}/api/v2/x","method":"GET","headers":{},"body":json.dumps({"data":{"list":[{"slug":FAN["username"],"display_name":FAN["displayName"],"uid":FAN["accountId"]}]}})})+"\n")
    for name, data in (("plan",plan),("openers",OPENERS),("links",LINKS),("ui-text",UI_TEXT),("supplied",SUPPLIED)): put(f"{name}.json", json.dumps(data))
    return dst

if __name__=="__main__":
    print("derived", derive(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else REPO/".scratch/loyalfans-mirror-check/fixture-capture"))
