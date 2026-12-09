#!/usr/bin/env python3
import _harness

import dataclasses
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import platforms
from audience_include import AudiencePolicy
from of_client import OFClient
import test_platform_lift_table
from side_effect_gate import (_BROADCAST_KEYED, BROADCAST_METHODS, NOT_BUILT_PREFIX, PLATFORM_LACKS_PREFIX,
                              UI_HELD_LIVE_CHECKS, broadcast_branch_refusal, classify, method_reason, refusal)

TABLE = Path(__file__).resolve().parents[2] / "app" / "lib" / "platformTable.ts"
FIXTURE = TABLE.parent / "__fixtures__" / "platform-reasons.json"
WRITE = "--write-golden" in sys.argv

CAP_METHODS: dict[str, tuple[str, ...]] = {
    "pin_message": ("pin_message", "unpin_message", "get_pinned_messages"),
    "mark_unread": ("mark_chat_unread",),
    "restrict": ("restrict_user", "unrestrict_user"),
    "block": ("block_user", "unblock_user"),
    "chat_search": ("search_chat",),
    "chat_media": ("chat_media",),
    "vault_remove": ("hide_vault_media",),
    "mass_message": ("send_mass_message", "mass_message_history", "unsend_mass_message"),
    "scheduled_mass": ("schedule_mass_message", "cancel_scheduled_mass_message"),
    "mass_history": ("mass_message_history", "engagement_messages"),
    "discount": ("set_subscription_discount",),
    "native_templates": ("message_templates",),
    "notifications_read": ("notifications_read",),
    "subscriber_chart": ("subscribers_chart",),
    "fan_activity": ("transactions",),
    "native_welcome": ("my_settings",),
    "like_message": ("like_message",),
    "delete_chat": ("delete_chat", "hide_chat"),
    "gif_search": ("gif_search", "gif_trending"),
    "follow": ("follow_user", "unfollow_user"),
    "posts": ("create_post",),
    "stories": ("create_story", "post_story", "post_story_from_url"),
    "notifications": ("notifications",),
    "mark_read": ("mark_chat_read",),
    "fan_profile": ("get_user",),
    "send": ("send_message",),
}
KIND_METHODS: dict[str, tuple[str, ...]] = {"mass_message": ("send_mass_message",)}
SEND_FIELDS = frozenset({"locked_text", "tagged_users", "accept_consent"})
REGISTRY_CAPS = {"renewal_state": platforms.Lack.RENEWAL_STATE}
APP_ONLY = frozenset({ "rich_text", "filter_tips", "filter_priority", "filter_folders", "online_subscribers"})
KIND_CAPS: dict[str, tuple[str, ...]] = {
    "ready_made_mass": ("mass_premade",),
}
HELD_DARK = {
    p.key: {cap: "UI Live check" for cap, methods in CAP_METHODS.items()
            if UI_HELD_LIVE_CHECKS.intersection(methods) and not any(refusal(p.backend.Shim, n) for n in methods)}
    for p in platforms.ALL if p.backend is not None
}
assert not set(CAP_METHODS) & APP_ONLY and not SEND_FIELDS & (set(CAP_METHODS) | APP_ONLY)
assert all(set(names) <= set(CAP_METHODS[cap]) for cap, names in KIND_METHODS.items())

_CAPS = re.compile(r"export const CAPABILITIES = \[(.*?)\] as const", re.S)
_PLATFORMS = re.compile(r"export const PLATFORMS = \[(.*?)\] as const", re.S)
_KEY = re.compile(r'\{\s*key:\s*"(\w+)",\s*label:\s*"[^"]*",')
_LACKS = re.compile(r"\blacks:\s*\[(.*?)\]", re.S)
_UNPROVEN = re.compile(r"\bunproven:\s*\[(.*?)\]", re.S)
_TEXT_FIELDS = ("relink", "loginDefault", "extensionFormId", "sessionPrompt")
_TEXT = re.compile(rf'\b({"|".join(_TEXT_FIELDS)}):\s*"([^"]*)"')
_BOOLS = {"bindsProxy": "bind_login_proxy", "sendReadsChat": "send_reads_chat", "spendFromLedger": "spend_from_ledger"}
_BOOL = re.compile(rf"\b({'|'.join(_BOOLS)}):\s*(true|false)\b")
_PROFILE_HOST = re.compile(r'\bprofileHost:\s*(?:null\b|"([^"]*)")')
_LOGO_PATH = re.compile(r'\{\s*d:\s*"M[^"]+",\s*fill:\s*"#[0-9A-Fa-f]{3,8}"\s*\}')
_STR = re.compile(r'"(\w+)"')
_NATIVE = re.compile(r"\bnativeTriggers:\s*\[(.*?)\]", re.S)


class Row(NamedTuple):
    key: str
    lacks: frozenset[str]
    fields: dict
    unproven: frozenset[str] | None


def _objects(body: str) -> list[str]:
    out, depth, start, quoted = [], 0, 0, False
    for i, ch in enumerate(body):
        if ch == '"' and body[i - 1] != "\\":
            quoted = not quoted
        elif quoted:
            continue
        elif ch == "{":
            depth, start = depth + 1, (i if depth == 0 else start)
        elif ch == "}":
            depth -= 1
            if depth == 0:
                out.append(body[start:i + 1])
    return out


def _row(obj: str) -> Row | None:
    key, lacks, unproven = _KEY.match(obj), _LACKS.search(obj), _UNPROVEN.search(obj)
    if not key or not lacks:
        return None
    fields: dict = dict(_TEXT.findall(obj))
    fields.update((name, value == "true") for name, value in _BOOL.findall(obj))
    if host := _PROFILE_HOST.search(obj):
        fields["profileHost"] = host[1]
    fields["logo"] = len(_LOGO_PATH.findall(obj))
    return Row(key[1], frozenset(_STR.findall(lacks[1])), fields,
               frozenset(_STR.findall(unproven[1])) if unproven else None)


def _uncomment(text: str) -> str:
    return re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*[\s\S]*?\*/', lambda m: m[1] or " ", text)


def native_rows(text: str) -> dict[str, frozenset[str] | None]:
    table = _PLATFORMS.search(_uncomment(text))
    out: dict[str, frozenset[str] | None] = {}
    for obj in _objects(table.group(1)) if table else []:
        if key := _KEY.match(obj):
            native = _NATIVE.search(obj)
            out[key[1]] = frozenset(_STR.findall(native[1])) if native else None
    return out


