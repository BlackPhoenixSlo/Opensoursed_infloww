import _harness  # noqa: F401

import ast
import asyncio
import contextlib
import importlib
import inspect
import json
import textwrap
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import delete

import dm_rate
import employees
import of_client
import permission_cache
import send_ops

import _agency_fixtures as fx
from _full_ai_chat_helpers import A, B, IDS, OWNER_A, OWNER_B, _db, _guarded
from automations import full_ai_owner_io, send_mass_message
from automations._send_failure import send_dropping_bad_media
from automations.full_ai_owner import who_owns
from db.engine import get_session
from db.models import (
    AccountAiConfig, AutomationRule, Blacklist, Chat, Fan, FanReplyControl, Message, SettingsVersion,
    UserSetting,
)
from fan_reply_control import reply_stop


def path(aid):
    return f"/admin/fan-replies/{aid}"


def read(aid, *ids, client=OWNER_A):
    result = client.get(path(aid), params={"ids": ",".join(map(str, ids))})
    assert result.status_code == 200, result.text
    return result.json()["fans"]


def change(aid, mode, *items, client=OWNER_A):
    return client.put(path(aid), json={"mode": mode, "fans": [
        {"fan_id": str(fid), "version": rev} for fid, rev in items
    ]})


def case_permission_scope_and_atomic_stale_bulk_change():
    assert OWNER_A.get(path(B), params={"ids": "5"}).status_code == 403
    assert change(B, "human", (5, 0)).status_code == 403
    assert change(A, "human", (999999, 0)).status_code == 404
    assert read(A, 999999) == {}

    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=B, fan_id=5), Fan(account_id=A, fan_id=4),
                       Fan(account_id=A, fan_id=6)])
    _db(seed)

    with _guarded():
        assert change(A, "human", (5, 0), (6, 0)).json() == {"changed": 2}
        stale = change(A, "ai", (4, 0), (6, 0))
        assert stale.status_code == 409, stale.text
        latest = read(A, 4, 5, 6)
        assert latest["4"]["version"] == 0, latest
        assert latest["5"]["reason"] == latest["6"]["reason"] == "human_only", latest
        assert read(B, 5, client=OWNER_B)["5"]["mode"] == "rules"
        assert change(A, "human", (5, 1)).json() == {"changed": 0}
        assert read(A, 5)["5"]["version"] == 1


def case_spend_limit_include_bypass_and_resume_agree_with_live_gate():
    async def seed():
        async with get_session() as s:
            cfg = await s.get(AccountAiConfig, A)
            cfg.full_ai_config_json = json.dumps({"checkpoint": {
                "top_spend_cents": 20000, "fans": {"include": [77], "exclude": []},
            }})
            s.add(AutomationRule(account_id=A, name="Full AI", kind="full_ai_chat",
                                 trigger_json='{"mode":"live"}', steps_json="{}", is_enabled=True))
            s.add_all([Fan(account_id=A, fan_id=21, lifetime_spend_cents=19999),
                       Fan(account_id=A, fan_id=22, lifetime_spend_cents=20000),
                       Fan(account_id=A, fan_id=23, lifetime_spend_cents=0),
                       Chat(account_id=A, fan_id=24)])
    _db(seed)
    before_change = datetime.utcnow() - timedelta(minutes=5)
    with _guarded():
        assert change(A, "ai", (21, 0), (22, 0), (24, 0)).json() == {"changed": 3}
        status = read(A, 21, 22, 23, 24)
    assert status["21"]["reason"] == "awaiting_new_message" and status["21"]["state"] == "on", status
    assert status["22"]["reason"] == "top_spend", status
    assert status["23"]["spend_cents"] == 0 and status["23"]["reason"] == "list_unknown", status
    assert status["24"]["spend_cents"] is None and status["24"]["reason"] == "awaiting_new_message", status

    async def verify():
        async with get_session() as s:
            change_at = (await s.get(FanReplyControl, (A, 21))).changed_at
        after = change_at + timedelta(seconds=1)
        assert await reply_stop(A, 21, before_change) == "awaiting_new_message"
        assert await reply_stop(A, 21, after) is None
        assert who_owns(await full_ai_owner_io.load(A, 21, before_change)).reason == "awaiting_new_message"
        with patch.object(full_ai_owner_io, "_members", return_value=frozenset()):
            assert who_owns(await full_ai_owner_io.load(A, 21, after)) is None
            assert who_owns(await full_ai_owner_io.load(A, 22, after)).reason == "top_spend"
            assert who_owns(await full_ai_owner_io.load(A, 23, after)).reason == "not_listed"
    _db(verify)


