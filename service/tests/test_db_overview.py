#!/usr/bin/env python3
import os
import tempfile
from pathlib import Path

import _harness

PASSWORD = "test-db-overview-password"
os.environ["DB_OVERVIEW_PASSWORD"] = PASSWORD

_harness.bootstrap()

import contextlib  # noqa: E402
import sqlite3  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import db_overview  # noqa: E402
import server  # noqa: E402

NOW = datetime.now(timezone.utc)
_TMP = Path(tempfile.mkdtemp(prefix="db_overview_t_"))


def _ts(**ago) -> str:
    return (NOW - timedelta(**ago)).strftime("%Y-%m-%d %H:%M:%S.%f")


def _seed(path: Path, *, tables=("accounts", "account_health", "users", "user_accounts", "chatters", "fans",
                                 "messages", "transactions", "grok_daily_cost")) -> Path:
    schema = {
        "accounts": "id TEXT PRIMARY KEY, nickname TEXT, created_at TEXT, last_used_at TEXT",
        "account_health": "account_id TEXT PRIMARY KEY, session_dead_at TEXT, session_dead_reason TEXT, "
                          "deactivated_at TEXT",
        "users": "id TEXT PRIMARY KEY, username TEXT, created_at TEXT, last_seen_at TEXT, is_admin INTEGER",
        "user_accounts": "user_id TEXT, account_id TEXT",
        "chatters": "id TEXT PRIMARY KEY, is_active INTEGER, last_seen_at TEXT",
        "fans": "account_id TEXT, fan_id INTEGER, PRIMARY KEY (account_id, fan_id)",
        "messages": "account_id TEXT, fan_id INTEGER, message_id INTEGER, direction TEXT, created_at TEXT",
        "transactions": "id INTEGER PRIMARY KEY, account_id TEXT, amount_cents INTEGER, net_cents INTEGER, "
                        "status TEXT, occurred_at TEXT, currency TEXT",
        "grok_daily_cost": "day TEXT, account_id TEXT, cost_cents INTEGER, call_count INTEGER",
    }
    rows = {
        "accounts": [("acc1", "Alice", _ts(days=200), _ts(hours=1)), ("acc2", "<script>x</script>", _ts(days=10), None),
                     ("acc3", None, _ts(hours=2), None)],
        "account_health": [("acc2", _ts(days=1), "expired", None)],
        "users": [("u1", "owner_one", _ts(days=300), _ts(hours=3), 1), ("u2", "owner_two", _ts(days=3), _ts(days=40), 0)],
        "user_accounts": [("u1", "acc1"), ("u1", "acc2"), ("u2", "acc3")],
        "chatters": [("c1", 1, _ts(days=1)), ("c2", 0, _ts(days=90))],
        "fans": [("acc1", i) for i in range(4)] + [("acc3", 1)],
        "messages": [("acc1", 1, i, "in", _ts(hours=i)) for i in range(1, 6)] + [("acc1", 1, 99, "out", _ts(days=20))],
        "transactions": [(1, "acc1", 1000, 800, "cleared", _ts(days=2), "USD"),
                         (2, "acc1", 5000, None, "pending", _ts(days=20), "USD"),
                         (3, "acc1", 9999, 9000, "refunded", _ts(days=1), "USD"),
                         (4, "acc2", 300, 240, "cleared", _ts(days=90), "USD"),
                         (5, "acc1", 7777, 7000, "cleared", _ts(days=1), "EUR")],
        "grok_daily_cost": [(_ts(days=1)[:10], "acc1", 250, 7), (_ts(days=20)[:10], None, 150, 3)],
    }
    with contextlib.closing(sqlite3.connect(path)) as db:
        for t in tables:
            db.execute(f"CREATE TABLE {t} ({schema[t]})")
            if rows[t]:
                db.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(rows[t][0]))})", rows[t])
        db.commit()
    return path


FULL = _seed(_TMP / "full.db")


def _reset_throttle():
    with db_overview._fail_lock:
        db_overview._fails.clear()
        db_overview._all_fails.clear()


def _client() -> TestClient:
    _harness.make_client()
    return TestClient(server.app, base_url="https://testserver")