def native_failures(rows: dict[str, frozenset[str] | None], registry) -> list[str]:
    out = []
    for p in registry:
        backend = p.backend
        reads = hasattr(getattr(backend, "Shim", None), "native_triggers")
        want = frozenset(kind for kind, _audience in getattr(backend, "NATIVE_TRIGGERS", {})) if reads else frozenset()
        got = rows.get(p.key)
        if got is None:
            out.append(f"{p.key}: no nativeTriggers")
        elif got != want:
            out.append(f"{p.key}: nativeTriggers {sorted(got)} but the Relay skips {sorted(want)}")
    return out


def parse(text: str) -> tuple[list[str], list[Row]]:
    text = _uncomment(text)
    caps = _CAPS.search(text)
    table = _PLATFORMS.search(text)
    rows = [r for r in map(_row, _objects(table.group(1))) if r] if table else []
    return _STR.findall(caps.group(1)) if caps else [], rows


def _field_failures(row: Row, registered) -> list[str]:
    out = [] if row.fields.get("logo") else [f"{row.key}: no logo path"]
    out += [f"{row.key}: missing {f}" for f in (*_TEXT_FIELDS, *_BOOLS, "profileHost") if f not in row.fields]
    if row.unproven is None:
        out.append(f"{row.key}: missing unproven")
    elif stray := row.unproven - row.lacks:
        out.append(f"{row.key}: unproven {sorted(stray)} not in lacks")
    if (login := row.fields.get("loginDefault")) is not None and login not in ("browser", "extension", "consent"):
        out.append(f"{row.key}: loginDefault {login!r} is not browser, extension or consent")
    for name, attr in _BOOLS.items():
        value = row.fields.get(name)
        if registered is not None and value is not None and value != getattr(registered, attr):
            out.append(f"{row.key}: {name} {value} but registry {attr} {getattr(registered, attr)}")
    return out


def failures(caps: list[str], rows: list[Row], registry, held: dict[str, dict[str, str]] = HELD_DARK) -> list[str]:
    out: list[str] = []
    if not caps:
        out.append("no Capabilities parsed from the Platform table")
    if not rows:
        out.append("no Platform rows parsed from the Platform table")
    if unlisted := set(caps) - set(CAP_METHODS) - SEND_FIELDS - APP_ONLY - set(KIND_CAPS) - set(REGISTRY_CAPS):
        out.append(f"Capabilities neither mapped nor app-only: {sorted(unlisted)}")
    if stale := (set(CAP_METHODS) | SEND_FIELDS | APP_ONLY | set(REGISTRY_CAPS)) - set(caps):
        out.append(f"mapped or app-only but not a Capability: {sorted(stale)}")
    for cap, names in CAP_METHODS.items():
        out += [f"{cap}: {n} is not an OFClient method" for n in names if not hasattr(OFClient, n)]
    keys = [r.key for r in rows]
    if sorted(keys) != sorted(p.key for p in registry):
        out.append(f"table keys {sorted(keys)} != registry keys {sorted(p.key for p in registry)}")
    by_key = {p.key: p for p in registry}
    for r in rows:
        registered = by_key.get(r.key)
        out += _field_failures(r, registered)
        if isinstance(registered, platforms.Platform):
            for cap, lack in REGISTRY_CAPS.items():
                if (cap in r.lacks) != (lack in registered.lacks):
                    out.append(f"{r.key}: {cap} differs from Relay registry")
    lacks = {r.key: r.lacks for r in rows}
    unproven = {r.key: r.unproven or frozenset() for r in rows}
    if lacks.get("onlyfans"):
        out.append(f"onlyfans lacks {sorted(lacks['onlyfans'])}")
    out += [f"{p.key}: no Backend module" for p in registry if p.key != "onlyfans" and p.backend is None]
    checked = [p for p in registry if p.backend is not None and p.key in lacks]
    if not checked:
        out.append("no registered Backend module has a table row")
    for p in checked:
        shim = p.backend.Shim
        holds = held.get(p.key, {})
        out += [f"{p.key}: {cap} held dark but not a mapped Capability" for cap in holds if cap not in CAP_METHODS]
        for cap, names in CAP_METHODS.items():
            verdict = {n: _wire_refusal(p, shim, n) is not None for n in names}
            verdicts = ", ".join(f"{n}={'refused' if r else 'built'}" for n, r in verdict.items())
            lacked = cap in lacks[p.key]
            if cap in holds:
                lacks_ok = lacked and not any(verdict.values())
                if not lacked:
                    out.append(f"{p.key}: {cap} held dark but not in lacks")
                if any(verdict.values()):
                    out.append(f"{p.key}: {cap} held dark but Shim has {verdicts} (stale hold)")
            else:
                lacks_ok = lacked == any(verdict.values())
                if not lacks_ok:
                    out.append(f"{p.key}: {cap} {'in' if lacked else 'not in'} lacks but Shim has {verdicts}")
            if lacked and lacks_ok:
                out += _kind_failures(p.key, cap, KIND_METHODS.get(cap, names), shim, cap in unproven[p.key])
        for cap in sorted(SEND_FIELDS):
            refused = _send_refused(shim, cap)
            if (cap in lacks[p.key]) != refused:
                out.append(f"{p.key}: {cap} {'in' if cap in lacks[p.key] else 'not in'} lacks but Shim's "
                           f"send_refusal {'refuses' if refused else 'allows'} {cap}")
            if cap in unproven[p.key]:
                out.append(f"{p.key}: {cap} is a send field, always kind lacks, but listed unproven")
    return out


def _send_code(shim, field: str) -> str | None:
    check = getattr(shim, "send_refusal", None)
    return (check({"text": "hi", field: True}) or None) if check is not None else None


def _send_refused(shim, field: str) -> bool:
    return _send_code(shim, field) is not None


def _wire_refusal(p, shim, name: str) -> str | None:
    if refusal(shim, name) is not None:
        return method_reason(shim, name)
    gated = getattr(shim, "LACK_GATED", {}).get(name)
    lack = next((lack for lack in getattr(p, "lacks", ()) if lack.value == gated), None)
    return platforms.lack_reason(lack) if lack is not None else None


