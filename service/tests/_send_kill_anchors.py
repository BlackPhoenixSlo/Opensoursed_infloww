from __future__ import annotations

import contextlib
import sqlite3
from collections import Counter
from unittest.mock import patch

from fastapi import HTTPException

import _harness
import _send_kill as sk
import _send_kill_cell as cell
import _send_kill_chat
import _send_kill_http
import _send_kill_jobs
import _send_kill_markers

ANCHORED = ("mass_premade", "mass_job", "scheduled_send", "priority_mass", "lifecycle_initial", "lifecycle",
            "funnel", "full_ai_live", "full_ai_ppv", "send_welcome", "feed_post", "story", "autoreply", "nudge",
            "purchase_followup", "followup", "welcome_chatter")
ONE_SHOT = ("scheduled_send", "mass_job", "mass_premade", "feed_post", "story")
_ALL = {d.kind: d for d in (*_send_kill_http.DRIVERS, *_send_kill_jobs.DRIVERS, *_send_kill_markers.DRIVERS,
                            *_send_kill_chat.DRIVERS)}
Check = cell.Check


class _WireHttp:

    def __init__(self, wire: sk.Wire, at_accept=None):
        self.wire = wire
        self.at_accept = at_accept
        self.sends: list[str | None] = []

    def request(self, method, url, json=None, headers=None, timeout=None):
        import send_tripwire
        if not sk._is_send(method, url):
            return cell.Resp(200, {}, url)
        budget = send_tripwire.budget()
        self.sends.append(budget.op_id if budget else None)
        if self.at_accept and self.wire.armed and self.wire.cut == "accepted":
            self.at_accept()
        return cell.Resp(200, self.wire.hit(f"{method} {url.split('/api2/v2')[-1]}", json), url)

    def get(self, url, headers=None, timeout=None):
        return cell.Resp(200, {}, url)


def _real(of: sk.WireOF, http: _WireHttp):
    c = cell.client(http)
    c.account_id = of.account_id
    return c


@contextlib.contextmanager
def _real_sends(http: _WireHttp):
    def via(name):
        def send(self, *a, **kw):
            res = getattr(_real(self, http), name)(*a, **kw)
            if name == "send_message":
                self.sent.append({"fan_id": int(a[0]), "text": a[1] if len(a) > 1 else kw.get("text"), **kw})
            return res
        return send
    with contextlib.ExitStack() as stack:
        for name in ("send_message", "schedule_message", "schedule_mass_message", "send_mass_message",
                     "publish_schedule", "create_post", "create_story"):
            stack.enter_context(patch.object(sk.WireOF, name, via(name)))
        yield


def _repend(job: int) -> None:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        c.execute("UPDATE scheduled_jobs SET status='pending', run_at=datetime('now','-1 minute') WHERE id=?", (job,))
        c.commit()


def ops(aid: str) -> list[tuple[str, str, str, int]]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        try:
            return [tuple(r) for r in c.execute(
                "SELECT op_id, kind, state, attempts FROM send_ops WHERE account=? ORDER BY created_at, op_id",
                (aid,))]
        except sqlite3.OperationalError:
            return []


def _spy_outcomes(seen: list):
    import automation_executor as ax
    from automations import welcome_chatter_for_info as wcfi
    real_run, real_fold = ax.run_once, wcfi._fold

    async def run_once(*a, **kw):
        out = await real_run(*a, **kw)
        seen.append(out.get("reason") if isinstance(out, dict) else None)
        return out

    def fold(tally, skips, out):
        seen.append(out.kind)
        return real_fold(tally, skips, out)
    return patch.object(ax, "run_once", run_once), patch.object(wcfi, "_fold", fold)


async def _rebatch(ctx) -> None:
    from datetime import datetime, timedelta
    from db.engine import get_session
    from db.models import Message
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        c.execute("DELETE FROM purchase_followup_claims WHERE account_id=?", (ctx["aid"],))
        c.commit()
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Message(account_id=ctx["aid"], fan_id=ctx["fan"], message_id=ctx["bought"] + 1, direction="out",
                      body="another locked set", price_cents=1000, is_paid=True,
                      purchased_at=now - timedelta(minutes=2), created_at=now - timedelta(minutes=5)))


