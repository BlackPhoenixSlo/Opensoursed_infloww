#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402

from automations._fan_notes import (  # noqa: E402
    DEFAULT_FAN_NOTE, build_facts_note, is_manual_note, mark_note_unpushed, note_template,
)
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, FanProfile, User, UserAccount, UserSetting  # noqa: E402


def _old_build_facts_note(facts, max_len=200, short_bio=""):
    f = facts or {}
    events = ""
    try:
        ev = json.loads(f.get("recent_events") or "[]")
        if isinstance(ev, list):
            events = "; ".join(str(x).strip() for x in ev if str(x).strip())
    except (json.JSONDecodeError, TypeError):
        events = (f.get("recent_events") or "").strip().strip("[]")
    out, used = [], 0
    for label, val in (("Recent", events), ("Intr", f.get("hobbies", "")), ("Job", f.get("job", "")),
                       ("Rel", f.get("relationship", "")), ("Kinks", f.get("fetishes", ""))):
        val = (val or "").strip()
        if not val:
            continue
        piece = f"{label}: {val}"
        add = (1 if out else 0) + len(piece)
        if used + add > max_len:
            continue
        out.append(piece)
        used += add
    if (short_bio or "").strip():
        out.append(short_bio.strip())
    return "\n".join(out)[:max_len]


FULL = {"recent_events": '["new job", "puppy"]', "hobbies": "gaming", "job": "Dev",
        "relationship": "single", "fetishes": "feet", "his_age": "34", "real_name": "Bob",
        "home_city": "Austin", "home_country": "US"}

GOLDEN = [
    ({}, 200, ""),
    (FULL, 200, ""),
    (FULL, 200, "likes cars"),
    (FULL, 30, "bio"),
    ({"recent_events": "not json [x]"}, 200, ""),
    ({"recent_events": '"str"', "job": "  "}, 200, ""),
    ({"recent_events": "[]", "hobbies": "x" * 250, "job": "Dev"}, 200, ""),
    (FULL, 2000, "b" * 300),
]


def case_default_template_is_byte_identical_to_old_output():
    for facts, cap, bio in GOLDEN:
        want = _old_build_facts_note(facts, cap, bio)
        assert build_facts_note(facts, cap, short_bio=bio) == want, (facts, cap)
        assert build_facts_note(facts, cap, short_bio=bio, template=DEFAULT_FAN_NOTE) == want, (facts, cap)


def case_custom_template_keeps_agency_order_and_labels():
    tpl = "Name:\nAGE:\nWork:\nOthers:\nInterests:\nCity:\nnationality:"
    got = build_facts_note(FULL, template=tpl)
    assert got == "Name: Bob\nAGE: 34\nWork: Dev\nInterests: gaming\nCity: Austin\nnationality: US", got


def case_unknown_and_empty_lines_are_dropped_and_cap_holds():
    assert build_facts_note({"job": "Dev"}, template="Others:\nAge:\nJob:\n\nNotes:") == "Job: Dev"
    got = build_facts_note({**FULL, "hobbies": "h" * 196}, template="Intr:\nJob:")
    assert got == "Job: Dev", got
    assert len(build_facts_note({**FULL, "fetishes": "k" * 500}, template="Kinks:\nJob:")) <= 200


def case_duplicate_alias_fills_once():
    assert build_facts_note({"job": "Dev"}, template="Job:\nWork:") == "Job: Dev"


def case_is_manual_note_table():
    rows = [
        ("", "", None, False),
        ("  ", "x", None, False),
        ("Job: Dev", "Job: Dev", None, False),
        ("Job: Dev ", "Job: Dev", None, False),
        (DEFAULT_FAN_NOTE, "", None, False),
        ("Age:\nOthers:", "", "Age:\nOthers:", False),
        ("Recent:\n\nKinks:  ", "", None, False),
        ("my own words", "", None, True),
        ("Job: Dev\nOthers: tall", "Job: Dev", None, True),
        ("Job: Chef", "Job: Dev", None, True),
    ]
    for cur, applied, tpl, want in rows:
        assert is_manual_note(cur, applied, tpl) is want, (cur, applied, tpl)