def relay_map(cap_methods=CAP_METHODS) -> dict[str, list[str]]:
    return {**{cap: list(names) for cap, names in cap_methods.items()}, **{f: [f] for f in sorted(SEND_FIELDS)},
            **{cap: list(kinds) for cap, kinds in KIND_CAPS.items()}}


def _unproven_code(shim, code: str) -> bool:
    if code.startswith(NOT_BUILT_PREFIX):
        return True
    name = code.removeprefix(PLATFORM_LACKS_PREFIX).split(":")[0]
    status = classify(shim, name)[0] if shim is not None else None
    return status != "unsupported" and (name in UI_HELD_LIVE_CHECKS or status in ("blocked", "live_check"))


def kind_cap_entry(shim, cap: str, branches: dict[str, dict[str, str]]) -> dict:
    verdicts = [v for kind in KIND_CAPS[cap] for v in branches[kind].values()]
    if "same" in verdicts:
        return {"kind": "can", "relay": []}
    codes = sorted({v.removeprefix("gated:") for v in verdicts})
    unproven = all(v.startswith("gated:") for v in verdicts) and all(_unproven_code(shim, c) for c in codes)
    return {"kind": "unproven" if unproven else "lacks", "relay": codes}


def kind_cap_failures(caps: list[str], rows: list[Row], registry, verdicts: dict) -> list[str]:
    out = [f"{cap}: automation-kind Capability missing from CAPABILITIES" for cap in KIND_CAPS if cap not in caps]
    by_key = {r.key: r for r in rows}
    for p in registry:
        row = by_key.get(p.key)
        if row is None:
            continue
        branches = verdicts.get(p.key, {})
        for cap, kinds in KIND_CAPS.items():
            if missing := [k for k in kinds if not branches.get(k)]:
                out.append(f"{p.key}: {cap} kinds {missing} have no Verdicts")
                continue
            want = kind_cap_entry(p.backend.Shim if p.backend else None, cap, branches)["kind"]
            got = "can" if cap not in row.lacks else "unproven" if cap in (row.unproven or ()) else "lacks"
            if got != want:
                out.append(f"{p.key}: {cap} reads {got} but the Verdict tables of {list(kinds)} say {want}")
    return out


def _owners(cap_methods=CAP_METHODS, kind_methods=KIND_METHODS) -> dict[str, list[str]]:
    mapped = relay_map(cap_methods)
    out: dict[str, list[str]] = {}
    for name in dict.fromkeys(n for names in mapped.values() for n in names):
        required = [cap for cap, names in mapped.items() if name in kind_methods.get(cap, names)]
        out[name] = required or [cap for cap, names in mapped.items() if name in names]
    return out


def ambiguous(cap_methods=CAP_METHODS, kind_methods=KIND_METHODS) -> list[str]:
    return [f"{n}: owned by several Capabilities {owners}"
            for n, owners in _owners(cap_methods, kind_methods).items() if len(owners) > 1]


def refusal_caps(cap_methods=CAP_METHODS, kind_methods=KIND_METHODS) -> dict[str, str]:
    return {name: owners[0] for name, owners in _owners(cap_methods, kind_methods).items() if len(owners) == 1}


def _relay_entry(p, shim, row: Row, holds: dict[str, str], cap: str) -> dict:
    if cap in SEND_FIELDS:
        code = _send_code(shim, cap)
        return {"kind": "lacks" if code else "can", "relay": [code] if code else []}
    if cap in KIND_CAPS:
        return kind_cap_entry(shim, cap, test_platform_lift_table.kind_verdicts()[p.key])
    if cap not in CAP_METHODS:
        kind = "can" if cap not in row.lacks else "unproven" if cap in (row.unproven or ()) else "lacks"
        return {"kind": kind, "relay": []}
    names = CAP_METHODS[cap]
    if cap in holds:
        return {"kind": "unproven", "relay": [f"{PLATFORM_LACKS_PREFIX}{n}" for n in names if n in UI_HELD_LIVE_CHECKS]}
    codes = [code for n in names if (code := _wire_refusal(p, shim, n))]
    if not codes:
        return {"kind": "can", "relay": []}
    required = KIND_METHODS.get(cap, names)
    lacking = any(classify(shim, n)[0] in ("unsupported", "missing") for n in required)
    return {"kind": "lacks" if lacking else "unproven", "relay": codes}


_ENFORCED = AudiencePolicy("enforce", "enforce", 1, 1, frozenset(), None, True, False, None)


def broadcast_codes(shim) -> list[str]:
    allowed = getattr(shim, "BROADCAST_BRANCHES_ALLOWED", frozenset())
    base = {"text": "hi", "user_lists": [1]}
    keys = [k for _, ks in _BROADCAST_KEYED for k in ks] + ["unsend_after_hours", "save_for_later"]
    probes = [({"text": "hi"}, None), (base, None), (base, _ENFORCED), *(({**base, k: 1}, None) for k in keys)]
    return sorted({code for method in BROADCAST_METHODS for args, policy in probes
                   if (code := broadcast_branch_refusal(args, policy, method=method, allowed=allowed))})


def reason_fixture(caps: list[str], rows: list[Row], registry, held: dict[str, dict[str, str]] = HELD_DARK) -> dict:
    by_key = {r.key: r for r in rows}
    return {
        "map": relay_map(),
        "refusal_caps": refusal_caps(),
        "broadcast": {p.key: broadcast_codes(p.backend.Shim)
                      for p in registry if p.backend is not None and p.key in by_key},
        "platforms": {p.key: {cap: _relay_entry(p, p.backend.Shim, by_key[p.key], held.get(p.key, {}), cap)
                              for cap in caps}
                      for p in registry if p.backend is not None and p.key in by_key},
    }


def fixture_text(fixture: dict) -> str:
    return json.dumps(fixture, indent=2, sort_keys=True) + "\n"


def fixture_failures(committed: str | None, want: str) -> list[str]:
    if committed is None:
        return [f"{FIXTURE.name} missing: run test_platform_table_drift.py --write-golden"]
    if committed != want:
        return [f"{FIXTURE.name} stale: run test_platform_table_drift.py --write-golden"]
    return []


def _current_fixture_text() -> str:
    caps, rows = parse(TABLE.read_text())
    return fixture_text(reason_fixture(caps, rows, platforms.ALL))


