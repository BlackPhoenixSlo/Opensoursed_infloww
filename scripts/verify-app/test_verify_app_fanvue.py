from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SHOTS = ROOT / "scripts/demo-shots"
for p in (str(SHOTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

for k, v in (("DEMO_SHOTS_ROOT", str(ROOT)), ("DEMO_SHOTS_TMP", str(ROOT / ".scratch/demo-shots-test")),
             ("DEMO_SHOTS_APP", "http://127.0.0.1:1"), ("DEMO_SHOTS_RELAY", "http://127.0.0.1:2")):
    os.environ.setdefault(k, v)

import capture  # noqa: E402
import dataset  # noqa: E402
import fanvue_creator as fv  # noqa: E402
from fixtures import Fixtures, scoped_account  # noqa: E402
from seed import _accounts, session_files  # noqa: E402

FAN = fv.FANS[0]["id"]
LIST_IDS = [r["id"] for r in fv.SAMPLES["lists"]["list"]]
CONCRETE = {
    "me": "/api/of/v2/users/me",
    "chats": "/api/of/v2/chats",
    "folders": "/api/of/v2/chats/folders",
    "chat": f"/api/of/v2/chats/{FAN}",
    "messages": f"/api/of/v2/chats/{FAN}/messages",
    "chatMedia": f"/api/of/v2/chats/{FAN}/media",
    "vaultLists": "/api/of/v2/vault/lists",
    "vaultMedia": "/api/of/v2/vault/media",
    "lists": "/api/of/v2/lists",
    "listUsers": f"/api/of/v2/lists/{LIST_IDS[0]}/users",
    "schedules": "/api/of/v2/schedules",
    "massMessages": "/api/of/v2/messages/queue",
    "notifications": "/api/of/v2/users/notifications",
    "notificationCount": "/api/of/v2/users/notifications/count",
    "payoutStats": "/api/of/v2/payouts/stats",
    "earningsChart": "/api/of/v2/earnings/chart",
    "topSpenders": "/api/of/v2/subscriptions/subscribers/top",
    "subscribersChart": "/api/of/v2/subscriptions/subscribers/chart",
    "fanRetention": "/api/of/v2/insights/fan-retention",
    "spending": "/api/of/v2/insights/spending",
    "trackingLinks": "/admin/of-tracking-links",
    "ingestHealth": "/admin/ingest/transactions/health",
}
MESSAGE_BAND = (1_500_000_000_000_000, 5_000_000_000_000_000)
OTHER_BAND = (100_000_000_000_000, 1_000_000_000_000_000)
OF_PATHS = ("/api/of/v2/chats", "/api/of/v2/users/me", "/api/of/v2/vault/lists", "/admin/of-tracking-links")


@pytest.fixture(scope="module")
def built():
    d = dataset.build()
    of = d.creators[3]["id"]
    base = Fixtures(d)
    before = {p: base.answer("GET", p, {"account_id": [of]} if p.startswith("/admin/") else {},
                             None if p.startswith("/admin/") else of) for p in OF_PATHS}
    fv.add(d)
    return d, fv.FanvueFixtures(d), before


def _ask(fx, path, method="GET", q=None, account=fv.ACCOUNT):
    return fx.answer(method, path, q or {}, account)


def test_every_sample_is_routed_or_relay_answered():
    routed = {name for _, name in fv.ROUTES} | set(fv.RELAY_ANSWERED.values())
    assert set(fv.SAMPLES) == routed
    assert set(CONCRETE) == {name for _, name in fv.ROUTES}


@pytest.mark.parametrize("name", sorted(CONCRETE))
def test_route_answers_its_shared_sample(built, name):
    _, fx, _ = built
    q = {"account_id": [fv.ACCOUNT]} if CONCRETE[name].startswith("/admin/") else {}
    account = None if q else fv.ACCOUNT
    assert _ask(fx, CONCRETE[name], q=q, account=account) == fv.SAMPLES[name]


def _ids(node, ctx=""):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "id" and not isinstance(v, (dict, list)):
                yield ctx, v
            yield from _ids(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from _ids(v, ctx)


def test_id_rules_over_every_answered_body(built):
    _, fx, _ = built
    assert fv.ACCOUNT == str(uuid.UUID(fv.ACCOUNT))
    seen = 0
    for name, path in CONCRETE.items():
        q = {"account_id": [fv.ACCOUNT]} if path.startswith("/admin/") else {}
        body = _ask(fx, path, q=q, account=None if q else fv.ACCOUNT)
        for ctx, v in _ids(body):
            seen += 1
            if v == fv.ACCOUNT:
                continue
            string_id = name == "massMessages" and ctx == "list"
            if string_id:
                assert isinstance(v, str) and v.isdigit(), (name, ctx, v)
            else:
                assert isinstance(v, int) and not isinstance(v, bool), (name, ctx, v)
            n = int(v)
            assert n < 2**53, (name, ctx, v)
            message = ctx == "lastMessage" or (name in ("messages", "chatMedia") and ctx == "list")
            lo, hi = MESSAGE_BAND if message else OTHER_BAND
            assert lo <= n < hi, (name, ctx, v)
    assert seen > 50


def test_fans_are_alias_ints():
    assert fv.FANS and all(isinstance(f["id"], int) and OTHER_BAND[0] <= f["id"] < OTHER_BAND[1] for f in fv.FANS)


def test_non_get_unknown_route_and_revenue_are_unanswered(built):
    _, fx, _ = built
    assert _ask(fx, "/api/of/v2/chats", method="POST") is None
    assert _ask(fx, "/api/of/v2/nope") is None
    assert _ask(fx, "/api/of/v2/chats/folders/x") is None
    assert _ask(fx, "/admin/stats/revenue", q={"account_id": [fv.ACCOUNT]}, account=None) is None


def test_list_users_answer_every_sample_list_id_by_int_alias(built):
    _, fx, _ = built
    assert LIST_IDS and all(isinstance(i, int) and OTHER_BAND[0] <= i < OTHER_BAND[1] for i in LIST_IDS)
    for i in LIST_IDS:
        assert _ask(fx, f"/api/of/v2/lists/{i}/users") == fv.SAMPLES["listUsers"]


@pytest.mark.parametrize("list_id", ["0f0e0d0c-0b0a-4908-8706-050403020100", "700000000399999", "7000000003000011"])
def test_unknown_list_id_is_unmatched_not_lacks(built, list_id):
    _, fx, _ = built
    assert _ask(fx, f"/api/of/v2/lists/{list_id}/users") is None


def test_onlyfans_answers_unchanged(built):
    d, fx, before = built
    of = d.creators[3]["id"]
    for path in OF_PATHS:
        admin = path.startswith("/admin/")
        assert _ask(fx, path, q={"account_id": [of]} if admin else {}, account=None if admin else of) == before[path]


def test_add_appends_one_fanvue_creator_with_the_sample_sales(built):
    d, _, _ = built
    assert len(d.creators) == 21 and d.creators[-1]["platform"] == "fanvue" and d.creators[-1]["id"] == fv.ACCOUNT
    tx = [t for t in d.transactions if t["account_id"] == fv.ACCOUNT]
    assert sum(t["amount_cents"] for t in tx) == fv.SALES_TOTAL_CENTS > 0
    by_kind = {}
    for t in tx:
        by_kind[t["kind"]] = by_kind.get(t["kind"], 0) + t["amount_cents"]
    assert by_kind == {k["kind"]: k["total_cents"] for r in fv.SAMPLES["revenue"]["rows"] for k in r["by_kind"]}
    assert len({t["id"] for t in d.transactions}) == len(d.transactions)
    assert all(t["fan_id"] in d.fans for t in tx)


def _session_sets(tmp_path, creators):
    now = dataset.default_now()
    d = dataset.Dataset(now=now, month_start=now)
    d.creators = [{"id": "123456789", "nickname": "Ada", "name": "Ada Example", "color": "#000000",
                   "created_at": now}]
    d.creators = creators(d)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE accounts(id, nickname, color, is_active_default, created_at, last_used_at)")
    con.execute("CREATE TABLE user_accounts(user_id, account_id, created_at)")
    _accounts(con, d, tmp_path, "u1")
    return d, {c["id"]: sorted(p.name for p in (tmp_path / "accounts" / c["id"]).iterdir()) for c in d.creators}


NOW = dataset.default_now()


@pytest.mark.parametrize("creator, want", [
    ({"id": "1"}, {"session_demo.json": "{}",
                   "latest.json": json.dumps({"session": "session_demo.json", "ts": dataset.iso(NOW)})}),
    ({"id": "1", "platform": "fansly", "fansly_session": {"token": "t"}}, {"fansly_session.json": '{"token": "t"}'}),
    ({"id": "1", "platform": "fanvue"}, {"fanvue_session.json": "{}",
                                         "latest.json": json.dumps({"session": "fanvue_session.json",
                                                                    "ts": dataset.iso(NOW)})}),
])
def test_session_files_per_platform(creator, want):
    assert session_files(creator, NOW) == want


def test_accounts_writes_each_platform_session_files(tmp_path):
    def creators(d):
        fv.add(d)
        return [d.creators[0], d.creators[-1]]
    d, sets = _session_sets(tmp_path, creators)
    of, fan = d.creators[0]["id"], fv.ACCOUNT
    assert sets[of] == ["latest.json", "meta.json", "session_demo.json"]
    assert sets[fan] == ["fanvue_session.json", "latest.json", "meta.json"]
    assert json.loads((tmp_path / "accounts" / fan / "latest.json").read_text())["session"] == "fanvue_session.json"
    assert json.loads((tmp_path / "accounts" / fan / "meta.json").read_text())["platform"] == "fanvue"


def test_seed_session_files_fansly(tmp_path):
    fansly_nova = pytest.importorskip("fansly_nova")

    def creators(d):
        fansly_nova.add(d)
        return [d.creators[-1]]
    _, sets = _session_sets(tmp_path, creators)
    assert sets[fansly_nova.ACCOUNT] == ["fansly_session.json", "meta.json"]


def test_views_carry_route_and_landmark():
    assert set(fv.VIEWS) == {"home", "messages", "chat", "insights", "vault", "settings-account"}
    for v in fv.VIEWS.values():
        assert v["route"].startswith("/fanvue-manager/") and f"creator={fv.ACCOUNT}" in v["route"] and v["wait"]
    assert f"chat={FAN}&creator=" in fv.VIEWS["chat"]["route"]


@pytest.mark.parametrize("url, want", [
    ("https://media.fixture.example/avatars/creator.jpg", "avatars/fan-01.jpg"),
    ("https://media.fixture.example/vault/1.jpg", "media/media-05.jpg"),
    ("https://demo-assets.invalid/avatars/fan-01.jpg", "avatars/fan-01.jpg"),
    ("https://cdn.elsewhere.com/avatars/fan-01.jpg", None),
])
def test_asset_file_serves_reserved_tld_placeholders(url, want):
    got = capture.asset_file(url)
    assert (got.relative_to(capture.ASSETS).as_posix() if got else None) == want
    assert got is None or got.is_file()


@pytest.mark.parametrize("path, query, header, want", [
    ("/api/of/v2/chats", {"account_id": ["b"]}, "a", "a"),
    ("/admin/stats/revenue", {"account_id": ["b"]}, "a", "b"),
    ("/admin/of-tracking-links", {}, "a", "a"),
])
def test_scoped_account(path, query, header, want):
    assert scoped_account(path, query, header) == want


class _Request:
    def __init__(self, url, method="GET", account=None):
        self.url, self.method = url, method
        self.headers = {"x-account-id": account} if account else {}


class _Route:
    def __init__(self, request=None):
        self.calls, self.request = [], request

    def fulfill(self, **kw):
        self.calls.append(("fulfill", kw.get("status"), kw.get("body")))

    def continue_(self):
        self.calls.append(("continue",))

    def abort(self):
        self.calls.append(("abort",))


APP = os.environ["DEMO_SHOTS_APP"]
ROUTER_CASES = [
    (f"{APP}/api/of/v2/users/me", fv.ACCOUNT),
    (f"{APP}/api/of/v2/nope", fv.ACCOUNT),
    (f"{APP}/admin/stats/revenue?account_id={fv.ACCOUNT}", None),
    (f"{APP}/fanvue-manager/home", None),
    ("https://media.fixture.example/avatars/creator.jpg", None),
    (f"{APP}/img?u=https%3A%2F%2Fmedia.fixture.example%2Fvault%2F1.jpg", None),
]


def _drive_router(fx, on_answer):
    router = capture.Router(fx, on_answer=on_answer) if on_answer else capture.Router(fx)
    routes = []
    for url, account in ROUTER_CASES:
        req = _Request(url, account=account)
        routes.append(_Route(req))
        router.handle(routes[-1], req)
    return router, [r.calls for r in routes]


def test_router_on_answer_reports_relay_bound_answers(built):
    _, fx, _ = built
    seen = []
    router, calls = _drive_router(fx, lambda req, status, body, matched: seen.append((req.url, status, body, matched)))
    assert seen == [
        (ROUTER_CASES[0][0], 200, fv.SAMPLES["me"], True),
        (ROUTER_CASES[1][0], 200, None, False),
        (ROUTER_CASES[2][0], None, None, True),
    ]
    assert router.unmatched == ["GET /api/of/v2/nope"] and router.offhost == []
    assert calls[2] == [("continue",)] and calls[3] == [("continue",)]
    placeholder = (capture.ASSETS / "avatars/fan-01.jpg").read_bytes()
    assert calls[4] == [("fulfill", 200, placeholder)]
    assert calls[5] == [("fulfill", 200, (capture.ASSETS / "media/media-05.jpg").read_bytes())]


@pytest.mark.parametrize("account, want", [("relay-acct", [("continue",)]), ("fixture-acct", [("fulfill", 404, "")])])
def test_router_img_passes_relay_account_cdn_media_to_the_relay(built, account, want):
    _, fx, _ = built
    router = capture.Router(fx, relay_accounts=frozenset({"relay-acct"}))
    route = _Route()
    router.handle(route, _Request(f"{capture.APP}/img?u=https%3A%2F%2Fmedia.fanvue.com%2Ffake%2F1.jpg&account_id={account}"))
    assert route.calls == want


_FILLED = [("fulfill", 200, "{}")]


@pytest.mark.parametrize("method, path, account, want", [
    ("POST", "/api/of/v2/chats/7/mark-as-read", "relay-acct", [("continue",)]),
    ("DELETE", "/api/of/v2/chats/7/mark-as-read", "relay-acct", [("continue",)]),
    ("POST", "/api/of/v2/chats/mark-as-read", "relay-acct", [("continue",)]),
    ("POST", "/api/of/v2/chats/7/messages", "relay-acct", [("continue",)]),
    ("POST", "/api/of/v2/chats/7/messages", "fixture-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/messages", "listed-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/mark-as-read", "listed-acct", [("continue",)]),
    ("DELETE", "/api/of/v2/chats/7/messages", "relay-acct", _FILLED),
    ("DELETE", "/api/of/v2/chats/mark-as-read", "relay-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/messages?account_id=other-acct", "relay-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/mark-as-read", "fixture-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/mark-as-read?account_id=relay-acct", "fixture-acct", _FILLED),
    ("POST", "/api/of/v2/chats/7/mark-as-read", None, _FILLED),
    ("POST", "/api/of/v2/chats/7/mark-as-read?account_id=other-acct", "relay-acct", _FILLED),
])
def test_router_sends_only_allowlisted_fake_creator_writes_to_the_relay(built, method, path, account, want):
    _, fx, _ = built
    route = _Route()
    capture.Router(fx, relay_accounts=frozenset({"relay-acct", "listed-acct"}),
                   send_accounts=frozenset({"relay-acct"})).handle(route, _Request(f"{capture.APP}{path}", method, account))
    assert route.calls == want


@pytest.mark.parametrize("path", ["/api/of/v2/chats/7/mark-as-read", "/api/of/v2/chats/7/messages"])
def test_router_never_forwards_a_fake_creator_write_off_loopback(built, monkeypatch, path):
    _, fx, _ = built
    router = capture.Router(fx, relay_accounts=frozenset({"relay-acct"}), send_accounts=frozenset({"relay-acct"}))
    off, configured = _Route(), _Route()
    router.handle(off, _Request(f"http://10.0.0.5:3000{path}", "POST", "relay-acct"))
    monkeypatch.setattr(capture, "APP", "http://192.168.1.20:3000")
    router = capture.Router(fx, relay_accounts=frozenset({"relay-acct"}), send_accounts=frozenset({"relay-acct"}),
                            origins=(capture.APP, capture.RELAY))
    router.handle(configured, _Request(f"http://192.168.1.20:3000{path}", "POST", "relay-acct"))
    assert off.calls == [("abort",)] and configured.calls == _FILLED


def test_router_without_on_answer_fulfils_the_same(built):
    _, fx, _ = built
    _, with_cb = _drive_router(fx, lambda *a: None)
    _, without = _drive_router(fx, None)
    assert with_cb == without


def test_fansly_and_fanvue_refused_together():
    before = set((ROOT / ".scratch/verify-app").glob("*")) if (ROOT / ".scratch/verify-app").exists() else set()
    r = subprocess.run([sys.executable, str(HERE / "drive.py"), "up", "--fansly", "--fanvue-fixtures"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "not allowed with" in r.stderr
    after = set((ROOT / ".scratch/verify-app").glob("*")) if (ROOT / ".scratch/verify-app").exists() else set()
    assert after == before


def _drive():
    import importlib.util
    spec = importlib.util.spec_from_file_location("verify_app_drive", HERE / "drive.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("theme,lums,steady,ok", [
    ("dark", [0.05, 0.06, 0.05], 0.05, True),
    ("dark", [0.05, 0.42, 0.05], 0.05, False),
    ("dark", [0.05, 0.4, 0.05], 0.38, False),
    ("dark", [0.05, 0.2, 0.05], 0.05, False),
    ("dark", [0.12, 0.14], 0.05, True),
    ("dark", [], 0.05, False),
    ("light", [0.9, 0.92, 0.95], 0.95, True),
    ("light", [0.9, 0.05, 0.95], 0.95, False),
    ("light", [0.9, 0.95], 0.95, True),
    ("light", [0.6], 0.9, False),
    ("light", [], 0.95, False),
])
def test_paint_verdict(theme, lums, steady, ok):
    got, reason = _drive().paint_verdict(theme, lums, steady)
    assert got is ok and reason


def test_paint_verdict_names_an_empty_capture():
    assert _drive().paint_verdict("dark", [], 0.05) == (False, "no frame after first paint")


@pytest.mark.parametrize("theme,offset,ok", [
    ("dark", 0.0, True),
    ("dark", -1e-9, True),
    ("dark", 1e-9, False),
    ("light", 0.0, True),
    ("light", 1e-9, True),
    ("light", -1e-9, False),
])
def test_paint_verdict_flash_edge(theme, offset, ok):
    d = _drive()
    steady = 0.2 if theme == "dark" else 0.9
    edge = steady + d.FLASH if theme == "dark" else steady - d.FLASH
    assert d.paint_verdict(theme, [steady, edge + offset], steady)[0] is ok


@pytest.mark.parametrize("lum,ok", [(0.4, False), (0.4 - 1e-9, True)])
def test_paint_verdict_light_edge(lum, ok):
    assert _drive().paint_verdict("dark", [lum], 0.35)[0] is ok


APP = "http://127.0.0.1:5000"


@pytest.mark.parametrize("final,ok", [
    (f"{APP}/fanvue-manager/insights?creator=c1&tab=top", True),
    (f"{APP}/fanvue-manager/insights?tab=top&creator=c1&extra=1", True),
    (f"{APP}/fanvue-manager/insights?creator=c1", False),
    (f"{APP}/fanvue-manager/insights?creator=c2&tab=top", False),
    (f"{APP}/fanvue-manager/home?creator=c1&tab=top", False),
    (f"{APP}/login?next=/fanvue-manager/insights", False),
    ("http://127.0.0.1:5001/fanvue-manager/insights?creator=c1&tab=top", False),
])
def test_route_mismatch(final, ok):
    assert (_drive().route_mismatch(APP, "/fanvue-manager/insights?creator=c1&tab=top", final) is None) is ok