async def run(kind: str, cut: str, between=None) -> dict:
    d = _ALL[kind]
    aid = f"sa_{kind}_{cut}" + ("" if between is None else f"_{between.__name__.strip('_')}")
    at_kill: dict = {}
    wire = sk.Wire(cut, lambda: at_kill.setdefault("ops", ops(aid)) is not None)
    http = _WireHttp(wire, lambda: at_kill.setdefault("ops", ops(aid)))
    seen: list = []
    refusals: list = []

    async def step(fn, probe_update: bool = False):
        spies = _spy_outcomes(seen)
        with contextlib.ExitStack() as stack:
            for s in (sk._install(ctx), _real_sends(http), *spies):
                stack.enter_context(s)
            if probe_update:
                stack.enter_context(sk._cut_after_update(wire, lambda: d.post_update(ctx)))
            try:
                return await sk._maybe(fn, ctx)
            except HTTPException as e:
                refusals.append(e.detail.get("error") if isinstance(e.detail, dict) else e.detail)
                return False

    with cell.cells(accounts=f"onlyfans:{aid}"):
        cell.restart()
        ctx = await d.setup(aid, wire)
        await step(d.first, probe_update=cut == "after_update" and callable(d.post_update))
        first = {"ops": ops(aid), "killed_at": wire.killed_at, "accepts": len(wire.accepts)}
        cell.restart()
        await sk.restart(aid)
        restarted = ops(aid)
        sk.let_time_pass(aid)
        if between is not None:
            await between(ctx)
        if cut == "rerun":
            _repend(ctx["job"])
            await step(d.first)
        else:
            await step(d.tick)
            if d.resend is not None:
                await step(d.resend)
    by_op = Counter(http.sends)
    return {"first": first, "at_kill": at_kill.get("ops"), "restarted": restarted, "final": ops(aid),
            "accepts": len(wire.accepts), "wire_sends": len(http.sends), "by_op": dict(by_op),
            "outcomes": seen, "refusals": refusals}


def _states(rows) -> list[str]:
    return [r[2] for r in rows or []]


def _ids(rows) -> set[str]:
    return {r[0] for r in rows or []}


def _all_sent_once(r: dict) -> bool:
    rows = r["final"]
    return bool(rows) and _states(rows) == ["sent"] * len(rows) and r["accepts"] == len(rows) \
        and all(row[3] == 1 for row in rows)


def _ok_anchored(kind: str, got: dict[str, dict]) -> list[Check]:
    clean, pre, acc, upd = (got[c] for c in ("clean", "pre_write", "accepted", "after_update"))
    one_op_each = all(None not in r["by_op"] and max(r["by_op"].values(), default=0) <= 1 for r in got.values())
    return [
        (f"{kind}: clean run = 1 accept + 1 sent row per part", _all_sent_once(clean), clean),
        (f"{kind}: kill after claim finds the anchored claim saved; rerun maps to it, 0 accepts",
         pre["first"]["killed_at"] == "pre_write" and _states(pre["at_kill"])[-1:] == ["claimed"]
         and "uncertain" in _states(pre["final"]) and "claimed" not in _states(pre["final"])
         and _ids(pre["final"]) == _ids(pre["at_kill"])
         and pre["accepts"] == _states(pre["at_kill"]).count("sent"), pre),
        (f"{kind}: kill after accept → uncertain, rerun replays nothing, ≤1 accept per op",
         acc["first"]["killed_at"] == "accepted" and _states(acc["at_kill"])[-1:] == ["claimed"]
         and "uncertain" in _states(acc["final"]) and "claimed" not in _states(acc["final"])
         and _ids(acc["final"]) == _ids(acc["at_kill"])
         and acc["accepts"] == _states(acc["at_kill"]).count("sent") + 1, acc),
        (f"{kind}: kill after the durable update → sent, rerun sends 0 more", _all_sent_once(upd), upd),
        (f"{kind}: every wire send carried its op, each op ≤1 accept", one_op_each,
         {c: r["by_op"] for c, r in got.items()}),
    ]