def case_explicit_enable_preserves_exclusions_even_when_it_bypasses_include():
    async def check():
        cfg = {"fans": {"include": [41], "exclude": [42]}}
        with patch.object(full_ai_owner_io, "_members", return_value=frozenset({100})):
            assert await full_ai_owner_io._listed(A, {100, 101, 102}, cfg, object(), enabled={100, 101}) == {101}
        with patch.object(full_ai_owner_io, "_members", return_value=None):
            assert await full_ai_owner_io._listed(A, {101}, cfg, object(), enabled={101}) == set()
    _db(check)


def _refusal(kind, fid):
    sent = []
    try:
        send_ops.automated_sync(A, kind, fid, "a1", lambda: sent.append(1) or {"id": 1})
    except send_ops.SendRefused as e:
        assert send_ops.skip_fan(e) == "reply_control" and send_ops.pre_wire(e), e.detail
        return e.detail["reason"]
    assert sent == [1], (kind, sent)
    return None


def case_every_bot_sender_stops_at_dispatch_and_resumes_on_his_next_message():
    bots = ("autoreply", "funnel", "welcome_chatter", "send_welcome", "full_ai_live", "full_ai_ppv", "lifecycle",
            "lifecycle_initial", "followup", "nudge", "purchase_followup", "welcome_closing_ppv")
    assert set(bots) <= send_ops.REPLY_CONTROLLED, set(bots) - send_ops.REPLY_CONTROLLED
    assert not send_ops.REPLY_CONTROLLED & (send_ops.MANUAL | send_ops.HUMAN_SENT)

    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=31), Fan(account_id=A, fan_id=32)])
    _db(seed)
    with _guarded():
        assert change(A, "human", (31, 0)).json() == {"changed": 1}
    for kind in bots:
        assert _refusal(kind, 31) == "human_only", kind
        assert _refusal(kind, 32) is None, kind
    for kind in ("composer", "scheduled_send", "priority_mass", "mass_job"):
        assert _refusal(kind, 31) is None, kind
    assert _refusal("autoreply", "mass") is None
    reached = []
    try:
        asyncio.run(send_ops.automated(A, "followup", 31, "a1", lambda: asyncio.sleep(0, reached.append(1))))
    except send_ops.SendRefused as e:
        assert e.detail["reason"] == "human_only"
    assert reached == []

    with _guarded():
        assert change(A, "rules", (31, 1)).json() == {"changed": 1}
    assert _refusal("autoreply", 31) == "awaiting_new_message"

    async def old_then_new(minutes):
        async with get_session() as s:
            s.add(Message(account_id=A, fan_id=31, message_id=900 + minutes, direction="in", body="hey",
                          created_at=datetime.utcnow() + timedelta(minutes=minutes)))
    _db(lambda: old_then_new(-10))
    assert _refusal("autoreply", 31) == "awaiting_new_message"
    _db(lambda: old_then_new(1))
    assert _refusal("autoreply", 31) is None


def _set_mode(fid, mode, *, at=None):
    async def write():
        async with get_session() as s:
            row = await s.get(FanReplyControl, (A, fid))
            when = at or datetime.utcnow()
            if row is None:
                s.add(FanReplyControl(account_id=A, fan_id=fid, mode=mode, version=1, changed_at=when))
            else:
                row.mode, row.version, row.changed_at = mode, row.version + 1, when
    _db(write)


def _wire(sent, label):
    check = of_client.PRE_DISPATCH.get()
    if check is not None and (why := check()):
        raise of_client.OFDispatchRefused(why)
    sent.append(label)
    return {"id": len(sent)}


def case_a_stop_committed_after_the_entry_check_still_stops_the_wire():
    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=51), Fan(account_id=A, fan_id=52)])
    _db(seed)
    sent = []

    def flip_then_send():
        _set_mode(51, "human")
        return _wire(sent, "dm")
    try:
        send_ops.automated_sync(A, "autoreply", 51, "a1", flip_then_send)
    except send_ops.SendRefused as e:
        assert e.detail["error"] == "reply_control" and e.detail["reason"] == "human_only", e.detail
        assert send_ops.skip_fan(e) == "reply_control" and send_ops.pre_wire(e)
    else:
        raise AssertionError("sent after Human only")
    assert sent == []
    assert send_ops.automated_sync(A, "autoreply", 52, "a1", lambda: _wire(sent, "ok")) == {"id": 1}
    assert of_client.PRE_DISPATCH.get() is None


def case_a_media_retry_after_pacing_is_checked_again():
    async def seed():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=53))
    _db(seed)
    sent = []
    rejected = of_client.OFAPIError("media")
    rejected.response = SimpleNamespace(status_code=400, json=lambda: {"errors": {"mediaFiles": ["gone"]}})

    class Client:
        account_id = A

        def send_message(self, fan_id, text, *, media_files=(), **_kw):
            if media_files:
                _set_mode(53, "human")
                raise rejected
            return _wire(sent, text)

    async def no_wait(*_a, **_k):
        return None

    async def go():
        return await send_ops.automated(A, "followup", 53, "c1", lambda: send_dropping_bad_media(
            Client(), 53, "hi", [7], send_purpose="gated"))
    with patch.object(dm_rate, "turn", no_wait):
        try:
            asyncio.run(go())
        except send_ops.SendRefused as e:
            assert e.detail["reason"] == "human_only", e.detail
        else:
            raise AssertionError("text-only retry sent after Human only")
    assert sent == []