def _signed_in(c: TestClient) -> TestClient:
    _reset_throttle()
    r = c.post("/database/login", data={"password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/database", r.text
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=lax" in sc and "path=/database" in sc, sc
    return c


@contextlib.contextmanager
def _env(**kv):
    saved = {k: os.environ.get(k) for k in kv}
    try:
        for k, v in kv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def case_disabled_is_404_everywhere():
    c = _client()
    with _env(DB_OVERVIEW_PASSWORD=None):
        assert c.get("/database").status_code == 404
        assert c.post("/database/login", data={"password": ""}).status_code == 404
        assert c.post("/database/logout").status_code == 404
        assert not db_overview.owns("/database")


def case_signed_out_sees_login_form_only():
    r = _client().get("/database")
    assert r.status_code == 200 and 'action="/database/login"' in r.text and "Models" not in r.text
    assert r.headers["cache-control"] == "no-store" and "noindex" in r.headers["x-robots-tag"]


def case_wrong_password_then_throttled():
    _reset_throttle()
    c = _client()
    for _ in range(db_overview.FAIL_LIMIT):
        r = c.post("/database/login", data={"password": "nope"})
        assert r.status_code == 401 and "Wrong password" in r.text and not c.cookies.get(db_overview.COOKIE)
    r = c.post("/database/login", data={"password": PASSWORD})
    assert r.status_code == 429 and r.headers["retry-after"] == "600"
    _reset_throttle()


def case_global_fail_cap_spans_addresses():
    _reset_throttle()
    c = _client()
    with patch.object(db_overview.client_addr, "client_address") as address:
        for i in range(db_overview.GLOBAL_FAIL_LIMIT):
            address.return_value = f"203.0.113.{i}"
            assert c.post("/database/login", data={"password": "x"}).status_code == 401
        address.return_value = "198.51.100.1"
        assert c.post("/database/login", data={"password": PASSWORD}).status_code == 429
    _reset_throttle()


def case_forged_expired_and_rotated_cookies_refused():
    now = time.time()
    good = db_overview._new_cookie(now)
    assert db_overview._cookie_ok(good, now)
    exp, sig = good.split(".")
    assert not db_overview._cookie_ok(f"{int(exp) + 999}.{sig}", now)
    assert not db_overview._cookie_ok(good, now + db_overview.SESSION_S + 1)
    assert not db_overview._cookie_ok("1.é", now) and not db_overview._cookie_ok("", now)
    with _env(DB_OVERVIEW_PASSWORD="rotated"):
        assert not db_overview._cookie_ok(good, now)


def case_password_only_key_is_refused():
    import hashlib
    import hmac
    import signed_cookie

    legacy_key = hmac.new(hashlib.sha256(PASSWORD.encode()).digest(), b"db-overview", hashlib.sha256).digest()
    cookie = signed_cookie.make(legacy_key, str(int(time.time()) + 600))
    c = _client()
    c.cookies.set(db_overview.COOKIE, cookie)
    assert 'action="/database/login"' in c.get("/database").text


def case_overview_shows_seeded_counts_and_escapes():
    c = _signed_in(_client())
    with patch.object(db_overview, "_db_path", lambda: str(FULL)):
        r = c.get("/database")
    t = r.text
    assert r.status_code == 200 and "Database overview" in t and r.headers["cache-control"] == "no-store", t[:300]
    assert "+1 24h · +1 7d · +2 30d" in t, t
    assert '<div class="lbl">Live sessions</div><div class="val">2</div>' in t and "1 dead or deactivated" in t
    assert "1 admin · +1 7d · +1 30d · 1 active 7d" in t
    assert "1 enabled · 1 seen 7d" in t
    assert "5 24h · 5 7d" in t
    assert "$48.00 · €70.00</div>" in t and "$8.00 · €70.00 last 7d" in t
    assert "$4.00</div>" in t and "$2.50 7d · 10 calls 30d · 7 7d" in t
    assert "<script>" not in t and "&lt;script&gt;x&lt;/script&gt;" in t
    assert "dead: expired" in t and "owner_one" in t and "owner_two" in t
    new_models = t.split("<h2>New models</h2>")[1].split("<h2>")[0]
    assert new_models.index("acc3") < new_models.index("acc2") < new_models.index("acc1")
    by_rev = t.split("<h2>All models")[1].split("<h2>")[0]
    assert by_rev.index("Alice") < by_rev.index("acc3")
    assert "Signups by week" in t and "-W" in t and "Generated" in t and "ms</footer>" in t
    assert "<script" not in t.replace("&lt;script", "")


def case_missing_tables_show_na_not_500():
    sparse = _seed(_TMP / "sparse.db", tables=("accounts", "users"))
    html = db_overview.render(str(sparse))
    assert "n/a" in html and "Alice" in html and "owner_two" in html
    assert "Database not available" in db_overview.render(str(_TMP / "missing.db"))
    assert "Database not available" in db_overview.render(None)
    c = _signed_in(_client())
    with patch.object(db_overview, "_db_path", lambda: str(sparse)):
        assert c.get("/database").status_code == 200


def case_real_schema_fills_every_section():
    html = db_overview.render(db_overview._db_path())
    assert "Live sessions" in html and "Newest owners" in html and "n/a" not in html, html


def case_render_does_not_write_the_db():
    before = FULL.stat().st_mtime_ns
    db_overview.render(str(FULL))
    assert FULL.stat().st_mtime_ns == before and not Path(f"{FULL}-wal").exists()


def case_logout_clears_cookie():
    c = _signed_in(_client())
    r = c.post("/database/logout", follow_redirects=False)
    assert r.status_code == 303 and 'db_overview_session=""' in r.headers["set-cookie"]
    assert "Models" not in c.get("/database").text


def case_login_body_capped():
    _reset_throttle()
    r = _client().post("/database/login", data={"password": "x" * (db_overview.MAX_BODY + 10)})
    assert r.status_code == 413
    _reset_throttle()


def case_share_token_gate_lets_database_through():
    saved = server.SHARE_TOKEN
    server.SHARE_TOKEN = "gate-secret"
    try:
        c = _client()
        assert c.get("/database").status_code == 200
        assert c.get("/admin/accounts").status_code == 401
        assert c.get("/databasex").status_code == 401
        with _env(DB_OVERVIEW_PASSWORD=None):
            assert c.get("/database").status_code == 401
    finally:
        server.SHARE_TOKEN = saved


def case_login_not_audited():
    import audit_log
    assert not audit_log.audited("POST", "/database/login", audit_log._AUDIT_SKIP_PREFIXES)


_harness.run()