async def run_all(kinds=ANCHORED) -> list[Check]:
    checks: list[Check] = []
    for kind in kinds:
        got = {cut: await run(kind, cut) for cut in ("clean", "pre_write", "accepted", "after_update")}
        checks += _ok_anchored(kind, got)
        if kind in ONE_SHOT:
            again = await run(kind, "rerun")
            checks.append((f"{kind}: finished job run again replays its saved anchor, 0 more accepts",
                           _all_sent_once(again) and again["wire_sends"] == 1, again))
    if "purchase_followup" in kinds:
        again = await run("purchase_followup", "accepted", _rebatch)
        checks.append(("purchase_followup: claims given back + a newer purchase → same op (smallest id), 0 more accepts",
                       again["accepts"] == 1 and _states(again["final"]) == ["uncertain"], again))
    for kind in ("autoreply", "welcome_chatter"):
        if kind in kinds:
            checks.append(await no_regeneration(kind))
    if "welcome_chatter" in kinds:
        checks += await uncertain_bubble_holds()
        checks.append(await hold_during_welcome_batch())
    import send_ops
    checks.append(("all anchored automation kinds have an explicit capability",
                   set(ANCHORED) <= send_ops.CAPABILITY.keys(),
                   {"missing": sorted(set(ANCHORED) - send_ops.CAPABILITY.keys())}))
    return checks


async def uncertain_bubble_holds() -> list[Check]:
    from datetime import datetime
    import send_ops
    from db.engine import get_session
    from db.models import Message

    d = _ALL["welcome_chatter"]
    aid = "sa_wcfi_held"
    wire = sk.Wire("accepted", None)
    http = _WireHttp(wire)
    seen: list = []

    async def tick():
        with contextlib.ExitStack() as stack:
            for s in (sk._install(ctx), _real_sends(http), *_spy_outcomes(seen)):
                stack.enter_context(s)
            await sk._maybe(d.first, ctx)
        sk.let_time_pass(aid)

    async def fan_writes(n: int):
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=ctx["fan"], message_id=ctx["fan"] * 100 + 50 + n,
                          direction="in", body=f"<p>u there? {n}</p>", created_at=datetime.utcnow()))

    with cell.cells(accounts=f"onlyfans:{aid}"):
        cell.restart()
        ctx = await d.setup(aid, wire)
        await tick()
        cell.restart()
        await sk.restart(aid)
        sk.let_time_pass(aid)
        held = ops(aid)
        await tick()
        await fan_writes(1)
        await tick()
        while_held = {"accepts": len(wire.accepts), "ops": ops(aid), "outcomes": list(seen)}
        resolved = len(held) == 1 and send_ops.resolve(aid, held[0][0], False, "test")
        await fan_writes(2)
        await tick()
        after = {"accepts": len(wire.accepts), "ops": ops(aid)}
    return [("welcome_chatter: uncertain bubble → same turn and the fan's next turn send 0 more",
             _states(held) == ["uncertain"] and while_held["accepts"] == 1
             and _states(while_held["ops"]) == ["uncertain"], while_held),
            ("welcome_chatter: resolved → the fan's next turn sends once (text + its due first GIF)",
             resolved and after["accepts"] == 3
             and _states(after["ops"]) == ["resolved_not_sent", "sent", "sent"], after)]


async def no_regeneration(kind: str) -> Check:
    import automation_executor as ax
    import llm_client
    import send_ops

    aid = f"sa_{kind}_no_regeneration"
    wire = sk.Wire("clean", None)
    http = _WireHttp(wire)
    lane = "autoreply" if kind == "autoreply" else "welcome_chatter_for_info"
    with cell.cells(accounts=f"onlyfans:{aid}"):
        cell.restart()
        ctx = await _ALL[kind].setup(aid, wire)
        fan = str(ctx["fan"])
        if kind == "autoreply":
            send_ops.begin("onlyfans", aid, "held", "composer", fan, "digest")
            expected = "fan_held"
        else:
            anchor = f"wcfi:{fan}:{int(fan) * 100 + 1}"
            platform, op, _, dig = send_ops._automated_op(aid, kind, fan, anchor, 0, None)
            send_ops.dispatch(platform, aid, op, kind, fan, dig, lambda: {"id": 1001})
            expected = "turn_started"

        async def generate(**_kw):
            raise AssertionError("an LLM call reached a turn that cannot send")

        with sk._install(ctx), _real_sends(http), patch.object(llm_client, "chat", generate):
            result = await ax.run_once(aid, lane, payload={})
    observed = result.get("reason") if kind != "autoreply" else "fan_held" if result.get("fan_held") == 1 else None
    return (f"{kind}: {expected} before generation", observed == expected and not http.sends, result)


