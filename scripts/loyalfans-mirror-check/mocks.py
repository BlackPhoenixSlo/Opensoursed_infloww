import importlib.util, json, os, subprocess, sys
from functools import lru_cache
from urllib.parse import urlsplit

os.environ.setdefault("PORT","3093")
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
SHARED=os.path.join(REPO,"scripts/privacy-mirror-check")
def shared(name):
    spec=importlib.util.spec_from_file_location(f"privacy_{name}", os.path.join(SHARED,f"{name}.py"))
    mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)
    return mod

M="/loyalfans-manager"
def href_of(key): return f"{M}/{key}"
def key_of(path): return path.removeprefix(f"{M}/")
def listing(*args):
    return json.loads(subprocess.run(["node","--no-warnings",os.path.join(HERE,"pages.mjs"),*args],capture_output=True,text=True,check=True).stdout)
def mirror_pages(empty=False): return listing(*(["--empty-table"] if empty else []))["pages"]

UNCAPTURED="planted-uncaptured"
NOT_YET="This page is not in LoyalFans Manager yet."
NOT_YET_STATES=("home/state-loading","fans/list/state-empty")
def not_yet(args):
    given=dict(zip(args, args[1:])).get("--plan", os.path.join(REPO,"fansly/capture/mirror_plan.loyalfans.json"))
    also=[*NOT_YET_STATES, *([UNCAPTURED] if "--plant-uncaptured" in args else [])]
    got=listing("--plan",given,"--also",",".join(also))
    return [tuple(row) for row in got["notYet"]], [*got["reasons"], *([NOT_YET] if "--plant-reason" in args else [])]

DEEP_LINK_ONLY={"home/state-dark":"a dark variant is a second copy of home; no control on the site leads to it"}
_DARK="the page in dark; the app's own theme switch shows it"
_PHONE="the page at phone width; a phone shows it by itself"
_EMPTY="the page for an account with nothing in it; no control leads to it"
DEEP_LINK_ONLY_REAL={
    **dict.fromkeys(("home/state-dark","messages/state-dark","messages/thread/state-dark"), _DARK),
    **dict.fromkeys(("home/state-phone-menu","messages/state-phone","schedule/state-phone","settings/profile/state-phone"), _PHONE),
    **dict.fromkeys(("fans/state-empty","subscription-discounts/state-empty","settings/earnings/statements/state-empty"), _EMPTY),
    "messages/thread/state-info-sidebar":"the thread is captured with this sidebar already open, so no button is left to open it",
    "settings/profile/state-change-cover":"the cover button opens a small menu that was not captured; it goes to the menu's first choice, change photo",
}
def deep_links(args):
    if "--plant-unlisted" in args: return {}
    if "--plant-stale-listed" in args: return {**DEEP_LINK_ONLY, "home/state-photos":"planted"}
    return DEEP_LINK_ONLY_REAL if "--real-tree" in args else DEEP_LINK_ONLY

_TOP_BAR="its button is in LoyalFans' own top bar, which the app hides"
HIDDEN_OPENERS_REAL={
    "home/state-messages-menu":_TOP_BAR, "home/state-notifications-menu":_TOP_BAR,
    "settings/messages/messages-automation/state-preview":"the Preview button and its close are phone only; on a desktop the preview is beside the form",
}
ONE_WAY_REAL=("settings/messages/messages-automation/state-preview",)
def hidden_openers(args): return (HIDDEN_OPENERS_REAL, ONE_WAY_REAL) if "--real-tree" in args else ({}, ())

@lru_cache
def known(): return {M, *(at(k) for k in mirror_pages() for at in (href_of, base.frame_src))}
def private(value):
    if "--real-tree" not in sys.argv: return value
    try: u=urlsplit(value); host=f"{u.scheme}://{u.hostname}{f':{u.port}' if u.port else ''}" if u.hostname else ""
    except ValueError: return "[held back]"
    if u.netloc in ("", base.HOST) and u.path in known(): return host+u.path
    return f"{host}/..." if host else "[held back]"
def kinds_args(opt): return ["--supplied",opt("--supplied")]
def shut_backdrops(wires, shut):
    drops=[i for i,(cls,_) in enumerate(wires) if cls=="oi-state-backdrop"]
    return [f"{i} -> {wires[i][1]} is {shut[i]}" for i in drops if i in shut and (i==drops[-1] or shut[i]!="covered")]

base=shared("mocks")
vars(base).update(HERE=HERE, M=M, MIRROR="/loyalfans-mirror/", FLAG="loyalfans_manager", SCRATCH=".scratch/loyalfans-mirror-check", HOME_KEY="home",
    PLATFORM_LABEL="LoyalFans", NO_CREATOR_HINT="No LoyalFans creator linked yet", OVERLAY="mat-dialog-container, [role=dialog]",
    RENDER_ARGS="--supplied <names.json> [--plan <mirror_plan.json>] [--real-tree] [--plant-uncaptured] [--plant-reason] [--plant-unlisted] [--plant-stale-listed]",
    DARK_KEYS=("home","messages/thread","settings/profile"),
    DARK_FRAME="() => { const h = document.documentElement; return h.getAttribute('data-theme') === 'dark' && h.classList.contains('dark') && !!document.body?.classList.contains('darkMode'); }",
    DARK_FRAME_EARLY="() => document.documentElement.getAttribute('data-theme') === 'dark'",
    href_of=href_of, key_of=key_of, mirror_pages=mirror_pages, NOT_YET=NOT_YET, not_yet=not_yet, deep_links=deep_links, hidden_openers=hidden_openers, private=private, kinds_args=kinds_args, shut_backdrops=shut_backdrops)
globals().update({k: v for k, v in vars(base).items() if not k.startswith("__")})