def _kind_failures(key: str, cap: str, names: tuple[str, ...], shim, listed: bool) -> list[str]:
    kinds = {n: classify(shim, n)[0] for n in names}
    want = not any(k in ("unsupported", "missing") for k in kinds.values())
    if listed == want:
        return []
    shown = ", ".join(f"{n}={k}" for n, k in kinds.items())
    return [f"{key}: {cap} {'in' if listed else 'not in'} unproven but Shim has {shown}"]


def case_table_matches_every_shim():
    caps, rows = parse(TABLE.read_text())
    print(f"{len(caps)} Capabilities, rows {[(r.key, len(r.lacks)) for r in rows]}")
    problems = failures(caps, rows, platforms.ALL) + kind_cap_failures(
        caps, rows, platforms.ALL, test_platform_lift_table.kind_verdicts())
    assert not problems, f"{len(problems)} drift failures:\n  " + "\n  ".join(problems)


def case_native_triggers_match_the_relay_skip_map():
    rows = native_rows(TABLE.read_text())
    assert rows["fanvue"], rows
    assert native_failures(rows, platforms.ALL) == [], native_failures(rows, platforms.ALL)


def case_native_trigger_drift_fails():
    skips = SimpleNamespace(Shim=type("S", (), {"native_triggers": lambda self: frozenset()}),
                            NATIVE_TRIGGERS={("send_welcome", "subscribed"): ("new_subscriber",),
                                             ("expiry_message", None): ("subscription_canceled",)})
    mute = SimpleNamespace(Shim=object, NATIVE_TRIGGERS=skips.NATIVE_TRIGGERS)
    registry = [SimpleNamespace(key="a", backend=skips), SimpleNamespace(key="b", backend=mute),
                SimpleNamespace(key="c", backend=None)]
    assert native_failures({"a": frozenset({"send_welcome", "expiry_message"}), "b": frozenset(), "c": frozenset()},
                           registry) == []
    got = native_failures({"a": frozenset({"expiry_message"}), "b": frozenset({"send_welcome"})}, registry)
    assert got == ["a: nativeTriggers ['expiry_message'] but the Relay skips ['expiry_message', 'send_welcome']",
                   "b: nativeTriggers ['send_welcome'] but the Relay skips []", "c: no nativeTriggers"], got
    text = 'export const PLATFORMS = [{ key: "a", label: "A", /* nativeTriggers: ["x"], */ lacks: [] }] as const'
    assert native_rows(text) == {"a": None}, native_rows(text)


_SEND_REFUSED = {f: f"platform_lacks:{f}" for f in SEND_FIELDS}


class _AllRefused:
    SEND_REFUSALS = _SEND_REFUSED

    @classmethod
    def send_refusal(cls, asked):
        return next((r for f, r in cls.SEND_REFUSALS.items() if asked.get(f)), None)


class _PinBuilt(_AllRefused):
    def pin_message(self):
        return {}


class _PinAllBuilt(_AllRefused):
    def pin_message(self):
        return {}

    def unpin_message(self):
        return {}

    def get_pinned_messages(self):
        return {}


_HELD_PIN = {"fake": {"pin_message": "its UI Live check not run"}}


_OF = SimpleNamespace(key="onlyfans", backend=None, bind_login_proxy=True, send_reads_chat=False, spend_from_ledger=False)
_ALL_CAPS = [*CAP_METHODS, *SEND_FIELDS, *APP_ONLY, *REGISTRY_CAPS]


def _fake_platform(key, shim, lacks: frozenset = frozenset()):
    return SimpleNamespace(key=key, backend=SimpleNamespace(Shim=shim), bind_login_proxy=False,
                           send_reads_chat=False, spend_from_ledger=False, lacks=lacks)


def _registry(shim, lacks: frozenset = frozenset()) -> tuple:
    return (_OF, _fake_platform("fake", shim, lacks))


def _fields(binds_proxy: bool, **over) -> dict:
    fields = {"logo": 1, "relink": "fake", "loginDefault": "extension", "extensionFormId": "fake-form",
              "sessionPrompt": "none", "bindsProxy": binds_proxy, "sendReadsChat": False,
              "spendFromLedger": False,
              "profileHost": "fake.example"}
    return {k: v for k, v in {**fields, **over}.items() if v is not None}


def _rows(lacks, unproven=(), **fake_over) -> list[Row]:
    return [Row("onlyfans", frozenset(), _fields(True), frozenset()),
            Row("fake", frozenset(lacks), _fields(False, **fake_over), frozenset(unproven))]


def case_fake_shim_refusing_all_matches_full_lacks():
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_AllRefused)) == []


def case_unparseable_table_fails():
    caps, rows = parse("export const PLATFORMS = [{ key: 'x' }] as const")
    got = failures(caps, rows, _registry(_AllRefused))
    assert "no Capabilities parsed from the Platform table" in got, got
    assert "no Platform rows parsed from the Platform table" in got, got


def case_dropped_lack_fails():
    got = failures(_ALL_CAPS, _rows(set(_ALL_CAPS) - {"block"}), _registry(_AllRefused))
    assert got == ["fake: block not in lacks but Shim has block_user=refused, unblock_user=refused"], got


def case_commented_lacks_do_not_count():
    original = TABLE.read_text()
    entry = '"pin_message",'
    offset = original.index(entry, original.index("export const PLATFORMS"))
    for replacement in (f"/* {entry} */", f"// {entry}\n"):
        caps, rows = parse(original[:offset] + replacement + original[offset + len(entry):])
        got = failures(caps, rows, platforms.ALL)
        assert any(problem.startswith("fansly: pin_message not in lacks") for problem in got), got


def case_partial_capability_must_be_lacked():
    got = failures(_ALL_CAPS, _rows(set(_ALL_CAPS) - {"pin_message"}), _registry(_PinBuilt))
    assert len(got) == 1 and got[0].startswith("fake: pin_message not in lacks"), got


def case_partial_lacked_capability_passes():
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_PinBuilt)) == []


def case_held_capability_lacked_while_fully_built_passes():
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS, {"pin_message"}), _registry(_PinAllBuilt), _HELD_PIN) == []


def case_unheld_built_capability_in_lacks_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_PinAllBuilt), {})
    assert len(got) == 1 and got[0].startswith("fake: pin_message in lacks but Shim has"), got


def case_held_capability_not_in_lacks_fails():
    got = failures(_ALL_CAPS, _rows(set(_ALL_CAPS) - {"pin_message"}), _registry(_PinAllBuilt), _HELD_PIN)
    assert got == ["fake: pin_message held dark but not in lacks"], got