def case_a_stale_turn_stays_stopped_when_a_newer_message_arrives_after_resume():
    async def seed():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=54))
    _db(seed)
    turn_at = datetime.utcnow() - timedelta(minutes=10)
    _set_mode(54, "ai", at=datetime.utcnow() - timedelta(minutes=5))

    async def newer():
        async with get_session() as s:
            s.add(Message(account_id=A, fan_id=54, message_id=5401, direction="in", body="back",
                          created_at=datetime.utcnow()))
    _db(newer)
    sent = []
    try:
        send_ops.automated_sync(A, "full_ai_live", 54, "t1", lambda: _wire(sent, "stale"), inbound_at=turn_at)
    except send_ops.SendRefused as e:
        assert e.detail["reason"] == "awaiting_new_message", e.detail
    else:
        raise AssertionError("stale turn sent")
    assert send_ops.automated_sync(A, "full_ai_live", 54, "t2", lambda: _wire(sent, "fresh"),
                                   inbound_at=datetime.utcnow()) == {"id": 1}


def case_bot_masses_leave_out_stopped_fans_and_human_masses_keep_them():
    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=fid) for fid in (61, 62, 63)])
    _db(seed)
    _set_mode(61, "human")
    _set_mode(62, "rules")
    seen = {}

    class Stop(Exception):
        pass

    async def capture(account_id, **kw):
        seen[kind] = set(kw["excluded_users"])
        raise Stop

    async def no_gate(*_a, **_k):
        return None
    for kind in ("mass_premade", "some_new_bot", "send_mass_message", None):
        payload = {"included_users": [61, 62, 63], "text": "hi", "send_anchor": f"m-{kind}",
                   **({"automation_kind": kind} if kind else {})}
        with patch("audiences.resolve_mass_audience", capture), patch.object(send_mass_message, "mass_gate", no_gate), \
                patch.object(send_ops, "completed_automated", lambda *a, **k: None):
            try:
                asyncio.run(send_mass_message._run(A, payload, run_id=0))
            except Stop:
                pass
    for kind in ("mass_premade", "some_new_bot"):
        assert {61, 62} <= seen[kind] and 63 not in seen[kind], (kind, seen)
    assert not {61, 62, 63} & (seen[None] | seen["send_mass_message"]), seen


@contextlib.contextmanager
def _chatter_a():
    chatter = fx.login_chatter("chatter_a")
    owner_a = IDS["agency_a_owner"]
    employee = asyncio.run(employees.get_or_create_mirror_employee(
        IDS["chatter_a"], owner_a, display_name="chatter_a", color=None))

    async def unset():
        async with get_session() as s:
            await s.execute(delete(SettingsVersion).where(SettingsVersion.user_id == owner_a,
                                                          SettingsVersion.tab == "roles"))
            await s.execute(delete(UserSetting).where(UserSetting.user_id == owner_a, UserSetting.tab == "roles"))
    fx.store_blob(owner_a, "roles", {"assignments": {str(employee): "chatter"}})
    permission_cache.invalidate()
    try:
        yield chatter
    finally:
        _db(unset)
        permission_cache.invalidate()


def case_a_chatter_sets_human_or_rules_but_ai_needs_the_full_ai_opt_in():
    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=71), Fan(account_id=A, fan_id=72)])
    _db(seed)
    with _chatter_a() as chatter:
        got = chatter.get(path(A), params={"ids": "71"})
        assert got.status_code == 200, got.text
        assert got.json()["can_edit"] is True and got.json()["can_ai"] is False, got.json()
        assert read(A, 71)["71"]["mode"] == "rules"
        assert OWNER_A.get(path(A), params={"ids": "71"}).json()["can_ai"] is True
        with _guarded():
            assert change(A, "human", (71, 0), client=chatter).json() == {"changed": 1}
            assert change(A, "rules", (71, 1), client=chatter).json() == {"changed": 1}
            refused = change(A, "ai", (72, 0), client=chatter)
        assert refused.status_code == 403, refused.text
    assert read(A, 72)["72"]["version"] == 0


def case_hard_restrictions_keep_their_label_when_full_ai_is_off_or_human_only():
    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=81), Fan(account_id=A, fan_id=82), Blacklist(fan_id=81),
                       Blacklist(fan_id=82)])
    _db(seed)
    with _guarded():
        assert change(A, "human", (82, 0)).json() == {"changed": 1}
    with patch.object(full_ai_owner_io, "_off", lambda *_a: asyncio.sleep(0, "off_rule")):
        status = read(A, 81, 82)
    assert status["81"]["reason"] == "restricted" and status["82"]["reason"] == "restricted", status
    assert status["82"]["mode"] == "human", status


