#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402

from automations import _fan_notes  # noqa: E402
from automations._fan_notes import (  # noqa: E402
    DEFAULT_FAN_NOTE, ai_note, build_facts_note, is_manual_note, mark_note_unpushed, note_template,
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


def case_label_split_matches_the_popup():
    rows = [
        (DEFAULT_FAN_NOTE, ["recent", "intr", "job", "rel", "kinks"], set()),
        ("Age:\nOthers:\nJOB:", ["age", "job"], {"others"}),
        ("Job:\nWork:", ["job"], {"work"}),
        ("\nJob:\nfree text\n  \n", ["job"], {"free text"}),
        ("Job:\njob:\nOthers:\nOthers:", ["job"], {"others"}),
        ("Notes\nAge", ["age"], {"notes"}),
        ("", [], set()),
    ]
    for tpl, ai, human in rows:
        got_ai, got_human = _fan_notes._split_labels(tpl)
        assert (list(got_ai), got_human) == (ai, human), tpl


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
        ("call him daddy:", "", None, True),
        ("Others:", "", None, True),
        ("Others:", "", "Job:\nOthers:", False),
        ("Job: Dev\nOthers: tall", "Job: Dev", "Job:\nOthers:", False),
        ("Others: tall\nJob: Dev", "Job: Dev\nOthers: short", "Job:\nOthers:", False),
        ("Job: Chef\nOthers: tall", "Job: Dev", "Job:\nOthers:", True),
        ("Job: Dev\ntall", "Job: Dev", "Job:\nOthers:", True),
        ("Rel: single\nStatus: whale", "Rel: single", "Rel:\nStatus:", False),
        ("Rel: taken\nStatus: whale", "Rel: single", "Rel:\nStatus:", True),
        ("Age:\nOthers: tall\nWork:", "", "Age:\nOthers:\nWork:", False),
        ("Age:\nOthers: tall\nWork:", None, "Age:\nOthers:\nWork:", False),
        ("Age: 29\nOthers: tall\nWork:", "Age: 29", "Age:\nOthers:\nWork:", False),
        ("Notes: tall", "", "Job:\nNotes", False),
        ("Age:\nOthers: tall\nNotes", "", "Age:\nOthers:\nNotes", False),
        ("Job: Dev\nJob: mine", "Job: Dev", "Job:\nJob:", True),
    ]
    for cur, applied, tpl, want in rows:
        assert is_manual_note(cur, applied, tpl or DEFAULT_FAN_NOTE) is want, (cur, applied, tpl)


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
        self.nicks: list[tuple[int, str]] = []

    def set_fan_custom_name(self, user_id, name):
        self.nicks.append((int(user_id), name))
        return {}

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


TPL_YOU = "Age:\nOthers:\nWork:\nVIP:"


def case_you_fill_lines_are_kept_verbatim_and_reserved_first():
    cur = "Age: 29\nOthers: tall\nWork: Nurse\nVIP:"
    assert build_facts_note({"his_age": "29", "job": "Chef"}, template=TPL_YOU, current=cur) == \
        "Age: 29\nOthers: tall\nWork: Chef"
    got = build_facts_note({"job": "Chef", "hobbies": "h" * 60}, template="Intr:\nOthers:\nJob:",
                           current="Others: " + "x" * 180)
    assert got == "Others: " + "x" * 180 + "\nJob: Chef", got
    assert build_facts_note({"job": "Chef"}, template=TPL_YOU, current="Others: " + "x" * 250) == ""
    assert ai_note({"job": "Chef"}, current=cur, applied="Age: 29\nWork: Nurse", template=TPL_YOU,
                   max_len=200) == "Others: tall\nWork: Chef"
    assert ai_note({"job": "Chef"}, current="Work: Chef", applied="Work: Chef", template=TPL_YOU,
                   max_len=200) == "Work: Chef"
    assert ai_note({"relationship": "single"}, current="Rel: single\nStatus: whale", applied="Rel: single",
                   template="Rel:\nStatus:", max_len=200) == "Rel: single\nStatus: whale"
    assert ai_note({"job": "Chef"}, current="", applied="", template=None, max_len=200) == ""


