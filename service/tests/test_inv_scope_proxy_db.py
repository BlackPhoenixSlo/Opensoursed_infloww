import _harness

import itertools
import json
import os
import pathlib
import tempfile
from datetime import datetime
from types import SimpleNamespace

from alembic.config import Config
from alembic.script import ScriptDirectory
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import actor_token
import permissions
import platform_metadata as pm
import proxy_health_decide as phd
import runtime_switches
from db.models import Base, BioLink, GrokDailyCost, MassMessageFunnel, Message, is_paid_ratchet

settings.register_profile("ci", max_examples=50, stateful_step_count=20, derandomize=True, database=None, deadline=None)
settings.register_profile("deep", max_examples=1000, stateful_step_count=35, derandomize=True, database=None, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


def case_proved_alembic_single_head_and_acyclic_dag():
    mig_dir = pathlib.Path(__file__).resolve().parents[1] / "db" / "migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(mig_dir))
    sd = ScriptDirectory.from_config(cfg)
    heads = sd.get_heads()
    assert len(heads) == 1, heads
    revs = list(sd.walk_revisions())
    assert len(revs) >= 150, len(revs)
    seen = {r.revision for r in revs}
    for r in revs:
        downs = r.down_revision
        if downs is None:
            continue
        if isinstance(downs, str):
            downs = (downs,)
        for d in downs:
            assert d in seen, (r.revision, d)


def case_proved_is_paid_ratchet_sqlite_truth_table():
    eng = create_engine("sqlite:///:memory:")
    Base.metadata.tables["messages"].create(eng)
    try:
        checked = 0
        with eng.begin() as conn:
            for idx, (initial, incoming) in enumerate(
                itertools.product((None, False, True), (None, False, True))
            ):
                mid = idx + 1
                now = datetime(2026, 6, 1, 12, 0, 0)
                conn.execute(
                    sqlite_insert(Message).values(
                        account_id="a1",
                        fan_id=1,
                        message_id=mid,
                        direction="out",
                        body="hi",
                        is_paid=initial,
                        created_at=now,
                    )
                )
                conn.execute(
                    sqlite_insert(Message)
                    .values(
                        account_id="a1",
                        fan_id=1,
                        message_id=mid,
                        direction="out",
                        body="hi",
                        is_paid=incoming,
                        created_at=now,
                    )
                    .on_conflict_do_update(
                        index_elements=["account_id", "fan_id", "message_id"],
                        set_={"is_paid": is_paid_ratchet(incoming)},
                    )
                )
                got = conn.execute(
                    select(Message.is_paid).where(Message.account_id == "a1", Message.message_id == mid)
                ).scalar()
                want = True if initial is True else incoming
                assert got is want, (initial, incoming, got, want)
                checked += 1
        assert checked == 9
    finally:
        eng.dispose()


def case_proved_actor_token_domain_separation():
    orig = (actor_token._private, actor_token._public, actor_token._agency)
    try:
        key = Ed25519PrivateKey.generate()
        other_key = Ed25519PrivateKey.generate()
        actor_token._private = key
        actor_token._public = key.public_key()
        actor_token._agency = "ag1"
        now = 1_700_000_000.0
        tokens = {
            "actor": actor_token.mint("user", "u1", ggen=1, now=now),
            "svc": actor_token.mint_service("sync", now=now),
            "call": actor_token.mint_call("s01", now=now),
        }
        expected_verifier = {"actor": "verify", "svc": "verify_service", "call": "call_ok"}
        checked = 0
        for kind, verifier, agency, key_ok, expired, aud_ok in itertools.product(
            ("actor", "svc", "call"),
            ("verify", "verify_service", "call_ok"),
            ("ag1", "ag2"),
            (True, False),
            (False, True),
            (True, False),
        ):
            actor_token._agency = agency
            actor_token._public = key.public_key() if key_ok else other_key.public_key()
            t = now + (actor_token.TTL_S + 1 if expired else 1)
            raw = tokens[kind]
            if verifier == "verify":
                claims, err = actor_token.verify(raw, now=t)
                got = claims is not None and err == ""
                want = kind == "actor" and agency == "ag1" and key_ok and not expired
                if kind == "actor" and agency == "ag1" and key_ok and expired:
                    assert err == "actor_expired"
            elif verifier == "verify_service":
                got = actor_token.verify_service(raw, "sync" if aud_ok else "other", now=t)
                want = expected_verifier[kind] == verifier and agency == "ag1" and key_ok and not expired and aud_ok
            else:
                got = actor_token.call_ok(f"Bearer {raw}", "s01" if aud_ok else "s02", now=t)
                want = expected_verifier[kind] == verifier and agency == "ag1" and key_ok and not expired and aud_ok
            assert got is want, (kind, verifier, agency, key_ok, expired, aud_ok, got, want)
            checked += 1
        assert checked == 144
    finally:
        actor_token._private, actor_token._public, actor_token._agency = orig


def case_proved_runtime_switches_bounds_and_off_only():
    checked = 0
    for sw in runtime_switches.SWITCHES:
        checked += 1
        if sw.kind == "number":
            assert isinstance(sw.default, int) and not isinstance(sw.default, bool)
            if sw.minimum is not None:
                assert sw.default >= sw.minimum
            if sw.maximum is not None:
                assert sw.default <= sw.maximum
            if sw.minimum is not None and sw.maximum is not None:
                assert sw.minimum <= sw.maximum
        elif sw.kind == "bool":
            assert isinstance(sw.default, bool)
        if sw.off_only:
            assert sw.kind == "bool"
    assert checked == len(runtime_switches.SWITCHES) and checked >= 10


def case_prop_permissions_agency_and_role_scoping():
    pages = sorted(permissions.OPT_IN_PAGES)

    @given(
        is_owner=st.booleans(),
        enforce=st.booleans(),
        disabled=st.booleans(),
        retired=st.booleans(),
        granted=st.lists(st.sampled_from(pages), unique=True),
        extra_full_ai=st.booleans(),
    )
    def _check(is_owner, enforce, disabled, retired, granted, extra_full_ai):
        ctx = SimpleNamespace(is_owner=is_owner, employee_id=42)
        role_id = next(iter(permissions.RETIRED_ROLE_IDS)) if retired else "custom_role"
        perms = {p: True for p in granted}
        if extra_full_ai:
            perms["/full-ai-chatter"] = True
        roles = {
            "enforce": enforce,
            "assignments": {"42": role_id},
            "roles": [{"id": "custom_role", "scope": "self", "disabled": disabled, "permissions": perms}],
        }
        got = permissions.opt_in_granted(ctx, roles)
        assert "/full-ai-chatter" not in got
        assert got <= permissions.OPT_IN_PAGES
        if is_owner:
            assert got == permissions.OPT_IN_PAGES
        elif not enforce or retired or disabled:
            assert got == set()
        else:
            assert got == set(granted)

    _check()


def case_prop_proxy_identity_and_conflicts():
    @given(
        host=st.one_of(
            st.ip_addresses(v=4).map(str),
            st.ip_addresses(v=6).map(lambda ip: ip.exploded),
            st.ip_addresses(v=6).map(lambda ip: f"[{ip.exploded}]"),
            st.lists(st.text(alphabet="aAbBcC012", min_size=1, max_size=5), min_size=2, max_size=3).map(".".join),
        ),
        port=st.integers(min_value=1, max_value=65535),
        user=st.text(alphabet="abc012", min_size=0, max_size=6),
        pwd=st.text(alphabet="xyz789", min_size=0, max_size=6),
    )
    def _check_identity(host, port, user, pwd):
        h1 = pm.proxy_identity({"host": host.lower(), "port": port, "username": user, "password": pwd})
        h2 = pm.proxy_identity({"host": f" {host.upper()}. ", "port": str(port), "username": f" {user} ", "password": pwd})
        assert h1 is not None and h1 == h2
        if ":" in host:
            bare = host.strip("[]")
            assert h1 == pm.proxy_identity({"host": bare, "port": port, "username": user, "password": pwd})
            assert h1 == pm.proxy_identity({"host": f"[{bare}]", "port": port, "username": user, "password": pwd})
        assert pm.proxy_identity({"host": host, "port": 0}) is None
        assert pm.proxy_identity({"host": host, "port": 65536}) is None
        assert pm.proxy_identity({"host": "", "port": port}) is None

    @given(
        bindings=st.lists(
            st.tuples(
                st.sampled_from(["p1", "p2", "p3"]),
                st.sampled_from(["onlyfans", "fansly"]),
                st.sampled_from(["acc1", "acc2", "acc3"]),
            ),
            max_size=12,
        )
    )
    def _check_conflicts(bindings):
        bset = set(bindings)
        got = pm.proxy_conflicts(bset)
        by_key: dict[tuple[str, str], set[str]] = {}
        for pid, plat, aid in bset:
            by_key.setdefault((pid, plat), set()).add(aid)
        want = {k for k, aids in by_key.items() if len(aids) > 1}
        assert got == want

    _check_identity()
    _check_conflicts()


def case_prop_proxy_health_state_machine():
    class ProxyHealthMachine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self.st = phd.blank()
            self.now = 1000.0
            self.watching = False

        @rule(dt=st.floats(min_value=0.0, max_value=200.0, allow_nan=False, allow_infinity=False), flapping=st.booleans())
        def call_ok(self, dt, flapping):
            self.now += dt
            self.st, _eff, _nxt = phd.decide(self.st, phd.CallOk(self.now, flapping=flapping))

        @rule(dt=st.floats(min_value=0.0, max_value=200.0, allow_nan=False, allow_infinity=False))
        def call_err(self, dt):
            self.now += dt
            self.st, eff, _nxt = phd.decide(self.st, phd.CallErr(self.now, "err", watching=self.watching))
            if any(isinstance(e, phd.Watch) for e in eff):
                self.watching = True

        @rule(
            dt=st.floats(min_value=0.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
            stalled=st.sampled_from([0, 3]),
            herd=st.integers(min_value=0, max_value=4),
        )
        def flap_bad(self, dt, stalled, herd):
            self.now += dt
            was_down = bool(self.st and self.st["down"])
            self.st, eff, _nxt = phd.decide(
                self.st,
                phd.FlapBad(self.now, watching=self.watching, pct=50.0, calls=20, stalled=stalled, herd=herd),
            )
            if stalled and herd >= phd.STALL_HERD and not was_down:
                assert not self.st["down"]
            if any(isinstance(e, phd.Watch) for e in eff):
                self.watching = True

        @rule(
            dt=st.floats(min_value=0.0, max_value=200.0, allow_nan=False, allow_infinity=False),
            ok=st.booleans(),
        )
        def confirm_result(self, dt, ok):
            self.now += dt
            streak = (self.st or {}).get("streak", 0)
            self.st, eff, _nxt = phd.decide(self.st, phd.ConfirmResult(self.now, ok=ok, streak=streak))
            if any(isinstance(e, phd.Unwatch) for e in eff):
                self.watching = False

        @invariant()
        def health_invariants(self):
            if self.st is None:
                return
            assert self.st["errors"] >= 0
            if not self.st["down"]:
                assert self.st["bad_reason"] is None
            if phd.failover_due(self.st):
                assert self.st["down"] is True

    run_state_machine_as_test(ProxyHealthMachine)

    @given(
        calls=st.integers(min_value=0, max_value=100),
        refused=st.integers(min_value=0, max_value=100),
        spread=st.integers(min_value=0, max_value=10),
        knob=st.floats(min_value=1.0, max_value=100.0, allow_nan=False, allow_infinity=False),
    )
    def _check_flap_hysteresis(calls, refused, spread, knob):
        w = phd.WindowStats(calls=calls, refused=min(refused, calls), spread=spread)
        if phd.flap_trips(w, knob):
            assert phd.flap_guards(w, knob)
            assert phd.flap_holds(w, knob)

    _check_flap_hysteresis()


@_harness.xfail(reason="NIV architectural counterexample: MassMessageFunnel lacks agency_id/owner_id scoping column", strict=True)
def case_xfail_funnels_missing_agency_scope():
    cols = set(MassMessageFunnel.__table__.columns.keys())
    assert cols & {"agency_id", "owner_id", "user_id"}, cols


@_harness.xfail(reason="NIV architectural counterexample: proxy_identity hashes (host,port,user) not verified_ip, allowing same exit IP on two OF accounts", strict=True)
def case_xfail_proxy_identity_same_exit_ip_bypass():
    p1 = {"host": "gw.provider.net", "port": 10001, "username": "u1", "password": "p1", "verified_ip": "1.2.3.4"}
    p2 = {"host": "gw.provider.net", "port": 10002, "username": "u2", "password": "p2", "verified_ip": "1.2.3.4"}
    id1 = pm.proxy_identity(p1)
    id2 = pm.proxy_identity(p2)
    assert (id1, "onlyfans") in pm.proxy_conflicts({(id1, "onlyfans", "acc1"), (id2, "onlyfans", "acc2")})


@_harness.xfail(reason="NIV schema counterexample: GrokDailyCost nullable account_id PK bypasses SQLite ON CONFLICT", strict=True)
def case_xfail_schema_grok_nullable_pk():
    assert GrokDailyCost.__table__.c.account_id.nullable is False


@_harness.xfail(reason="NIV schema counterexample: BioLink.bot_check Python default True disagrees with server_default 0", strict=True)
def case_xfail_schema_biolink_default_mismatch():
    col = BioLink.__table__.c.bot_check
    assert str(col.server_default.arg) == ("1" if col.default.arg is True else "0")


_harness.run()