def case_ai_replies_route_keeps_the_split_inbox_and_the_account_clamp():
    chatter_id = IDS["chatter_a"]
    now = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            cfg = await s.get(AccountAiConfig, A)
            cfg.split_inbox_json = json.dumps({"group_count": 2, "assignments": {"91": 1, "92": 2},
                                               "chatter_groups": {chatter_id: 1}})
            for aid, fid in ((A, 91), (A, 92), (B, 93)):
                s.add(Chat(account_id=aid, fan_id=fid, last_message_id=fid, last_message_at=now))
                s.add(Message(account_id=aid, fan_id=fid, message_id=9000 + fid, direction="out", body="hey",
                              created_at=now - timedelta(minutes=1), automation_kind="full_ai_chat"))
    _db(seed)

    def fans(client, ids):
        got = client.get("/admin/chats/recent", params={"ai_replies": "true", "account_ids": ids, "limit": 50})
        assert got.status_code == 200, got.text
        return {(row["__accountId"], int(row["withUser"]["id"])) for row in got.json()["list"]}
    assert fans(OWNER_A, f"{A},{B}") == {(A, 91), (A, 92)}
    assert fans(OWNER_A, B) == set()
    with _chatter_a() as chatter:
        assert fans(chatter, f"{A},{B}") == {(A, 91)}


def case_migration_downgrade_leaves_twins_table_alone():
    mod = importlib.import_module("db.migrations.versions.20261214_0200_fan_reply_controls")
    dropped = []
    bind = SimpleNamespace()
    fake_op = SimpleNamespace(get_bind=lambda: bind, drop_table=dropped.append)
    inspected = SimpleNamespace(has_table=lambda _t: True)
    for revs, want in ((["0185_ndb_funnel_state_fan_index", mod.revision, mod.TWIN_REVISION], []),
                       (["0186_owner_token_access", mod.revision], ["fan_reply_controls"])):
        dropped.clear()
        script = SimpleNamespace(walk_revisions=lambda revs=revs: [SimpleNamespace(revision=r) for r in revs])
        with patch.object(mod, "op", fake_op), patch.object(mod, "context", SimpleNamespace(script=script)), \
                patch.object(mod.sa, "inspect", lambda _b: inspected):
            mod.downgrade()
        assert dropped == want, (revs, dropped)


_ENTRIES = {"automated", "automated_sync", "automated_begin", "dispatch", "reply_guard"}
_WRAP_ENTRIES = {"automated", "automated_sync"}
_UNGATED_OK = {"scheduled_send", "priority_mass", "mass_job", "feed_post", "story"}
_DYNAMIC = {("welcome_chatter_for_info.py", "kind"): {"welcome_chatter"},
            ("send_mass_message.py", "op_kind"): {*send_mass_message._OP_KIND.values(), "mass_job"}}
_NOT_TO_A_FAN = {"create_story"}
_AUTOMATIONS = Path(__file__).resolve().parents[1] / "automations"


def _name(node):
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


def _send_ops_entry(node, names=_ENTRIES):
    f = getattr(node, "func", None)
    return (isinstance(node, ast.Call) and isinstance(f, ast.Attribute) and f.attr in names
            and isinstance(f.value, ast.Name) and f.value.id == "send_ops")


def _client_sends():
    methods = {}
    for klass in reversed(of_client.OFClient.__mro__):
        for k, v in vars(klass).items():
            if inspect.isfunction(v):
                methods[k] = ast.parse(textwrap.dedent(inspect.getsource(v)))
    calls = {k: {_name(n) for n in ast.walk(t) if isinstance(n, ast.Call)} for k, t in methods.items()}
    tripwire = {k for k, t in methods.items() if any(
        isinstance(n, ast.Call) and ast.unparse(n.func) == "send_tripwire.check"
        and ast.literal_eval(n.args[0]) not in _NOT_TO_A_FAN for n in ast.walk(t))}
    sends = set(tripwire)
    while grown := {k for k, c in calls.items() if c & sends} - sends:
        sends |= grown
    wrapper = ast.parse((_AUTOMATIONS / "_send_failure.py").read_text())
    sends |= {n.name for n in wrapper.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
              and any(isinstance(c, ast.Call) and _name(c) in sends for c in ast.walk(n))}
    return sends