async def hold_during_welcome_batch() -> Check:
    from types import SimpleNamespace

    import automation_executor as ax
    import llm_client
    import send_ops
    from db.engine import get_session
    from db.models import Fan

    aid = "sa_welcome_chatter_mid_batch_hold"
    wire = sk.Wire("clean", None)
    http = _WireHttp(wire)
    llm_fans = []
    with cell.cells(accounts=f"onlyfans:{aid}"):
        cell.restart()
        ctx = await _ALL["welcome_chatter"].setup(aid, wire)
        first, second = ctx["fan"], ctx["fan"] + 1
        async with get_session() as s:
            s.add(Fan(account_id=aid, fan_id=second, of_display_name="Tom", lifetime_spend_cents=0))
        await _send_kill_chat._msgs(aid, second, [("out", "hey babe", 30), ("in", "hi! how are you", 29)])

        async def generate(*, fan_id, response_format=None, **_kw):
            if not llm_fans and fan_id == first:
                send_ops.begin("onlyfans", aid, "held", "composer", str(second), "digest")
            llm_fans.append(fan_id)
            reply = "{}" if response_format else _send_kill_chat._WCFI_REPLY
            return SimpleNamespace(content=reply, call_id=1)

        with sk._install(ctx), _real_sends(http), patch.object(llm_client, "chat", generate):
            result = await ax.run_once(aid, "welcome_chatter_for_info", payload={})
    sent = [msg["fan_id"] for msg in ctx["of"].sent]
    return ("welcome_chatter: a mid-batch hold skips the next fan before generation",
            set(llm_fans) == {first} and sent == [first]
            and result.get("candidates") == 2 and result.get("fan_held") == 1,
            {"llm_fans": llm_fans, "sent": sent, "result": result})


class _Every:
    def __contains__(self, kind) -> bool:
        return True


def _mutant(name: str):
    import uuid
    import send_ops
    real_op = send_ops._automated_op

    def fresh(account, kind, target, anchor, part, body):
        return real_op(account, kind, target, uuid.uuid4().hex, part, body)
    if name == "anchor_per_run":
        return cell._patches((send_ops, "_automated_op", fresh), (send_ops, "MANUAL", _Every()),
                             (send_ops, "held_targets", lambda account: set()))
    raise ValueError(name)


MUTANTS = {
    "anchor_per_run": ("scheduled_send: finished job run again replays its saved anchor, 0 more accepts",
                       "send_welcome: kill after accept → uncertain, rerun replays nothing, ≤1 accept per op",
                       "feed_post: finished job run again replays its saved anchor, 0 more accepts",
                       "story: finished job run again replays its saved anchor, 0 more accepts",
                       *(f"{k}: kill after accept → uncertain, rerun replays nothing, ≤1 accept per op"
                         for k in ("autoreply", "nudge", "welcome_chatter")),
                       "welcome_chatter: uncertain bubble → same turn and the fan's next turn send 0 more",
                       "purchase_followup: claims given back + a newer purchase → same op (smallest id), 0 more accepts"),
}


def run_mutant(name: str) -> int:
    import asyncio
    if not MUTANTS.get(name):
        return 2

    async def go():
        with _mutant(name):
            return await run_all()
    checks = asyncio.run(go())
    if not set(MUTANTS[name]) <= {label for label, _, _ in checks}:
        return 1
    failed = cell.report(checks)
    green = [c for c in MUTANTS[name] if c not in failed]
    print(f"--break {name}: {len(MUTANTS[name]) - len(green)}/{len(MUTANTS[name])} own checks red"
          + (f"; still green: {green}" if green else ""))
    return 0 if not green else 1