async def case_graduation_keeps_a_filled_you_fill_line_and_stops_at_an_ai_line_edit():
    from automations.welcome_chatter_for_info import _push_notes
    aid = "acc_grad_you"
    await _seed_agency("u_grad_you", aid, {"default_fan_note": TPL_YOU})
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=7901, his_age="29", occupation="Chef",
                  notes="Age: 29\nOthers: tall\nWork: Nurse", applied_notes="Age: 29\nWork: Nurse"))
        s.add(Fan(account_id=aid, fan_id=7902, his_age="29", occupation="Chef",
                  notes="Age: 31\nOthers: tall\nWork: Nurse", applied_notes="Age: 29\nWork: Nurse"))
    fake = _NoteOF()
    for fid in (7901, 7902):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
        await _push_notes(fake, aid, fid, f)
    assert fake.notes == [(7901, "Age: 29\nOthers: tall\nWork: Chef")], fake.notes


async def case_fan_patch_keeps_ai_ownership_when_a_you_fill_line_is_filled():
    import auth
    from fans import FanUpdateBody, update_fan
    aid = "acc_patch_you"
    await _seed_agency("u_patch_you", aid, {"default_fan_note": TPL_YOU})
    async with get_session() as s:
        for fid in (7951, 7952):
            s.add(Fan(account_id=aid, fan_id=fid, notes="Work: Nurse", applied_notes="Work: Nurse"))
    tok = auth._request_user.set(auth.AuthedUser("u_patch_you", "owner", frozenset({aid})))
    try:
        await update_fan(aid, 7951, FanUpdateBody(notes="Others: tall\nWork: Nurse"))
        await update_fan(aid, 7952, FanUpdateBody(notes="Work: Chef"))
    finally:
        auth._request_user.reset(tok)
    async with get_session() as s:
        assert (await s.get(Fan, (aid, 7951))).applied_notes == "Work: Nurse"
        assert (await s.get(Fan, (aid, 7952))).applied_notes is None


async def case_a_you_fill_line_on_an_empty_note_keeps_the_ai_lines_filling():
    import auth
    from automations.welcome_chatter_for_info import _push_notes
    from fans import FanUpdateBody, update_fan
    aid = "acc_patch_empty"
    await _seed_agency("u_patch_empty", aid, {"default_fan_note": TPL_YOU})
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=7961, his_age="29", occupation="Chef"))
    tok = auth._request_user.set(auth.AuthedUser("u_patch_empty", "owner", frozenset({aid})))
    try:
        await update_fan(aid, 7961, FanUpdateBody(notes="Age:\nOthers: tall\nWork:\nVIP:"))
    finally:
        auth._request_user.reset(tok)
    async with get_session() as s:
        f = await s.get(Fan, (aid, 7961))
    fake = _NoteOF()
    await _push_notes(fake, aid, 7961, f)
    assert fake.notes == [(7961, "Age: 29\nOthers: tall\nWork: Chef")], fake.notes


async def case_a_layout_read_failure_skips_the_note_but_not_the_nickname():
    from automations.welcome_chatter_for_info import _push_notes
    aid = "acc_nt_fail"
    await _seed_agency("u_nt_fail", aid, {"default_fan_note": "Age:\nWork:"})
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=7991, his_age="29", occupation="Nurse", of_display_name="Bob"))
        s.add(FanProfile(account_id=aid, fan_id=7991, last_applied_notes="Age: 30"))

    async def _boom(*_a, **_k):
        raise RuntimeError("database is locked")

    fake = _NoteOF()
    orig, _fan_notes._note_template_in = _fan_notes._note_template_in, _boom
    try:
        assert await note_template(aid) is None
        async with get_session() as s:
            f = await s.get(Fan, (aid, 7991))
        await _push_notes(fake, aid, 7991, f)
        async with get_session() as s:
            await mark_note_unpushed(s, aid, 7991, {"his_age"})
    finally:
        _fan_notes._note_template_in = orig
    assert fake.notes == [] and fake.nicks, (fake.notes, fake.nicks)
    async with get_session() as s:
        assert (await s.get(FanProfile, (aid, 7991))).last_applied_notes is None