def _ungated_sends(tree, sends):
    parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    wraps = [n for n in ast.walk(tree) if _send_ops_entry(n, _WRAP_ENTRIES)]
    passed = {id(a) for w in wraps for a in [*w.args, *(k.value for k in w.keywords)]}
    passed_names = {a.id for w in wraps for a in [*w.args, *(k.value for k in w.keywords)] if isinstance(a, ast.Name)}

    def gated(node):
        while (node := parents.get(node)) is not None:
            if isinstance(node, ast.Lambda) and id(node) in passed:
                return True
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in passed_names:
                return True
            if isinstance(node, (ast.With, ast.AsyncWith)) and any(
                    isinstance(i.context_expr, ast.Call) and _send_ops_entry(i.context_expr, {"reply_guard"})
                    for i in node.items):
                return True
        return False
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _name(n) in sends and not gated(n)]


def _kinds(path, mod, node):
    arg = node.args[3] if node.func.attr == "dispatch" else node.args[1]
    if isinstance(arg, ast.Constant):
        return {arg.value}
    if isinstance(arg, ast.Name) and isinstance(getattr(mod, arg.id, None), str):
        return {getattr(mod, arg.id)}
    if isinstance(arg, ast.Attribute):
        return {eval(ast.unparse(arg), vars(mod))}  # noqa: S307
    return _DYNAMIC[(path.name, ast.unparse(arg))]


def case_sender_inventory_every_automation_send_crosses_the_reply_gate():
    sends = _client_sends()
    assert {"send_message", "post_message", "send_mass_message", "send_dropping_bad_media",
            "send_dropping_bad_media_sync"} <= sends, sends
    unchecked, ungated = [], set()
    for path in sorted(_AUTOMATIONS.glob("*.py")):
        if path.name == "_send_failure.py":
            continue
        tree = ast.parse(path.read_text())
        mod = importlib.import_module(f"automations.{path.stem}")
        unchecked += [f"{path.name}:{n.lineno}" for n in _ungated_sends(tree, sends)]
        for call in (n for n in ast.walk(tree) if _send_ops_entry(n)):
            ungated |= {k for k in _kinds(path, mod, call) if k in send_ops.NOT_REPLY_CONTROLLED}
    assert unchecked == [], unchecked
    assert ungated <= _UNGATED_OK, ungated - _UNGATED_OK
    assert {"mass_premade", "welcome_closing_ppv"} <= send_ops.REPLY_CONTROLLED
    assert "send_message" not in send_ops.REPLY_CONTROLLED and send_ops.reply_controlled("anything_new")


def case_two_agency_chatter_cannot_use_agency_a_grant_on_agency_b_controls_or_ai_replies():
    chatter = fx.login_chatter("chatter_ab")
    owner_a, owner_b = IDS["agency_a_owner"], IDS["agency_b_owner"]
    emp_a = asyncio.run(employees.get_or_create_mirror_employee(
        IDS["chatter_ab"], owner_a, display_name="chatter_ab", color=None))
    emp_b = asyncio.run(employees.get_or_create_mirror_employee(
        IDS["chatter_ab"], owner_b, display_name="chatter_ab", color=None))
    fx.store_blob(owner_a, "roles", {"assignments": {str(emp_a): "chatter"}})
    fx.store_blob(owner_b, "roles", {
        "roles": [{"id": "no-inbox", "name": "No Inbox", "scope": "self", "permissions": {"/": True}}],
        "assignments": {str(emp_b): "no-inbox"},
    })
    permission_cache.invalidate()
    try:
        assert chatter.get(path(A), params={"ids": "5"}).status_code == 200
        assert chatter.get(path(B), params={"ids": "5"}, headers={"x-account-id": A}).status_code == 403
        assert chatter.put(
            path(B), headers={"x-account-id": A},
            json={"mode": "human", "fans": [{"fan_id": "5", "version": 0}]},
        ).status_code == 403
        assert chatter.get(
            "/admin/chats/recent", params={"ai_replies": "true", "account_ids": B, "limit": 10},
            headers={"x-account-id": A},
        ).status_code == 403
        assert chatter.get(
            "/admin/chats/recent", params={"ai_replies": "true", "account_ids": f"{A},{B}", "limit": 10},
            headers={"x-account-id": A},
        ).status_code == 403
        assert chatter.get(
            "/admin/chats/recent", params={"ai_replies": "true", "account_ids": A, "limit": 10},
            headers={"x-account-id": A},
        ).status_code == 200
        assert chatter.get(
            "/admin/chats/recent", params={"ai_replies": "true", "account_ids": A, "limit": 10},
        ).status_code == 200
        assert chatter.get(
            "/admin/chats/recent", params={"ai_replies": "true", "account_ids": B, "limit": 10},
        ).status_code == 403
    finally:
        async def unset():
            async with get_session() as s:
                for uid in (owner_a, owner_b):
                    await s.execute(delete(SettingsVersion).where(
                        SettingsVersion.user_id == uid, SettingsVersion.tab == "roles"))
                    await s.execute(delete(UserSetting).where(
                        UserSetting.user_id == uid, UserSetting.tab == "roles"))
        _db(unset)
        permission_cache.invalidate()