def case_held_capability_no_longer_fully_built_is_a_stale_hold():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_PinBuilt), _HELD_PIN)
    assert got == ["fake: pin_message held dark but Shim has pin_message=built, unpin_message=refused, "
                   "get_pinned_messages=refused (stale hold)"], got


class _PinBuiltBehindALack(_PinAllBuilt):
    LACK_GATED = {"pin_message": "PURCHASE_LINKAGE"}


def case_a_built_method_behind_a_held_lack_counts_refused_until_the_lack_lifts():
    held = frozenset({platforms.Lack.PURCHASE_LINKAGE})
    rows = _rows(_ALL_CAPS, {"pin_message"})
    assert failures(_ALL_CAPS, rows, _registry(_PinBuiltBehindALack, held), {}) == []
    got = failures(_ALL_CAPS, rows, _registry(_PinBuiltBehindALack), {})
    assert len(got) == 1 and got[0].startswith("fake: pin_message in lacks but Shim has pin_message=built"), got
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_PinBuiltBehindALack, held), {})
    assert got == ["fake: pin_message not in unproven but Shim has pin_message=built, unpin_message=built, "
                   "get_pinned_messages=built"], got


def case_hold_on_an_unmapped_capability_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_AllRefused), {"fake": {"rich_text": "x"}})
    assert got == ["fake: rich_text held dark but not a mapped Capability"], got


class _MassBuilt(_AllRefused):
    def send_mass_message(self):
        return {}

    def mass_message_history(self):
        return {}

    def unsend_mass_message(self):
        return {}


def case_holds_are_per_platform_so_a_second_backend_refusing_all_is_not_a_stale_hold():
    registry = (_OF, *(_fake_platform(k, s)
                       for k, s in (("fansly", _MassBuilt), ("other", _AllRefused))))
    rows = [Row("onlyfans", frozenset(), _fields(True), frozenset()),
            Row("fansly", frozenset(_ALL_CAPS), _fields(False), frozenset({"mass_message"})),
            Row("other", frozenset(_ALL_CAPS), _fields(False), frozenset())]
    hold = {"mass_message": "UI Live check"}
    assert failures(_ALL_CAPS, rows, registry, {"fansly": hold}) == []
    got = failures(_ALL_CAPS, rows, registry, {"fansly": hold, "other": hold})
    assert got == ["other: mass_message held dark but Shim has send_mass_message=refused, "
                   "mass_message_history=refused, unsend_mass_message=refused (stale hold)"], got


def case_unlisted_capability_fails():
    got = failures([*_ALL_CAPS, "new_cap"], _rows(_ALL_CAPS), _registry(_AllRefused))
    assert got == ["Capabilities neither mapped nor app-only: ['new_cap']"], got


def case_table_keys_differ_from_registry_fails():
    got = failures(_ALL_CAPS, [*_rows(_ALL_CAPS), Row("other", frozenset(), _fields(True), frozenset())], _registry(_AllRefused))
    assert got == ["table keys ['fake', 'onlyfans', 'other'] != registry keys ['fake', 'onlyfans']"], got


def case_registry_key_missing_from_table_fails():
    registry = (*_registry(_AllRefused), SimpleNamespace(key="other", backend=SimpleNamespace(Shim=_AllRefused)))
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), registry)
    assert got == ["table keys ['fake', 'onlyfans'] != registry keys ['fake', 'onlyfans', 'other']"], got


def case_non_onlyfans_platform_without_backend_fails():
    registry = (*_registry(_AllRefused), SimpleNamespace(key="other", backend=None, bind_login_proxy=True,
                                                     send_reads_chat=False, spend_from_ledger=False))
    got = failures(_ALL_CAPS, [*_rows(_ALL_CAPS), Row("other", frozenset(), _fields(True), frozenset())], registry)
    assert got == ["other: no Backend module"], got


def case_onlyfans_lacking_fails():
    rows = [Row("onlyfans", frozenset({"block"}), _fields(True), frozenset()), *_rows(_ALL_CAPS)[1:]]
    assert failures(_ALL_CAPS, rows, _registry(_AllRefused)) == ["onlyfans lacks ['block']"]


def case_binds_proxy_mismatch_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, bindsProxy=True), _registry(_AllRefused))
    assert got == ["fake: bindsProxy True but registry bind_login_proxy False"], got


def case_send_reads_chat_mismatch_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, sendReadsChat=True), _registry(_AllRefused))
    assert got == ["fake: sendReadsChat True but registry send_reads_chat False"], got


def case_missing_row_field_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, sessionPrompt=None, profileHost=None, logo=0), _registry(_AllRefused))
    assert got == ["fake: no logo path", "fake: missing sessionPrompt", "fake: missing profileHost"], got


def case_bad_login_default_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, loginDefault="phone"), _registry(_AllRefused))
    assert got == ["fake: loginDefault 'phone' is not browser, extension or consent"], got


def case_consent_login_default_passes():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, loginDefault="consent"), _registry(_AllRefused))
    assert got == [], got


def case_empty_parse_fails():
    for text in ("", "export const PLATFORMS = [] as const"):
        _, rows = parse(text)
        got = failures(_ALL_CAPS, rows, _registry(_AllRefused))
        assert "no Platform rows parsed from the Platform table" in got, (text, got)


def _marked(marker: str):
    def method(self):
        return {}
    setattr(method, marker, "not here")
    return method


class _BlockBlocked(_AllRefused):
    block_user = unblock_user = _marked("platform_blocked")


class _MassUnsupported(_AllRefused):
    send_mass_message = _marked("platform_unsupported")


class _BlockHalfUnsupported(_AllRefused):
    block_user = _marked("platform_blocked")
    unblock_user = _marked("platform_unsupported")


class _NoSendRefusals(_AllRefused):
    SEND_REFUSALS = {"tagged_users": "platform_lacks:tagged_users", "accept_consent": "platform_lacks:accept_consent"}


def case_send_field_lacked_but_not_refused_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_NoSendRefusals))
    assert got == ["fake: locked_text in lacks but Shim's send_refusal allows locked_text"], got


class _EmptySendRefusal(_AllRefused):
    SEND_REFUSALS = {**_SEND_REFUSED, "locked_text": ""}


