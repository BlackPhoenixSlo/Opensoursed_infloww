#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "service" / "cell_scope.json"
FEATURES = ROOT / "service" / "cell_features.json"
PAGE = ROOT / "docs" / "cell-mode" / "release-1-features.md"
SEND_KINDS = ROOT / "service" / "tests" / "test_send_ops_kill.golden.json"

APP_CALLS = ROOT / "app" / "lib" / "relayCallSites.ledger.json"
UNROUTED = "Agency calls without a front-door route"
UNROUTED_OFF = "Some agency tools require a front-door route before they can work in cell mode."

STATES = ("off", "partial", "works")
MEMBERS = ("routes", "jobs", "send_kinds")
FEATURE_KEYS = {"state", "why", *MEMBERS}
DOC_KEYS = {"schema", "scope_sha256", "signed", "features"}

ANCHORLESS: dict[str, str] = {}

ROOT_PATHS = ("/livez", "/readyz", "/health", "/")
CROSS = "Reads several Creators at once. A down Cell's Creators show as \"Cell down\" with a retry."
DOWN_CELL_GREY = {
    "GET /admin/accounts": "app/components/setup/AccountsTable.cells.test.tsx",
    "GET /admin/chats/recent": "app/components/chat/FanList.cells.test.tsx",
    "GET /admin/screens/inbox": "app/components/chat/FanList.cells.test.tsx",
    "GET /admin/proxies": "app/components/setup/ProxiesTable.cells.test.tsx",
}
CROSS_READS = "Reads across every Creator"
KEPT_CROSS_READS = {"GET /admin/accounts", "GET /admin/chats/recent", "GET /admin/screens/inbox"}