def case_rule_scheduled_send_and_rule_mass_respect_reply_controls_while_composer_manual_passes():
    import automation_executor as ax
    from automations import scheduled_send

    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=111), Fan(account_id=A, fan_id=112)])
    _db(seed)
    _set_mode(111, "human")

    sent = []

    class FakeClient:
        def send_message(self, fan_id, text, **_kw):
            sent.append((fan_id, text))
            return {"id": 8800 + len(sent), "text": text}

    async def allow_audience(*_a, **_k):
        return True, None

    async def no_cooldown(*_a, **_k):
        return None

    async def no_attr(*_a, **_k):
        return None

    async def run_sched(payload, rule_id=None):
        tok = ax._current_rule_id.set(rule_id)
        try:
            with patch.object(ax, "_make_client", lambda _aid: FakeClient()), \
                    patch("audience_include.check_at_fire", allow_audience), \
                    patch.object(ax, "start_fan_cooldown", no_cooldown), \
                    patch.object(scheduled_send, "write_outbound_attribution", no_attr), \
                    patch.object(scheduled_send, "dm_refusal", lambda *a, **k: None), \
                    patch.object(scheduled_send, "fan_refusal", lambda *a, **k: None):
                return await scheduled_send.run(A, payload, run_id=1)
        finally:
            ax._current_rule_id.reset(tok)

    rule_res = asyncio.run(run_sched({"fan_id": 111, "text": "from rule", "send_anchor": "s-rule"}, rule_id=42))
    assert rule_res["status"] == "skipped" and rule_res["reason"] == "reply_control", rule_res
    assert sent == []
    forged_res = asyncio.run(run_sched(
        {"fan_id": 111, "text": "forged", "send_purpose": "manual", "send_anchor": "s-forged"}, rule_id=42))
    assert forged_res["status"] == "skipped" and forged_res["reason"] == "reply_control", forged_res
    assert sent == []
    manual_res = asyncio.run(run_sched(
        {"fan_id": 111, "text": "from chatter", "send_purpose": "manual", "send_anchor": "s-manual"}, rule_id=None))
    assert manual_res["status"] == "ok" and sent == [(111, "from chatter")], (manual_res, sent)

    class Stop(Exception):
        pass

    seen = {}

    async def capture(_aid, **kw):
        seen[label] = set(kw["excluded_users"])
        raise Stop

    async def no_gate(*_a, **_k):
        return None

    for label, rid in (("rule_mass", 55), ("manual_mass", None)):
        tok = ax._current_rule_id.set(rid)
        try:
            payload = {"included_users": [111, 112], "text": "hi", "send_anchor": f"rm-{label}"}
            with patch("audiences.resolve_mass_audience", capture), \
                    patch.object(send_mass_message, "mass_gate", no_gate), \
                    patch.object(send_ops, "completed_automated", lambda *a, **k: None):
                try:
                    asyncio.run(send_mass_message._run(A, payload, run_id=0))
                except Stop:
                    pass
        finally:
            ax._current_rule_id.reset(tok)
    assert 111 in seen["rule_mass"] and 112 not in seen["rule_mass"], seen
    assert 111 not in seen["manual_mass"], seen


def case_stale_turn_anchor_stays_blocked_even_after_newer_fan_message():
    async def seed():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=121))
    _db(seed)
    old_anchor = datetime.utcnow() - timedelta(minutes=10)
    _set_mode(121, "rules")

    async def add_newer():
        async with get_session() as s:
            changed_at = (await s.get(FanReplyControl, (A, 121))).changed_at
            s.add(Message(account_id=A, fan_id=121, message_id=9121, direction="in",
                          body="new msg", created_at=changed_at + timedelta(seconds=5)))
    _db(add_newer)
    fired = []
    try:
        send_ops.automated_sync(A, "autoreply", 121, "a-stale", lambda: fired.append(1) or {"id": 1},
                                inbound_at=old_anchor)
        raise AssertionError("stale anchor should remain blocked")
    except send_ops.SendRefused as e:
        assert e.detail["error"] == "reply_control" and e.detail["reason"] == "awaiting_new_message"
    assert fired == []
    assert send_ops.automated_sync(A, "autoreply", 121, "a-fresh", lambda: {"id": 2},
                                   inbound_at=datetime.utcnow() + timedelta(seconds=10)) == {"id": 2}


