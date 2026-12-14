from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from assistant_evidence import at, clean_label, humanize, usd

if TYPE_CHECKING:
    from automations.full_ai_owner_io import FansRead


class FullAiJob(NamedTuple):

    id: int
    status: str
    run_at: datetime | None
    created_at: datetime | None
    anchor_at: datetime | None
    tries: int
    last_error: str | None
    decided: bool = False


class FullAiDecision(NamedTuple):

    created_at: datetime | None
    anchor_at: datetime | None
    route: str
    status: str
    # Only FULL_AI_REPLY_KEYS: reply_json also carries her bubbles and fan_info, and no fan or creator word goes in this pack.
    reply: dict
    jev_error: str | None


FULL_AI_REPLY_KEYS = ("floor_reason", "dropped_reason", "stood_down", "cut",
                      "refusal", "offer_dropped", "attempts")


class FullAi(NamedTuple):

    off: str | None
    mode: str | None
    every_s: Any
    speed: str
    by_webhook: bool
    fans: Any
    fans_ok: bool
    spend_cents: int | None
    top_spend_cents: int
    stop: str | None
    audience_why: str | None
    jobs: list[FullAiJob]
    decisions: list[FullAiDecision]
    open_at: datetime | None
    open_due: datetime | None
    open_decided: bool
    fans_read: "FansRead | None" = None


# Presentation of full_ai_config.REPLY_SPEEDS (full_ai_test._SPEEDS draws them); a test pins the key set. Not
# imported: full_ai_config pulls the automation executor into this pure renderer.
_SPEED_WORDS = {"0-2m": "0-2 min", "0-15-60": "most near 15 min, none past 1h"}

FULL_AI_STOP = {
    "off_global": "the global switch FULL_AI_CHAT_OFF is on",
    "off_rule": "its rule is switched off",
    "off_mode": "its rule is not in Live mode",
    "human_only": "his reply control is Human only (no automation for him)",
    "awaiting_new_message": "his reply control was just switched back on; it waits for his next "
                            "message",
    "not_listed": "he is NOT on its Fans list (a fresh OnlyFans read; Fans "
                  "list line)",
    "hard_skip": "hard skip — blacklist, a hard skip_list reason / "
                 "unreachable, or a muted creator (rows above)",
    "audience": "outside the account's audience limits",
    "human": "a human answered him since his message",
    "human_of_app": "a human answered him in the OnlyFans app since his message",
    "funnel_walk": "an Auto Funnel walk is running for him",
    "top_spend": "his lifetime spend reached the top spend limit (left to "
                 "humans)",
}
_STOP_MALFORMED = "the Fans list's stored config is malformed, so nobody is listed"



def _speed(fa: FullAi) -> str:
    words = _SPEED_WORDS.get(fa.speed)
    return f"Reply speed {fa.speed}" + (f" ({words})" if words else "")