async def case_boot_adopts_legacy_ai_notes_once_and_leaves_hand_notes():
    import sys
    from sqlalchemy import create_engine, text
    dbe = sys.modules["db.engine"]
    aid = "acc_legacy_notes"
    rows = {8001: ("Recent: new job\nJob: Dev\nlikes cars", None, "likes cars", True),
            8002: ("Job: Dev\nIntr: golf", "Job: Old", None, True),
            8003: ("Job: Dev\ncall him daddy", None, None, False),
            8004: ("VIP, calls only", None, None, False),
            8005: ("Kinks: feet\nlikes c", None, "likes cars", True)}
    async with get_session() as s:
        s.add(Account(id=aid))
        for fid, (notes, applied, bio, _) in rows.items():
            s.add(Fan(account_id=aid, fan_id=fid, notes=notes, applied_notes=applied))
            if bio:
                s.add(FanProfile(account_id=aid, fan_id=fid, short_bio=bio))
    async with get_session() as s:
        stamped = {fid: (await s.get(Fan, (aid, fid))).updated_at for fid in rows}
    sync = create_engine(dbe.DATABASE_URL.replace("+aiosqlite", ""))
    try:
        assert dbe.adopt_legacy_ai_notes_once(sync) == 0, "boot already ran it"
        with sync.begin() as c:
            c.execute(text("DELETE FROM data_migrations WHERE name = :n"), {"n": dbe._LEGACY_AI_NOTES})
        assert dbe.adopt_legacy_ai_notes_once(sync, batch=2) == 3
        async with get_session() as s:
            for fid, (notes, applied, _, adopt) in rows.items():
                f = await s.get(Fan, (aid, fid))
                assert (f.applied_notes, f.applied_notes_at is not None) == (
                    (notes, True) if adopt else (applied, False)), (fid, f.applied_notes)
                assert f.updated_at == stamped[fid], fid
        async with get_session() as s:
            (await s.get(Fan, (aid, 8003))).notes = "Job: Chef"
        assert dbe.adopt_legacy_ai_notes_once(sync) == 0
    finally:
        sync.dispose()


def case_the_app_built_in_layout_matches_the_service_one():
    import re
    from pathlib import Path
    ts = (Path(__file__).resolve().parents[2] / "app" / "lib" / "appliedSettings.ts").read_text()
    m = re.search(r'^export const DEFAULT_FAN_NOTE = ("[^"\n]*");$', ts, re.M)
    assert m and json.loads(m.group(1)) == DEFAULT_FAN_NOTE, m and m.group(1)


_harness.run(
    case_default_template_is_byte_identical_to_old_output,
    case_custom_template_keeps_agency_order_and_labels,
    case_unknown_and_empty_lines_are_dropped_and_cap_holds,
    case_duplicate_alias_fills_once,
    case_label_split_matches_the_popup,
    case_is_manual_note_table,
    case_note_template_reads_agency_default_or_falls_back,
    case_layout_facts_mark_the_note_due_only_when_the_layout_uses_them,
    case_graduation_note_uses_agency_layout_and_never_overwrites_a_hand_edit,
    case_you_fill_lines_are_kept_verbatim_and_reserved_first,
    case_graduation_keeps_a_filled_you_fill_line_and_stops_at_an_ai_line_edit,
    case_fan_patch_keeps_ai_ownership_when_a_you_fill_line_is_filled,
    case_a_you_fill_line_on_an_empty_note_keeps_the_ai_lines_filling,
    case_a_layout_read_failure_skips_the_note_but_not_the_nickname,
    case_boot_adopts_legacy_ai_notes_once_and_leaves_hand_notes,
    case_the_app_built_in_layout_matches_the_service_one,
)