def case_synthetic_tip_does_not_resume_awaiting_fan_until_genuine_message():
    import fan_reply_control

    async def seed():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=131))
    _db(seed)
    _set_mode(131, "ai")

    async def add_tip():
        async with get_session() as s:
            changed_at = (await s.get(FanReplyControl, (A, 131))).changed_at
            s.add(Message(account_id=A, fan_id=131, message_id=6_000_000_000_000_131, direction="in",
                          body="Tipped $5", is_tip=True, created_at=changed_at + timedelta(seconds=5)))
    _db(add_tip)
    assert read(A, 131)["131"]["reason"] == "awaiting_new_message"
    assert 131 in asyncio.run(fan_reply_control.stopped_fans(A))
    assert _refusal("autoreply", 131) == "awaiting_new_message"
    tip_ts = datetime.utcnow() + timedelta(seconds=5)
    try:
        send_ops.automated_sync(A, "autoreply", 131, "tip-ts", lambda: {"id": 1}, inbound_at=tip_ts)
        raise AssertionError("tip-only timestamp must not bypass reply control")
    except send_ops.SendRefused as e:
        assert e.detail["reason"] == "awaiting_new_message", e.detail
    assert 131 in asyncio.run(fan_reply_control.stopped_anchors(A, {131: tip_ts}))
    try:
        send_ops.automated_sync(A, "followup", 131, "no-in", lambda: {"id": 1}, inbound_at=send_ops.NO_INBOUND)
        raise AssertionError("NO_INBOUND sentinel must stay blocked")
    except send_ops.SendRefused as e:
        assert e.detail["reason"] == "awaiting_new_message", e.detail

    async def add_text():
        async with get_session() as s:
            changed_at = (await s.get(FanReplyControl, (A, 131))).changed_at
            s.add(Message(account_id=A, fan_id=131, message_id=9131, direction="in",
                          body="hey again", is_tip=False, created_at=changed_at + timedelta(seconds=10)))
    _db(add_text)
    assert read(A, 131)["131"]["reason"] is None
    assert 131 not in asyncio.run(fan_reply_control.stopped_fans(A))
    assert _refusal("autoreply", 131) is None


def case_welcome_discount_and_sweep_preserve_human_only_and_require_anchor():
    from automations import pic_rating, wcfi_rate, welcome_chatter_for_info as wc

    assert inspect.signature(wc._send_closing_ppv).parameters["anchor_at"].default is inspect.Parameter.empty

    now = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=141, custom_fields=json.dumps({
                pic_rating.STATE_KEY: {
                    "close_at": (now - timedelta(hours=1)).isoformat(),
                    "rate_asked_at": (now - timedelta(minutes=30)).isoformat(),
                },
            })))
    _db(seed)
    _set_mode(141, "human")

    async def check_sweep():
        with patch.object(full_ai_owner_io, "_off", return_value="off_rule"):
            closed = await wcfi_rate.sweep(A, now, fan_ids=[141])
        assert closed == 0, closed
        async with get_session() as s:
            fan = await s.get(Fan, (A, 141))
            assert wcfi_rate.state_of(fan).get("done_at") is None
    _db(check_sweep)