def case_send_field_with_an_empty_refusal_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_EmptySendRefusal))
    assert got == ["fake: locked_text in lacks but Shim's send_refusal allows locked_text"], got


def case_send_field_refused_but_not_lacked_fails():
    got = failures(_ALL_CAPS, _rows(set(_ALL_CAPS) - {"tagged_users"}), _registry(_AllRefused))
    assert got == ["fake: tagged_users not in lacks but Shim's send_refusal refuses tagged_users"], got


def case_send_field_listed_unproven_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, {"locked_text"}), _registry(_AllRefused))
    assert got == ["fake: locked_text is a send field, always kind lacks, but listed unproven"], got


def case_blocked_only_capability_missing_from_unproven_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_BlockBlocked))
    assert got == ["fake: block not in unproven but Shim has block_user=blocked, unblock_user=blocked"], got


def case_blocked_only_capability_in_unproven_passes():
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS, {"block"}), _registry(_BlockBlocked)) == []


def case_unproven_over_an_unsupported_required_method_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, {"block"}), _registry(_BlockHalfUnsupported))
    assert got == ["fake: block in unproven but Shim has block_user=blocked, unblock_user=unsupported"], got


class _MassSendHeld(_AllRefused):
    send_mass_message = _marked("platform_live_check")
    schedule_mass_message = mass_message_history = _marked("platform_unsupported")


class _MassSendUnsupported(_AllRefused):
    send_mass_message = _marked("platform_unsupported")
    schedule_mass_message = mass_message_history = _marked("platform_blocked")


def case_unproven_over_an_unsupported_method_outside_the_required_set_passes():
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS, {"mass_message"}), _registry(_MassSendHeld)) == []


def case_lacks_kind_over_a_held_required_method_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_MassSendHeld))
    assert got == ["fake: mass_message not in unproven but Shim has send_mass_message=live_check"], got


def case_unsupported_required_method_must_be_lacks_kind():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, {"mass_message"}), _registry(_MassSendUnsupported))
    assert got == ["fake: mass_message in unproven but Shim has send_mass_message=unsupported"], got
    assert failures(_ALL_CAPS, _rows(_ALL_CAPS), _registry(_MassSendUnsupported)) == []


def case_unproven_over_a_missing_method_fails():
    got = failures(_ALL_CAPS, _rows(_ALL_CAPS, {"pin_message"}), _registry(_AllRefused))
    assert got == ["fake: pin_message in unproven but Shim has pin_message=missing, unpin_message=missing, "
                   "get_pinned_messages=missing"], got


def case_unproven_outside_lacks_fails():
    got = failures(_ALL_CAPS, _rows(set(_ALL_CAPS) - {"block"}, {"block"}), _registry(_BlockBlocked))
    assert got[0] == "fake: unproven ['block'] not in lacks", got


def case_row_without_unproven_fails():
    caps, rows = parse(TABLE.read_text().replace("unproven: [],", "", 1))
    got = failures(caps, rows, platforms.ALL)
    assert got == ["onlyfans: missing unproven"], got


def case_reason_fixture_matches_the_committed_copy():
    committed = FIXTURE.read_text() if FIXTURE.exists() else None
    got = fixture_failures(committed, _current_fixture_text())
    assert got == [], got


def case_stale_or_missing_fixture_fails():
    want = _current_fixture_text()
    stale = want.replace('"kind": "lacks"', '"kind": "can"', 1)
    assert stale != want
    assert fixture_failures(stale, want) == [f"{FIXTURE.name} stale: run test_platform_table_drift.py --write-golden"]
    assert fixture_failures(None, want) == [f"{FIXTURE.name} missing: run test_platform_table_drift.py --write-golden"]


def case_relay_map_holds_shim_methods_and_send_fields_not_app_only():
    got = relay_map()
    assert set(got) == set(CAP_METHODS) | SEND_FIELDS | set(KIND_CAPS) and not set(got) & APP_ONLY, sorted(got)
    assert got["ready_made_mass"] == ["mass_premade"]
    assert got["locked_text"] == ["locked_text"] and got["pin_message"] == list(CAP_METHODS["pin_message"])


def case_a_shared_name_resolves_to_the_capability_whose_required_set_holds_it():
    got = refusal_caps()
    assert set(got) == {n for names in relay_map().values() for n in names}
    assert got["mass_message_history"] == "mass_history" and got["schedule_mass_message"] == "scheduled_mass", got
    assert got["send_mass_message"] == "mass_message" and got["tagged_users"] == "tagged_users", got


def case_fanvue_scheduled_mass_screen_reason_is_the_shim_s_refusal_reason():
    shim = next(p for p in platforms.ALL if p.key == "fanvue").backend.Shim
    status, why = classify(shim, "schedule_mass_message")
    text = (TABLE.parent / "capabilityPresentation.ts").read_text()
    assert status == "unsupported" and f'"fanvue:scheduled_mass": "{why}"' in text, (status, why)


def case_a_name_two_capabilities_both_need_is_ambiguous():
    assert ambiguous() == []
    cap_methods = {"a": ("x", "y"), "b": ("x",)}
    assert ambiguous(cap_methods, {}) == ["x: owned by several Capabilities ['a', 'b']"]
    assert "x" not in refusal_caps(cap_methods, {}) and refusal_caps(cap_methods, {})["y"] == "a"
    assert refusal_caps(cap_methods, {"a": ("y",)})["x"] == "b"


class _NoBranches:
    pass


class _SomeBranches:
    BROADCAST_BRANCHES_ALLOWED = frozenset({"exclude_lists", "media", "unsend"})


def case_broadcast_codes_are_the_gate_s_answers_less_allowed_branches():
    every = broadcast_codes(_NoBranches)
    for method in BROADCAST_METHODS:
        for branch in ("audience_lists", "recipients", "exclude_lists", "media", "autofence"):
            assert f"platform_lacks:{method}:{branch}" in every, (method, branch, every)
    assert {"platform_lacks:schedule_mass_message:save_for_later", "platform_lacks:schedule_mass_message:scheduled_date",
            "platform_lacks:unsend_mass_message"} <= set(every), every
    some = broadcast_codes(_SomeBranches)
    assert not [c for c in some if c.endswith(":exclude_lists")] and "platform_lacks:unsend_mass_message" not in some, some
    assert "platform_lacks:send_mass_message:media" in some, some