async def _seed_agency(uid: str, aid: str, blob: dict | None) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        s.add(User(id=uid, username=uid, password="x"))
        await s.flush()
        s.add(UserAccount(user_id=uid, account_id=aid))
        if blob is not None:
            s.add(UserSetting(user_id=uid, tab="messaging", config_json=json.dumps(blob)))


async def case_note_template_reads_agency_default_or_falls_back():
    await _seed_agency("u_nt_a", "acc_nt_a", {"default_fan_note": "Age:\nJob:"})
    await _seed_agency("u_nt_b", "acc_nt_b", {"ai_translation": True})
    await _seed_agency("u_nt_c", "acc_nt_c", {"default_fan_note": "   "})
    assert await note_template("acc_nt_a") == "Age:\nJob:"
    assert await note_template("acc_nt_b") == DEFAULT_FAN_NOTE
    assert await note_template("acc_nt_c") == DEFAULT_FAN_NOTE
    assert await note_template("acc_nt_none") == DEFAULT_FAN_NOTE
    await _seed_agency("u_nt_0", "acc_nt_d", {"ai_translation": True})
    await _seed_agency("u_nt_1", "acc_nt_d", {"default_fan_note": "City:"})
    assert await note_template("acc_nt_d") == "City:", "a second owner's saved layout must win over an unset first"


async def case_layout_facts_mark_the_note_due_only_when_the_layout_uses_them():
    await _seed_agency("u_nt_due", "acc_nt_due", {"default_fan_note": "Age:\nJob:"})
    async with get_session() as s:
        s.add(Account(id="acc_nt_plain"))
        for aid in ("acc_nt_due", "acc_nt_plain"):
            for fid in (1, 2, 3):
                s.add(FanProfile(account_id=aid, fan_id=fid, last_applied_notes="Age: 30"))
    async with get_session() as s:
        for aid in ("acc_nt_due", "acc_nt_plain"):
            await mark_note_unpushed(s, aid, 1, {"his_age"})
            await mark_note_unpushed(s, aid, 2, {"custom_nickname"})
            await mark_note_unpushed(s, aid, 3, {"home_city", "occupation"})

    async def due(aid, fid):
        async with get_session() as s:
            return (await s.get(FanProfile, (aid, fid))).last_applied_notes is None
    assert [await due("acc_nt_due", f) for f in (1, 2, 3)] == [True, False, True]
    assert [await due("acc_nt_plain", f) for f in (1, 2, 3)] == [False, False, True]


class _NoteOF:
    def __init__(self):
        self.notes: list[tuple[int, str]] = []

    def set_fan_note(self, user_id, note):
        self.notes.append((int(user_id), note))
        return {}


async def case_graduation_note_uses_agency_layout_and_never_overwrites_a_hand_edit():
    from automations.welcome_chatter_for_info import _push_notes
    aid = "acc_grad_layout"
    await _seed_agency("u_grad_layout", aid, {"default_fan_note": "Age:\nWork:"})
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=7801, his_age="29", occupation="Nurse", notes="Age:\nWork:"))
        s.add(Fan(account_id=aid, fan_id=7802, his_age="40", occupation="Chef", notes="likes calls, VIP"))
    fake = _NoteOF()
    for fid in (7801, 7802):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
        await _push_notes(fake, aid, fid, f)
    assert fake.notes == [(7801, "Age: 29\nWork: Nurse")], fake.notes
    async with get_session() as s:
        f1 = await s.get(Fan, (aid, 7801))
        f2 = await s.get(Fan, (aid, 7802))
    assert f1.notes == f1.applied_notes == "Age: 29\nWork: Nurse", (f1.notes, f1.applied_notes)
    assert f2.notes == "likes calls, VIP" and f2.applied_notes is None, (f2.notes, f2.applied_notes)


_harness.run(
    case_default_template_is_byte_identical_to_old_output,
    case_custom_template_keeps_agency_order_and_labels,
    case_unknown_and_empty_lines_are_dropped_and_cap_holds,
    case_duplicate_alias_fills_once,
    case_is_manual_note_table,
    case_note_template_reads_agency_default_or_falls_back,
    case_layout_facts_mark_the_note_due_only_when_the_layout_uses_them,
    case_graduation_note_uses_agency_layout_and_never_overwrites_a_hand_edit,
)