def case_lifecycle_and_followup_and_purchase_followup_handle_stopped_fans():
    import automation_executor as ax
    from automations import lifecycle_messages, purchase_followup, send_followup

    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=151), Fan(account_id=A, fan_id=152)])
    _db(seed)
    _set_mode(151, "human")

    async def check_lifecycle_followup():
        with patch.object(lifecycle_messages.welcome_turn, "newest_worded_inbound", return_value=None), \
                patch.object(ax, "fan_on_cooldown", return_value=False), \
                patch.object(ax, "acquire_fan_lease", return_value=True), \
                patch.object(ax, "release_fan_lease", return_value=None), \
                patch("audience_include.audience_allows_fan", return_value=(True, None)), \
                patch.object(lifecycle_messages, "load_hard_skip_ids", return_value=set()):
            res = await lifecycle_messages.run_follow_up(
                A, "expired", {"fan_id": 151, "event": "e1", "step": 1,
                               "steps": [{"text": "hey", "delay_minutes": 60}], "anchor": None})
        assert res["status"] == "skipped" and res["reason"] == "reply_control", res
    _db(check_lifecycle_followup)

    llm_calls = []

    async def fake_llm(**_kw):
        llm_calls.append(1)
        return SimpleNamespace(content="hi")

    async def check_followup_zero_llm():
        now = datetime.utcnow()
        old = now - timedelta(hours=30)
        with patch.object(send_followup.llm_client, "llm_key_available", return_value=True), \
                patch.object(send_followup, "_load_eligible_fans", return_value=[{"fan_id": 151, "name": "F"}]), \
                patch.object(send_followup, "_load_last_message_times", return_value={151: {"in": old, "out": old}}), \
                patch.object(send_followup, "_load_state_for_fans", return_value={}), \
                patch.object(send_followup, "_load_bios", return_value={}), \
                patch.object(send_followup, "_load_excluded_fan_ids", return_value=set()), \
                patch("audience_include.filter_candidates", return_value=[151]), \
                patch.object(send_followup, "freed_chat", fake_llm):
            await send_followup.run(A, {}, run_id=1)
        assert llm_calls == [], llm_calls
    _db(check_followup_zero_llm)

    sent_pf = []

    class FakePFClient:
        def send_message(self, fid, text, **_kw):
            sent_pf.append(fid)
            return {"id": 9900 + fid, "text": text}

    async def check_purchase_followup_no_starvation():
        enabled_iso = (datetime.utcnow() - timedelta(days=1)).isoformat() + "Z"
        with patch.object(purchase_followup, "_LIMIT", 1), \
                patch.object(purchase_followup, "_live_rule", return_value={
                    "enabled": True, "text": "thanks!", "enabled_at": enabled_iso, "delay_minutes": 0,
                }), patch.object(purchase_followup, "reads_native_automations", return_value=False), \
                patch.object(purchase_followup, "_purchases", return_value={151: [1], 152: [2]}), \
                patch.object(purchase_followup, "_claimed", return_value=set()), \
                patch.object(purchase_followup, "_thanked_recently", return_value=set()), \
                patch.object(purchase_followup, "load_hard_skip_ids", return_value=set()), \
                patch("audience_include.filter_candidates", return_value=[151, 152]), \
                patch.object(purchase_followup, "_claim", lambda _a, _f, p, silent=False: asyncio.sleep(0, p)), \
                patch.object(ax, "fan_on_cooldown", return_value=False), \
                patch.object(ax, "acquire_fan_lease", return_value=True), \
                patch.object(ax, "release_fan_lease", return_value=None), \
                patch.object(ax, "start_fan_cooldown", return_value=None), \
                patch.object(ax, "_make_client", lambda _a: FakePFClient()), \
                patch.object(purchase_followup, "write_outbound_attribution", return_value=None):
            res = await purchase_followup.run(A, {}, run_id=1)
        assert res["sent"] == 1 and sent_pf == [152], (res, sent_pf)
    _db(check_purchase_followup_no_starvation)

    async def check_lifecycle_discount_stopped_before_write():
        discounted = []

        class FakeLifeClient:
            def set_subscription_discount(self, fid, pct, months):
                discounted.append((fid, pct, months))
                return {}

            def send_message(self, *_a, **_k):
                raise AssertionError("stopped fan must not receive lifecycle DM")

        with patch.object(lifecycle_messages, "_live_rule", return_value={
            "enabled": True, "enabled_at": (datetime.utcnow() - timedelta(days=1)).isoformat() + "Z",
            "messages": [{"delay_hours": 0, "text": "come back", "discount": {"percent": 20, "months": 1}}],
        }), patch.object(lifecycle_messages, "reads_native_automations", return_value=False), \
                patch.object(lifecycle_messages, "refresh_roster", return_value={}), \
                patch.object(lifecycle_messages, "_roster_events", return_value={151: "ev1"}), \
                patch.object(lifecycle_messages, "_claimed", return_value=set()), \
                patch.object(lifecycle_messages, "load_hard_skip_ids", return_value=set()), \
                patch("audience_include.filter_candidates", return_value=[151]), \
                patch.object(ax, "_make_client", lambda _a: FakeLifeClient()):
            res = await lifecycle_messages.sweep(A, lifecycle_messages.EXPIRED, {})
        assert res["sent"] == 0 and discounted == [], (res, discounted)
    _db(check_lifecycle_discount_stopped_before_write)


def case_read_controls_checks_usd_ledger_once_per_batch_and_assistant_uses_genuine_inbound():
    import assistant_fan_pack
    import platforms

    async def seed():
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=161), Fan(account_id=A, fan_id=162), Fan(account_id=A, fan_id=163)])
    _db(seed)
    calls = []
    orig = platforms.usd_ledger

    def counted(aid):
        calls.append(aid)
        return orig(aid)

    with patch.object(platforms, "usd_ledger", counted):
        read(A, 161, 162, 163)
    assert calls == [A], calls

    _set_mode(161, "ai")

    async def check_pack():
        async with get_session() as s:
            changed_at = (await s.get(FanReplyControl, (A, 161))).changed_at
            s.add_all([
                Message(account_id=A, fan_id=161, message_id=9161, direction="in", body="hi",
                        created_at=changed_at + timedelta(seconds=5)),
                Message(account_id=A, fan_id=161, message_id=9162, direction="out", body="hey",
                        created_at=changed_at + timedelta(seconds=10)),
            ])
        async with get_session() as s:
            fan = await s.get(Fan, (A, 161))
        rows = [
            SimpleNamespace(direction="out", automation_kind=None, created_at=changed_at + timedelta(seconds=10),
                            message_id=9162, is_unsent=False, is_tip=False),
            SimpleNamespace(direction="in", automation_kind=None, created_at=changed_at + timedelta(seconds=5),
                            message_id=9161, is_unsent=False, is_tip=False),
        ]
        ev = await assistant_fan_pack._full_ai(A, fan, rows, [(True, '{"mode":"live"}')])
        assert ev.stop != "awaiting_new_message", ev
    _db(check_pack)


_harness.run()