RULES: list[tuple[str, str | None, str, list[str], list[str], list[str]]] = [
    (UNROUTED, None, "Every agency call in the app has a front-door route.", [], [], []),
    ("Public tracking links (/t/...)", None,
     "A fan's tap goes through the Control cell to the Creator's Cell, which counts the click. Each link address is "
     "unique across the agency. If that Cell is down the fan sees a try-again page.",
     ["/t", "/fleet/public-keys"], ["tracking-click-classify", "public-link-backfill"], []),
    ("Shared stats links (/share/...)", None,
     "Shared links open through the Control cell from the Creator's Cell. If that Cell is down the page says try "
     "again.",
     ["/share", "/admin/link-shares"], [], []),
    ("Bio pages (link-in-bio sites)", "partial",
     "Bio sites load from the Control cell at the app's /p address, and edits land there. Vault photos come from the "
     "Creator's Cell. A bio site's own web address (custom domain) does not load yet.",
     ["/admin/bio-pages", "/fleet/vault-stills"], [], []),
    (CROSS_READS, None,
     "Reads every Cell at once. A Cell that is down or errors leaves its part out, flagged partial. "
     "Roster counts keep a failed Cell's last known counts. Exports still download, marked partial in the file name "
     "and the first row. "
     "Long lists page across Cells and offer Retry. When a Creator moves between Cells, the sales and paid-message "
     "lists go on from the last row shown; the tips list starts again at page 1. "
     "A Cell that gains or loses a Creator reads back from the start for up to 5 pages, then is marked failed. "
     "A change in which Creators you may see starts the list again at page 1. In a long list a failed Cell stays marked until Retry. "
     "Chatting stats take clocked hours and rates per clocked hour from Control. If Control fails they show \"—\"; "
     "if a Cell fails, the rates are marked partial. "
     "The Fan Drawer's Spending Power and Chargeback Risk add up every Cell; a failed Cell keeps this Cell's numbers, "
     "flagged partial.",
     ["GET /admin/rev/live", "GET /admin/accounts/roster-counts", "POST /admin/stats/xlsx"], [], []),
    ("Auto clock-out", None,
     "Control clocks out an idle chatter from every Cell's activity: each Cell reports its chatters' last "
     "activity on its agency-copy poll. While a Cell has not reported, nobody is clocked out past its last report.",
     [], [], []),
    ("S4S requests between Creators", "partial",
     "Requests, blocks and the schedule live on the Control cell; each Creator's Cell posts its own side once. "
     "Swaps between Creators on different Cells carry media too: at post time the poster's Cell streams the "
     "partner's media from the partner's Cell through the Control cell, after the partner's Cell rechecks its "
     "opt-in. If the Control cell or the partner's Cell is down during that fetch, the slot fails for good. Both "
     "Creators must be placed on a Cell: a request with media is refused (409) while either is not. Discovery and "
     "request previews come from each Creator's own Cell, and a finished slot "
     "shows Completed once its removal time passes.",
     ["/admin/s4s/requests", "/admin/s4s/discover", "/admin/s4s/blocks", "/admin/s4s/slots", "/admin/s4s/schedule",
      "/fleet/s4s"],
     ["automation:s4s_check", "s4s-sync"], []),
    ("Auto-reply", None, "Automatic replies work; each reply keys on the fan's message, so a crash never sends it twice.",
     ["/admin/autoreply-config"], ["automation:autoreply"], ["autoreply"]),
    ("Welcome-for-info message", None,
     "Works as today. Each bubble keys its send on the fan's message it answers, so a crash never sends it twice.",
     ["GET /admin/welcome-chatter/rules", "POST /admin/welcome-chatter/test/turn"], ["automation:welcome_chatter_for_info"],
     ["welcome_chatter", "welcome_closing_ppv"]),
    ("Follow-ups", None,
     "Works as today. Each follow-up keys its send on the fan, cycle and step, so a crash never sends it twice.",
     [], ["automation:send_followup"], ["followup"]),
    ("Send vault media to a fan (upload)", None,
     "Works as today. Uploads linked to a fan use a send id for the message, and temporary feed-post uploads use a send id for the carrier post.",
     ["/api/of/v2/vault/upload"], ["vault-sweep"], ["vault_send", "vault_carrier"]),
    ("Online nudge", None, "Nudges when a fan comes online work; each keys on its queued job, so a crash never sends one twice. "
     "Bulk config edits name several Creators: a down Cell's Creators are marked missing.",
     ["/admin/nudge-config"], ["automation:nudge_online", "automation:nudge_online_fire"], ["nudge"]),
    ("Purchase follow-up", None, "Thank-yous after a purchase work; each keys on the purchases it covers, so a crash never sends it twice.",
     ["/admin/purchase-followup-config"], ["automation:purchase_followup"], ["purchase_followup"]),
    ("Bulk login queue", "off", "Pasting many logins at once is off: the list names new Creators, who have no Cell yet "
     "(ticket 141).", ["/admin/login/remote/queue"], [], []),
    ("Remote login", "partial", "Logging in again a Creator already in the roster works. Logging in a new Creator is "
     "refused until ticket 141.", ["/admin/login/remote"], [], []),
    ("Fanvue Creator link", None, "Consent starts on the Creator's Cell or on intake for a new Creator. "
     "The callback and status return to the initiating Cell.", ["/admin/fanvue"], [], []),
    ("Fanvue webhook", None, "Control verifies and routes Fanvue webhooks to the Creator's Cell. Replay runs there.",
     ["/webhooks/fanvue"], ["fanvue-webhook-replay"], []),
    ("Translate", None, "Translating a message works; each Cell keeps its own translation cache.", ["/admin/translate"],
     [], []),
    ("Leak tracker", None,
     "Runs on the Control cell. It asks each Creator's Cell for the OnlyFans handle and whether the Creator is "
     "deactivated; while a Cell is down its Creators are not auto-tracked and their watches wait for the next sync.",
     ["/admin/leaks", "/fleet/leak-watches", "/fleet/leak-creators"], ["leak-watch-sync", "leak-watch-tombstones"],
     []),
    ("Copy or import saved replies", None,
     "A copy reads the source replies from their Creator's Cell and writes them on each target Creator's Cell; "
     "if a Cell is down, its Creators are listed as not copied. Import from a file runs on the Creator's Cell.",
     ["/admin/saved-replies/copy", "/admin/saved-replies/import", "GET /admin/saved-replies/import-template"], [], []),
    ("Small tools", None,
     "Full AI content prep, standard vault folders and vault cache reset run on the Creator's Cell.",
     ["/admin/full-ai/prepare-content", "/admin/vault-ai/standard-folders",
      "POST /admin/vault/cache/invalidate"], [], []),
    ("API docs pages", None, "Control serves the relay's /docs pages; data Cells keep them off.",
     ["/docs", "/redoc", "/openapi.json"], [], []),
    ("Creator list (roster)", None, CROSS, ["GET /admin/accounts"], [], []),
    ("All inbox", None, CROSS,
     ["GET /admin/screens/inbox", "GET /admin/chats/recent", "/admin/view-lease"], [], []),
    ("Split inbox", None, "Group edits save on each Creator's Cell; if a Cell is down, its Creators are listed as "
     "not saved. A new default is saved on Control and reaches every Cell with the next agency copy.",
     ["/admin/split-inbox"], [], []),
    ("Payroll and shift records", "partial",
     "Records, timesheets, and Recorded earnings include available Cell sales and flag earnings when a Cell is delayed. "
     "Shift history shows Cells with unavailable or delayed sales health. "
     "Moving sales to another Employee first checks each sale is unchanged. The result names each Creator: moved, "
     "already there, changed since (refresh), or unconfirmed (Retry is safe).",
     ["/admin/shifts/records", "/admin/shifts/timesheet", "POST /admin/stats/shift-sales", "/admin/ingest/transactions/attribute",
      "/admin/ingest/transactions/{tx_id}/attribute"], [], []),
    ("Feed posts and stories", None,
     "Works per Creator, as today. Posts and stories each go out once with a send id.",
     ["/api/of/v2/posts", "/api/of/v2/stories", "/api/of/v2/queue/posts", "/api/of/v2/users/settings/story"],
     ["automation:auto_posts", "automation:auto_stories"], ["feed_post", "story", "manual_post", "manual_story"]),
    ("S4S profiles and promo posts", None,
     "Profiles work. Promo posts go out once with a send id after the Control cell hands the slot to the Cell.",
     ["/admin/s4s"], ["automation:s4s_post"], []),
    ("Sign-in and security", None, "Works as today.",
     ["/auth", "/chatter/login", "/chatter/logout", "/chatter/register", "/chatter/invite", "/.well-known"], [], []),
    ("Team and access", None,
     "Access edits can name several Creators: a down Cell's Creators are marked missing.",
     ["/admin/employees", "/admin/employee-groups", "/admin/chatters", "/admin/users", "/admin/impersonate",
      "/chatter/me", "/admin/audit", "GET /fleet/agency-copy"], ["agency-copy-poll", "control-grant-gen", "grant-age-watch"], []),
    ("Shifts and clock-in", None, "Works as today.",
     ["/admin/shifts", "POST /fleet/creator-names"], ["clock-in-missed", "creator-names-to-control"], []),
    ("Agency settings and alerts", None, "Works as today.",
     ["/admin/settings", "/admin/sensitive-words", "/admin/agency-notifications", "/push", "/admin/owner-tokens",
      "/admin/mcp", "/admin/my-llm-keys", "/admin/ai-key-status", "POST /fleet/notices", "POST /fleet/push/prune"],
     ["push-send", "bell-notices-to-control"], []),
    ("Proxies", "partial", "The list reads every Cell; a down Cell's Creators show as \"Cell down\". "
     "Add proxies through a Creator to choose its Cell. Existing proxy rows test and delete on the Cell where they are stored.",
     ["/admin/proxies", "/admin/proxy-pool", "POST /fleet/proxy-bindings"],
     ["proxy-binding-inventory", "proxy-external-poll", "proxy-health-probe", "proxy-rebalance"], []),
    ("Connect a Creator (sessions)", "partial",
     "OnlyFans, Fansly and Privacy require a bound proxy. Fanvue may use one. "
     "Fansly and Privacy use their bound proxies for session import and provider traffic in Cells. "
     "After a Relay crash between binding the proxy and saving the session, the next start keeps the proxy if the "
     "session was saved and frees it if not.",
     ["/admin/session", "/admin/reload-session", "/admin/accounts", "/api/of/v2/sessions", "/api/of/live-window",
      "POST /fleet/reservations", "POST /api/cell/reservations/handoff", "POST /fleet/accounts/left"],
     ["pump-supervisor", "reservation-activation-retry", "account-purge-resume", "creator-leave-resend"], []),
    ("Chat with a fan", None, "Works per Creator, as today.",
     ["/api/of/v2/chats", "/api/of/v2/messages/{message_id}", "/admin/messages/{account_id}", "/admin/screens/chat",
      "/admin/fans", "/api/of/v2/giphy", "/api/of/v2/labels", "/api/of/v2/automation-restrict",
      "/admin/unconfirmed-sends", "/admin/copilot", "/api/of/v2/upload", "GET /img", "/admin/fan-replies",
      "/admin/auto-mute"],
     ["automation:auto_mute_never_buyers", "auto-mute-cadence"], ["composer", "composer_shim", "restrict_ack",
                                                                  "native_schedule"]),
    ("Mass messages", "partial",
     "OnlyFans works everywhere. Fansly, Fanvue and Privacy mass works only in the new Cells; the old ones still "
     "refuse it. In Cells, Fansly mass messages (send, schedule, premade and the runners) work per Creator through the "
     "send-ledger claim, like OnlyFans; a send needs an op id there, and a scheduled cancel takes no claim but "
     "checks the send permit. Fanvue sends only immediate broadcasts, each to a one-fan list whose fan has a "
     "Live-check grant; scheduling and cancel are a Fanvue platform limit and premade mass is not on its allowlist. "
     "Privacy sends through the same claim, five mass sends per Creator per UTC day counted in the Cell's own "
     "database; a send refused by the quota can retry the next UTC day. The quota row moves with the Creator on carve or move.",
     ["/api/of/v2/messages", "/admin/mass-messages", "/admin/mass-composer-settings", "/admin/mass-exclude", "/admin/do-not-mass",
      "/admin/messages/detect-mass", "/admin/paid-messages"],
     ["automation:send_mass_message", "automation:mass_premade", "automation:unsend_messages"],
     ["manual_mass_send", "manual_mass_schedule", "mass_job", "mass_premade"]),
    ("Scheduled sends", None, "Works per Creator, as today.",
     ["/api/of/v2/scheduled-sends", "/api/of/v2/schedules"], ["automation:scheduled_send"],
     ["scheduled_send", "publish_now"]),
    ("Priority mass", None, "Works per Creator, as today.", ["/admin/priority-mass"],
     ["automation:priority_mass"], ["priority_mass"]),
    ("Funnels", None, "Works per Creator, as today.", ["/admin/funnels"], ["automation:reply_mass_funnel"], ["funnel"]),
    ("Lifecycle messages", None, "Works per Creator, as today.", ["/admin/lifecycle-message-config"],
     ["automation:expiry_message", "automation:expired_message", "automation:resubscribe_message",
      "automation:birthday_message"], ["lifecycle", "lifecycle_initial"]),
    ("Welcome message", None, "Works per Creator, as today.", [], ["automation:send_welcome"], ["send_welcome"]),
    ("Full AI", None, "Works per Creator, as today.", ["/admin/full-ai", "/admin/clara"],
     ["automation:full_ai_chat", "full-ai-catchup-boot"], ["full_ai_live", "full_ai_ppv"]),
    ("Automation rules", None, "Works per Creator, as today.",
     ["/admin/automation-rules", "/admin/automation", "/admin/system/automations", "/admin/system/runs",
      "POST /admin/cell-holds/release", "/admin/cell/restore-gap"],
     ["automation-exec", "automation:apply_profiles", "automation:gen_info", "automation:process_old_fans",
      "automation:scrape_chats", "automation:scrape_fan"], []),
    ("Smart lists and OF lists", None, "Works per Creator, as today.", ["/admin/smart-lists", "/api/of/v2/lists"],
     ["automation:smart_list_sync"], []),
    ("Saved replies", None, "Works per Creator, as today.", ["/admin/saved-replies"], [], []),
    ("Vault library", None, "Works per Creator, as today.", ["/admin/vault-ai", "/admin/vault", "/api/of/v2/vault"],
     ["vault-collect"], []),
    ("Customs", None, "Works per Creator, as today.", ["/admin/customs"], ["automation:customs_watch"], []),
    ("Auto-follow", None, "Works per Creator, as today.", ["/admin/auto-follow"], ["automation:auto_follow"], []),
    ("Promotions and trials", None, "Works per Creator, as today.",
     ["/admin/promotions", "/api/of/v2/promotions", "/admin/trial-links", "/api/of/v2/trials"],
     ["automation:promo_reactivate"], []),
    ("Tracking link stats", None, "Stats per Creator work; only the public link itself is off (see above).",
     ["/admin/tracking-links", "/admin/of-tracking-links", "/admin/link-meta", "/admin/link-metrics",
      "/admin/promo-list", "/api/of/v2/campaigns"], ["link-figures-prewarm"], []),
    ("Stats and reports per Creator", None, "Works per Creator, as today.",
     ["/admin/stats", "/admin/reports", "/admin/left-creators", "/admin/backup", "/admin/tips-list", "/admin/top-tippers", "/api/of/v2/payouts",
      "/api/of/v2/earnings", "/api/of/v2/payments", "/api/of/v2/streaks", "/api/of/v2/fans-activity",
      "/api/of/v2/init", "/api/of/v2/users/me/stats", "/api/of/v2/users/me/profile/stats", "/api/of/v2/insights"],
     ["of-stats-daily", "model-card-refresh", "of-new-subs"], []),
    ("Sales ingest", None, "Works per Creator, as today.", ["/admin/ingest", "/admin/roster"],
     ["tx-ingest-supervisor", "tx-ingest-fast-poll"], []),
    ("Creator settings", None, "Works per Creator, as today.",
     ["/admin/account-config", "/admin/style-config", "/admin/of-consent", "/admin/ofm-writes", "/api/of/ofm-writes"],
     [], []),
    ("AI assistant", None, "Works per Creator, as today.", ["/admin/assistant", "/admin/ultra"], [], []),
    ("Support chat", None, "The Support tab talks to the central hub; the hub runs on its own Relay.",
     ["/admin/support", "/support"], [], []),
    ("OF profile, fans and streams", None, "Works per Creator, as today.",
     ["/api/of/v2/users", "/api/of/v2/subscriptions", "/api/of/v2/subscribers", "/api/of/v2/guests",
      "/api/of/v2/countries", "/api/of/v2/release-forms", "/api/of/v2/streams"], ["online-ids-warm"], []),
    ("Live updates", None, "Each Cell streams its own updates; the app listens to every Cell it needs.",
     ["/events"], ["badge-reads", "chat-sweep-cadence", "shared-refresher", "boot-warm", "persist-worker", "owe-verify"], []),
    ("Relay health and housekeeping", None,
     "Per-Relay tools. Perf beacons are stored on the Control Cell in cell mode.",
     ["/lanes-panel", "/database", "/admin/perflog", "/admin/errors", "/admin/coalesce",
      "/admin/events", "/admin/_debug", "/admin/priority-lanes", "/admin/storyboard", "/admin/img-cache",
      "/admin/streams", "/admin/system", "/admin/secrets", "/admin/automation-kinds", "/img", "GET /api/cell/hold",
      "GET /fleet/system-diagnostics",
      *ROOT_PATHS],
     ["runtime-switches-load", "send-ops-sibling-recover", "storyboard-evictor", "img-cache-evictor", "perflog-evictor",
      "payload-size-cap", "audit-retention-evictor", "sqlite-optimize", "of-learned-words", "wal-trim",
      "relay-cache-stats"], []),
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def table_sha256(doc: dict) -> str:
    feats = {n: doc["features"][n] for n in sorted(doc["features"])}
    return hashlib.sha256(json.dumps(feats, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def route_matches(spec: str, key: str) -> bool:
    if " " in spec:
        return key == spec
    path = key.partition(" ")[2]
    return path == spec or (spec != "/" and path.startswith(spec + "/"))


def member_state(kind: str, name: str, scope: dict) -> str:
    if kind == "routes":
        s = scope["routes"][name]["scope"]
        return "partial" if s == "fanin" and name not in DOWN_CELL_GREY else {"closed": "off"}.get(s, "works")
    if kind == "send_kinds":
        return "off" if name in ANCHORLESS else "works"
    return "works"


def universe(scope: dict, kinds: list[str]) -> dict[str, list[str]]:
    return {"routes": sorted(scope["routes"]), "jobs": sorted(scope["jobs"]), "send_kinds": sorted(kinds)}


def worst(feature: dict, scope: dict) -> tuple[str, str | None]:
    low, who = "works", None
    for kind in MEMBERS:
        for name in feature.get(kind, []):
            if kind == "routes" and name not in scope["routes"] or kind == "jobs" and name not in scope["jobs"]:
                continue
            s = member_state(kind, name, scope)
            if STATES.index(s) < STATES.index(low):
                low, who = s, f"{kind[:-1]} {name}"
    return low, who


def _rule_for(kind: str, name: str, scope: dict) -> str | None:
    if (kind == "routes" and name.startswith("GET ") and name not in KEPT_CROSS_READS
            and scope["routes"][name]["scope"] == "fanin"):
        return CROSS_READS
    for fname, _, _, routes, jobs, sends in RULES:
        if kind == "routes" and any(route_matches(s, name) for s in routes):
            return fname
        if kind == "jobs" and name in jobs or kind == "send_kinds" and name in sends:
            return fname
    return None


def ledger_calls() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {UNROUTED: []}
    for k, e in json.loads(APP_CALLS.read_text()).items():
        if e.get("state") == "off":
            out[UNROUTED].append(k)
        elif e.get("class") == "feature":
            out.setdefault(e["feature"], []).append(k)
    return {n: sorted(c) for n, c in out.items()}


def draft(scope: dict, kinds: list[str], old: dict | None) -> tuple[dict, list[str]]:
    old_f = (old or {}).get("features", {})
    rules = {r[0]: r for r in RULES}
    features: dict[str, dict] = {}
    for name in [*rules, *[n for n in old_f if n not in rules]]:
        state, why = (rules[name][1], rules[name][2]) if name in rules else (old_f[name]["state"], old_f[name]["why"])
        features[name] = {"state": state, "why": why, "routes": [], "jobs": [], "send_kinds": []}
    for n, calls in ledger_calls().items():
        features[n]["calls"] = calls
    placed = {(k, m): n for n, f in old_f.items() for k in MEMBERS for m in f.get(k, [])}
    unplaced = []
    for kind, names in universe(scope, kinds).items():
        for m in names:
            home = placed.get((kind, m)) or _rule_for(kind, m, scope)
            if home is None:
                unplaced.append(f"{kind[:-1]} {m}")
                continue
            features[home][kind].append(m)
    for f in features.values():
        low, _ = worst(f, scope)
        if f["state"] is None or STATES.index(f["state"]) > STATES.index(low):
            f["state"] = low
    if features[UNROUTED]["calls"]:
        features[UNROUTED].update(state="off", why=UNROUTED_OFF)
    doc = {"schema": 1, "scope_sha256": sha256(SCOPE), "signed": None, "features": features}
    signed = (old or {}).get("signed")
    if isinstance(signed, dict) and signed.get("sha256") == table_sha256(doc):
        doc["signed"] = signed
    return doc, unplaced


def check(doc: dict, scope: dict, scope_sha: str, kinds: list[str], page: str | None) -> list[str]:
    out = []
    if set(doc) != DOC_KEYS or doc.get("schema") != 1:
        out.append(f"invalid: top-level keys {sorted(doc)} (want {sorted(DOC_KEYS)}, schema 1)")
    if doc.get("scope_sha256") != scope_sha:
        out.append("stale: scope_sha256 does not match service/cell_scope.json (rerun --features)")
    signed = doc.get("signed")
    if signed is not None and (not isinstance(signed, dict) or set(signed) != {"by", "at", "sha256"}):
        out.append("invalid: signed must be null or {by, at, sha256}")
    elif signed is not None and signed["sha256"] != table_sha256(doc):
        out.append("stale: signed sha256 does not match the table (the owner signed a different table)")
    for fname, _, _, specs, _, _ in RULES:
        out += [f"unused: rule {fname!r} route {s!r} matches no route" for s in specs
                if not any(route_matches(s, k) for k in scope["routes"])]
    feats = doc.get("features", {})
    homes: dict[tuple[str, str], list[str]] = {}
    for name, f in feats.items():
        if not FEATURE_KEYS <= set(f) <= FEATURE_KEYS | {"calls"}:
            out.append(f"invalid: feature {name!r} keys {sorted(f)}")
            continue
        if f["state"] not in STATES:
            out.append(f"invalid: feature {name!r} state {f['state']!r}")
        if not str(f["why"]).strip():
            out.append(f"invalid: feature {name!r} has no why")
        for kind in MEMBERS:
            for m in f[kind]:
                homes.setdefault((kind, m), []).append(name)
        low, who = worst(f, scope)
        if f["state"] in STATES and STATES.index(f["state"]) > STATES.index(low):
            out.append(f"better than worst member: {name!r} says {f['state']}, {who} is {low}")
        if f.get("calls") and f["state"] == "works":
            out.append(f"works with unrouted calls: {name!r} lists {len(f['calls'])} app call site(s)")
    calls = ledger_calls()
    for name in sorted(set(calls) | {n for n, f in feats.items() if "calls" in f}):
        if name not in feats:
            out.append(f"missing: ledger feature {name!r} is not in the table")
        elif feats[name].get("calls") != calls.get(name):
            out.append(f"stale: {name!r} calls differ from app/lib/relayCallSites.ledger.json (rerun --features)")
    want = universe(scope, kinds)
    for kind, names in want.items():
        for m in names:
            got = homes.get((kind, m), [])
            if not got:
                out.append(f"missing: {kind[:-1]} {m} is in no feature")
            elif len(got) > 1:
                out.append(f"duplicate: {kind[:-1]} {m} is in {', '.join(map(repr, got))}")
    out += [f"stale: {k[:-1]} {m} in {h[0]!r} is gone" for (k, m), h in sorted(homes.items()) if m not in want[k]]
    if page is not None and page != render(doc):
        out.append(f"stale: {PAGE.relative_to(ROOT)} differs from the table (rerun --features)")
    return out


def render(doc: dict) -> str:
    feats = doc["features"]
    by = {s: [(n, f) for n, f in feats.items() if f["state"] == s] for s in STATES}
    signed = doc.get("signed")
    status = (f"Signed by {signed['by']} on {signed['at']}." if signed else "Draft. Not signed yet.")
    lines = [
        "# Release 1: what works, what is off",
        "",
        status,
        "",
        "Release 1 splits the agency's Creators across several Relays (Cells).",
        "OnlyFans, Fansly, Fanvue and Privacy run in Cells.",
        "",
        "Measured in the [10b container drill](../../deploy/fleet/tests/platforms-in-containers.sh) on founder on "
        "2026-12-14 at `e704067e83` (exit 0). All 27 checks passed with zero guarded off-host attempts and zero double sends. "
        "The drill covered connection, inbox, fixture DMs and replay after carve, move, restore and simulated failover.",
        "The replay probe boots a sibling Relay using the destination's DB, sessions, proxy registry and placement. "
        "The destination's Compose `.env` and `override.yml` are outside the replay check.",
        "",
        "Most of the app works as today.",
        f"{len(by['off'])} parts are switched off and {len(by['partial'])} work with a gap.",
        "",
        f"## Switched off ({len(by['off'])})",
        "",
    ]
    for state, head in (("off", None), ("partial", f"## Works with a gap ({len(by['partial'])})")):
        if head:
            lines += [head, ""]
        for n, f in by[state]:
            lines += [f"**{n}**", f["why"], ""]
            if f.get("calls"):
                n_calls = len(f["calls"])
                lines += [f"{n_calls} app call site{'s' if n_calls != 1 else ''} wait{'' if n_calls != 1 else 's'} on this.", ""]
    lines += [f"## Works as today ({len(by['works'])})", ""]
    lines += [f"- {n}" for n, _ in by["works"]]
    lines += [
        "",
        "## To sign",
        "",
        'Say "yes, Release 1 features signed" in the build chat.',
        "We record your name, the date and the table's fingerprint",
        f"(short form: `{table_sha256(doc)[:16]}`).",
        "Any change to the table needs a new yes.",
        "",
        "## What is in each part",
        "",
        "Generated from `service/cell_features.json` by",
        "`scripts/cell_scope_scan.py --features`. Do not edit by hand.",
        "",
    ]
    for s in STATES:
        for n, f in by[s]:
            count = ", ".join(f"{len(f[k])} {k.replace('_', ' ')[:-1 if len(f[k]) == 1 else None]}"
                              for k in MEMBERS if f[k]) or "no members"
            lines += [f"<details><summary>{n} ({s}; {count})</summary>", ""]
            lines += [f"- `{m}`" for k in MEMBERS for m in f[k]]
            lines += ["", "</details>", ""]
    return "\n".join(lines).rstrip() + "\n"


def dump(doc: dict) -> str:
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    feats = ",\n".join(f" {one(n)}:{one(f)}" for n, f in doc["features"].items())
    return (f'{{"schema":{doc["schema"]},"scope_sha256":{one(doc["scope_sha256"])},"signed":{one(doc["signed"])},\n'
            f'"features":{{\n{feats}\n}}}}\n')


def load() -> tuple[dict, list[str]]:
    return json.loads(SCOPE.read_text()), sorted(json.loads(SEND_KINDS.read_text()))


def main(check_only: bool, fresh: bool = False) -> int:
    scope, kinds = load()
    old = json.loads(FEATURES.read_text()) if FEATURES.exists() else None
    if fresh and old:
        old = {"signed": old.get("signed")}
    if check_only:
        problems = check(old or {}, scope, sha256(SCOPE), kinds, PAGE.read_text() if PAGE.exists() else "")
        for p in problems:
            print(p)
        print(f"cell features: {len((old or {}).get('features', {}))} features; {len(problems)} problem(s)")
        return 1 if problems else 0
    doc, unplaced = draft(scope, kinds, old)
    for u in unplaced:
        print(f"no rule: {u} (add it to RULES in scripts/cell_features.py)")
    FEATURES.write_text(dump(doc))
    PAGE.parent.mkdir(parents=True, exist_ok=True)
    PAGE.write_text(render(doc))
    counts = {s: sum(f["state"] == s for f in doc["features"].values()) for s in STATES}
    print(f"wrote {FEATURES.relative_to(ROOT)} + {PAGE.relative_to(ROOT)}: {counts}; {len(unplaced)} unplaced")
    return 1 if unplaced else 0