def case_every_fixture_code_names_a_mapped_method_or_a_lack():
    fx = reason_fixture(*parse(TABLE.read_text()), platforms.ALL)
    known = set(fx["refusal_caps"]) | {lack.value.lower() for lack in platforms.Lack} | {"unproven_kind"}
    codes = [c for caps in fx["platforms"].values() for e in caps.values() for c in e["relay"]]
    codes += [c for cs in fx["broadcast"].values() for c in cs]
    assert codes and fx["broadcast"]["fanvue"], fx["broadcast"]
    assert [c for c in codes if c.split(":")[1] not in known] == [], codes


def _entry(shim, cap, holds=None, lacks=frozenset(), row=None):
    p = _registry(shim, lacks)[1]
    return _relay_entry(p, shim, row or _rows(_ALL_CAPS)[1], holds or {}, cap)


def case_relay_entry_kind_and_wire_codes():
    def lacked(*names):
        return [f"platform_lacks:{n}" for n in names]
    assert _entry(_BlockBlocked, "block") == {"kind": "unproven", "relay": lacked("block_user", "unblock_user")}
    assert _entry(_BlockHalfUnsupported, "block")["kind"] == "lacks"
    assert _entry(_PinBuilt, "pin_message") == {"kind": "lacks", "relay": lacked("unpin_message", "get_pinned_messages")}
    assert _entry(_PinAllBuilt, "pin_message") == {"kind": "can", "relay": []}
    assert _entry(_MassSendHeld, "mass_message")["kind"] == "unproven"
    assert _entry(_MassSendUnsupported, "mass_message")["kind"] == "lacks"
    assert _entry(_AllRefused, "mass_message", {"mass_message": "held"}) == {
        "kind": "unproven", "relay": lacked("send_mass_message")}
    assert _entry(_AllRefused, "scheduled_mass", {"scheduled_mass": "held"}) == {
        "kind": "unproven", "relay": lacked("schedule_mass_message", "cancel_scheduled_mass_message")}
    gated = _entry(_PinBuiltBehindALack, "pin_message", lacks=frozenset({platforms.Lack.PURCHASE_LINKAGE}))
    assert gated == {"kind": "unproven", "relay": ["platform_lacks:purchase_linkage"]}, gated
    assert _entry(_PinBuiltBehindALack, "pin_message") == {"kind": "can", "relay": []}


def case_relay_entry_send_fields_and_app_only():
    assert _entry(_AllRefused, "locked_text") == {"kind": "lacks", "relay": ["platform_lacks:locked_text"]}
    assert _entry(_NoSendRefusals, "locked_text") == {"kind": "can", "relay": []}
    assert _entry(_EmptySendRefusal, "locked_text") == {"kind": "can", "relay": []}
    row = _rows({"rich_text", "filter_tips"}, {"filter_tips"})[1]
    assert _entry(_AllRefused, "rich_text", row=row) == {"kind": "lacks", "relay": []}
    assert _entry(_AllRefused, "filter_tips", row=row) == {"kind": "unproven", "relay": []}
    assert _entry(_AllRefused, "filter_folders", row=row) == {"kind": "can", "relay": []}


def _verdicts(**kinds) -> dict:
    base = {k: {"run": "same"} for names in KIND_CAPS.values() for k in names}
    return {"onlyfans": base, "fake": {**base, **kinds}}


def _kind_rows(lacks=(), unproven=()) -> list[Row]:
    return _rows([*_ALL_CAPS, *lacks], unproven)


def case_kind_capability_lacked_while_a_branch_is_same_fails():
    caps = [*_ALL_CAPS, *KIND_CAPS]
    verdicts = _verdicts(mass_premade={"drip": "gated:platform_lacks:send_mass_message:audience_lists",
                                       "ungranted": "same"})
    got = kind_cap_failures(caps, _kind_rows({"ready_made_mass"}), _registry(_AllRefused), verdicts)
    assert got == ["fake: ready_made_mass reads lacks but the Verdict tables of ['mass_premade'] say can"], got
    assert kind_cap_failures(caps, _kind_rows(), _registry(_AllRefused), verdicts) == []


def case_kind_capability_shown_while_every_branch_is_gated_fails():
    caps = [*_ALL_CAPS, *KIND_CAPS]
    verdicts = _verdicts(mass_premade={"run": "gated:platform_lacks:unsend_mass_message"})
    got = kind_cap_failures(caps, _kind_rows(), _registry(_AllRefused), verdicts)
    assert got == ["fake: ready_made_mass reads can but the Verdict tables of ['mass_premade'] say lacks"], got
    assert kind_cap_failures(caps, _kind_rows({"ready_made_mass"}), _registry(_AllRefused), verdicts) == []
    rows = _kind_rows({"ready_made_mass"}, {"ready_made_mass"})
    got = kind_cap_failures(caps, rows, _registry(_AllRefused), verdicts)
    assert got == ["fake: ready_made_mass reads unproven but the Verdict tables of ['mass_premade'] say lacks"], got


def case_kind_capability_declared_kind_follows_the_refusal():
    caps = [*_ALL_CAPS, *KIND_CAPS]
    unproven = _verdicts(mass_premade={"drip": "gated:not_built:unproven_kind"})
    assert kind_cap_failures(caps, _kind_rows({"ready_made_mass"}, {"ready_made_mass"}), _registry(_AllRefused),
                             unproven) == []
    got = kind_cap_failures(caps, _kind_rows({"ready_made_mass"}), _registry(_AllRefused), unproven)
    assert got == ["fake: ready_made_mass reads lacks but the Verdict tables of ['mass_premade'] say unproven"], got
    held = _verdicts(mass_premade={"drip": "gated:platform_lacks:send_mass_message:audience_lists"})
    assert kind_cap_entry(_AllRefused, "ready_made_mass", held["fake"])["kind"] == "unproven"
    blocked = _verdicts(mass_premade={"drip": "gated:platform_lacks:block_user"})
    assert kind_cap_entry(_BlockBlocked, "ready_made_mass", blocked["fake"])["kind"] == "unproven"
    lacked = _verdicts(mass_premade={"drip": "gated:platform_lacks:send_mass_message:audience_lists"})
    assert kind_cap_entry(_MassUnsupported, "ready_made_mass", lacked["fake"])["kind"] == "lacks"
    lack = _verdicts(mass_premade={"drip": "gated:platform_lacks:purchase_linkage", "b": "gated:not_built:x"})
    assert kind_cap_entry(_AllRefused, "ready_made_mass", lack["fake"]) == {
        "kind": "lacks", "relay": ["not_built:x", "platform_lacks:purchase_linkage"]}