def _job_line(fa: FullAi, j: FullAiJob, now: datetime) -> str:
    msg = f"his message of {at(j.anchor_at)}" if j.anchor_at else "his message"
    if j.status == "running":
        return f"- Full AI queue: a reply to {msg} is RUNNING now (job {j.id})."
    retry = (f", busy retry {j.tries} — he was paused or held by another lane"
             if j.tries else "")
    if j.run_at is not None and j.run_at > now:
        return (f"- Full AI queue: QUEUED — a reply to {msg} is due "
                f"{at(j.run_at)} (job {j.id}, queued {at(j.created_at)}{retry})."
                f" Not a failure: it waits on {_speed(fa)}; when it runs it "
                "answers all his unanswered messages.")
    late = humanize(int((now - j.run_at).total_seconds() // 60)) if j.run_at else "?"
    return (f"- Full AI queue: a reply to {msg} was due {at(j.run_at)} and is "
            f"STILL PENDING {late} later (job {j.id}{retry}) — the queue has "
            "not run it.")


def _old_job(j: FullAiJob) -> str:
    bit = f"job {j.id} {j.status}, due {at(j.run_at)}"
    if j.anchor_at:
        bit += f", off his message of {j.anchor_at:%Y-%m-%d %H:%M:%S}"
    if j.last_error:
        bit += f", error '{clean_label(j.last_error)}'"
    if j.status == "done" and j.anchor_at and not j.decided:
        bit += (" — no decision row on that or a later message: it stood down before its "
                "Router, was busy 3 times, or found no open Turn (the reason is "
                "in the relay log only)")
    return bit


def _why(d: FullAiDecision) -> str:
    r, bits = d.reply, []
    if d.route == "no_send":
        bits.append("the Router chose no_send")
    for key, label in (("stood_down", "stood down"), ("cut", "cut")):
        v = r.get(key)
        if isinstance(v, dict):
            bits.append(f"{label} at {clean_label(str(v.get('check')))}: "
                        f"{clean_label(str(v.get('reason')))}")
    for key, label in (("floor_reason", "floor"), ("dropped_reason", "dropped"),
                       ("refusal", "sell refused"),
                       ("offer_dropped", "offer dropped")):
        if r.get(key):
            bits.append(f"{label} '{clean_label(str(r[key]))}'")
    tries = [a for a in r.get("attempts") or [] if isinstance(a, dict)]
    if d.status == "failed" and tries and not any(a.get("outcome") == "ok" for a in tries):
        bits.append("every Writer failed: " + ", ".join(
            f"{clean_label(str(a.get('writer')))} {clean_label(str(a.get('outcome')))}"
            for a in tries[:4]))
    if d.jev_error:
        bits.append(f"Router error '{clean_label(d.jev_error)}'")
    if d.status == "unconfirmed":
        bits.append("a run died mid-send; a bubble may be on OnlyFans unseen, "
                    "never re-sent")
    return (" — " + "; ".join(bits)) if bits else ""


def _full_ai_rows(fa: FullAi) -> list[str]:
    now = datetime.utcnow()
    live = [j for j in fa.jobs if j.status in ("pending", "running")]
    out = [_job_line(fa, j, now) for j in live[:1]]
    rest = [j for j in fa.jobs if j not in live[:1]]
    if rest:
        out.append("- Full AI earlier jobs for him: "
                   + "; ".join(_old_job(j) for j in rest) + ".")
    if not fa.jobs:
        out.append("- Full AI queue: no job for him in the last 48h.")
    if fa.decisions:
        out.append("- Full AI decisions (live, newest first; a stand-down "
                   "before its Router leaves no row): "
                   + "; ".join(
                       f"{at(d.created_at)} for his message of "
                       + (f"{d.anchor_at:%Y-%m-%d %H:%M:%S}" if d.anchor_at else "?")
                       + f": {d.route}, {d.status}{_why(d)}"
                       for d in fa.decisions) + ".")
    else:
        out.append("- Full AI decisions: none live — it has never run a Turn "
                   "for him.")
    return out


def _full_ai_state(fa: FullAi) -> list[str]:
    if fa.off == "off_global":
        return ["- Full AI Chat: OFF on every creator — the global switch "
                "FULL_AI_CHAT_OFF is on. It answers nobody."]
    if fa.off == "off_rule":
        return ["- Full AI Chat: OFF — its rule is switched off. It answers "
                "nobody."]
    if fa.off is not None:
        return [f"- Full AI Chat: not Live — its rule is in old "
                f"{fa.mode or 'Shadow'} mode: records what it would do, sends "
                "nothing."]
    out = [f"- Full AI Chat: LIVE; {_speed(fa)}; "
           + ("his DM queues the reply at that speed" if fa.by_webhook
              else "reply_by_webhook off: only the sweep queues replies")
           + f"; its sweep re-checks every {fa.every_s}s."]
    pending = any(j.status in ("pending", "running") for j in fa.jobs)
    if fa.open_at is not None and not fa.open_decided and not pending:
        due = fa.open_due
        when = ("has no readable due time" if due is None
                else f"is due {at(due)}" if due > datetime.utcnow()
                else f"was due {at(due)}")
        out.append(f"- Full AI: his message of {at(fa.open_at)} is UNANSWERED "
                   f"with NOTHING QUEUED — no decision row, no pending job. By "
                   f"Reply speed it {when}; the sweep queues a due message "
                   "unless he is paused / leased or the check below stops him.")
    out.append("- Full AI's own check on local rows: "
               + (_stop_words(fa) + " — it will not answer him"
                  if fa.stop else "nothing stops him")
               + f". Lifetime {'unknown' if fa.spend_cents is None else usd(fa.spend_cents)} vs top spend "
               + (usd(fa.top_spend_cents) if fa.top_spend_cents else "off") + "."
               + (f" Audience: {fa.audience_why}." if fa.audience_why else ""))
    return out


def _stop_words(fa: FullAi) -> str:
    if fa.stop == "not_listed" and not fa.fans_ok:
        return _STOP_MALFORMED
    return FULL_AI_STOP.get(fa.stop, fa.stop)


def _ago(seconds: float) -> str:
    return "<1m" if seconds < 60 else humanize(int(seconds // 60))


def _fans_line(fa: FullAi) -> str:
    if not fa.fans_ok:
        return "- Full AI Fans list: stored config is malformed — nobody is listed."
    inc, exc = fa.fans.get("include") or [], fa.fans.get("exclude") or []
    if not inc and not exc:
        return "- Full AI Fans list: every fan (nothing included or excluded)."
    head = (f"- Full AI Fans list: {len(inc)} include list(s), {len(exc)} exclude "
            "list(s).")
    r = fa.fans_read
    if r is not None and r.failed_age_s is not None:
        return (f"{head} The last OnlyFans read of the list FAILED "
                f"{_ago(r.failed_age_s)} ago — Full AI treated him as not listed "
                "then; its next read may succeed.")
    if r is None or r.listed is None or r.age_s is None:
        return (f"{head} Whether he is on them is NOT known here — read on "
                "OnlyFans at reply time; a failed read = not listed.")
    if r.fresh:
        return (f"{head} OnlyFans read {_ago(r.age_s)} ago: "
                + ("he IS on it." if r.listed else
                   "he is NOT on it — Full AI will not answer him."))
    return (f"{head} Last OnlyFans read {_ago(r.age_s)} ago said he was "
            + ("" if r.listed else "NOT ")
            + "on it; a fresh read at his next Turn may differ.")