def case_kind_capability_without_verdicts_or_missing_from_the_table_fails():
    verdicts = _verdicts()
    del verdicts["fake"]["mass_premade"]
    got = kind_cap_failures(_ALL_CAPS, _kind_rows(), _registry(_AllRefused), verdicts)
    assert got == ["ready_made_mass: automation-kind Capability missing from CAPABILITIES",
                   "fake: ready_made_mass kinds ['mass_premade'] have no Verdicts"], got


_FANVUE_TARGET = {
    "lacks": {"pin_message", "restrict", "chat_search", "filter_tips", "filter_priority", "rich_text",
              "notifications_read", "native_welcome", "locked_text", "tagged_users", "like_message", "delete_chat",
              "gif_search", "follow", "scheduled_mass", "accept_consent"},
    "unproven": {"block", "mass_message", "discount", "ready_made_mass", "posts", "stories"},
}
_FANVUE_OFF_TARGET = {"vault_remove": "unproven", "mass_history": "unproven", "native_templates": "unproven",
                      "fan_profile": "unproven"}


def case_like_and_chat_delete_kinds_per_platform():
    fx = reason_fixture(*parse(TABLE.read_text()), platforms.ALL)["platforms"]
    lacked = {"kind": "lacks", "relay": ["platform_lacks:delete_chat", "platform_lacks:hide_chat"]}
    assert fx["fanvue"]["like_message"] == {"kind": "lacks", "relay": ["platform_lacks:like_message"]}
    assert fx["fanvue"]["delete_chat"] == lacked and fx["fansly"]["delete_chat"] == lacked, fx["fansly"]["delete_chat"]
    assert fx["fansly"]["like_message"] == {"kind": "can", "relay": []}
    assert refusal_caps()["hide_chat"] == "delete_chat" and refusal_caps()["like_message"] == "like_message"


_MIXED_LACKS = frozenset({"scheduled_mass"})


def lacked_code_failures(entries: dict, owners: dict[str, str]) -> list[str]:
    out = []
    for cap, e in entries.items():
        if e["kind"] == "lacks" and cap in KIND_CAPS:
            if not any(owners.get(c.split(":")[1]) == cap for c in e["relay"]):
                out.append(f"{cap}: no code names it")
        elif e["kind"] == "lacks" and cap not in APP_ONLY and cap not in REGISTRY_CAPS:
            wire = any if cap in _MIXED_LACKS else all
            if not (e["relay"] and wire(c.startswith(PLATFORM_LACKS_PREFIX) for c in e["relay"])):
                out.append(f"{cap}: lacked without platform_lacks codes {e['relay']}")
            if not all(owners.get(c.split(":")[1]) == cap for c in e["relay"]):
                out.append(f"{cap}: a code names another Capability {e['relay']}")
    return out


def case_fanvue_kinds_meet_the_spec_target_and_lacked_codes_name_their_capability():
    caps, rows = parse(TABLE.read_text())
    fanvue = reason_fixture(caps, rows, platforms.ALL)["platforms"]["fanvue"]
    for kind, want in _FANVUE_TARGET.items():
        assert want <= {cap for cap, e in fanvue.items() if e["kind"] == kind}, (kind, fanvue)
    assert lacked_code_failures(fanvue, refusal_caps()) == []


def case_only_scheduled_mass_may_mix_a_not_built_code_into_a_lack():
    owners = refusal_caps()
    mixed = ["platform_lacks:schedule_mass_message", "not_built:cancel_scheduled_mass_message"]
    assert lacked_code_failures({"scheduled_mass": {"kind": "lacks", "relay": mixed}}, owners) == []
    block = {"block": {"kind": "lacks", "relay": ["platform_lacks:block_user", "not_built:unblock_user"]}}
    assert lacked_code_failures(block, owners) == [
        "block: lacked without platform_lacks codes ['platform_lacks:block_user', 'not_built:unblock_user']"]


def case_fanvue_off_target_rows_are_blocked_only_unproven():
    fanvue = reason_fixture(*parse(TABLE.read_text()), platforms.ALL)["platforms"]["fanvue"]
    target = set().union(*_FANVUE_TARGET.values())
    off = {cap: e["kind"] for cap, e in fanvue.items() if e["kind"] != "can" and cap not in target | APP_ONLY | set(REGISTRY_CAPS)}
    assert off == _FANVUE_OFF_TARGET, off
    for cap in off:
        assert fanvue[cap]["relay"] and all(c.startswith(NOT_BUILT_PREFIX) for c in fanvue[cap]["relay"]), fanvue[cap]


def case_the_renewal_state_lift_requires_a_matching_app_row():
    caps, rows = parse(TABLE.read_text())
    fv = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - {platforms.Lack.RENEWAL_STATE})
    registry = tuple(fv if p.key == "fanvue" else p for p in platforms.ALL)
    assert failures(caps, rows, registry) == ["fanvue: renewal_state differs from Relay registry"]
    lifted = [r._replace(lacks=r.lacks - {"renewal_state"}) if r.key == "fanvue" else r for r in rows]
    assert failures(caps, lifted, registry) == []


def case_the_lapse_and_return_lifts_move_no_app_row():
    caps, rows = parse(TABLE.read_text())
    for lifted in ((platforms.Lack.LAPSE_DETECTION,), (platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION)):
        fv = test_platform_lift_table.roster_lifted_fanvue(*lifted)
        registry = tuple(fv if p.key == "fanvue" else p for p in platforms.ALL)
        assert failures(caps, rows, registry) == []
        assert kind_cap_failures(caps, rows, registry, test_platform_lift_table.roster_lifted_verdicts(*lifted)) == []
        assert reason_fixture(caps, rows, registry) == reason_fixture(caps, rows, platforms.ALL)
        assert fixture_failures(FIXTURE.read_text(), fixture_text(reason_fixture(caps, rows, registry))) == []


if __name__ == "__main__" and WRITE:
    FIXTURE.write_text(_current_fixture_text())
    print(f"wrote {FIXTURE}")
    sys.exit(0)

if __name__ == "__main__":
    _harness.run()
