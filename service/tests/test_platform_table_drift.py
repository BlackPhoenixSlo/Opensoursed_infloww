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
SEND_FIELDS = frozenset({"locked_text", "tagged_users", "accept_consent", "reply_to_message_id", "media_files"})
SEND_PROBE = {"media_files": [1]}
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
_OWN_CURRENCY = re.compile(r"\bpriceCurrency:\s*null\b")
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
    fields["usdLedger"] = not _OWN_CURRENCY.search(obj)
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
    if registered is not None and (usd := row.fields.get("usdLedger", True)) != registered.usd_ledger:
        out.append(f"{row.key}: priceCurrency says USD {usd} but registry usd_ledger {registered.usd_ledger}")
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
    return (check({"text": "hi", field: SEND_PROBE.get(field, True)}) or None) if check is not None else None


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


_OF = SimpleNamespace(key="onlyfans", backend=None, bind_login_proxy=True, send_reads_chat=False, spend_from_ledger=False,
                      usd_ledger=True)
_ALL_CAPS = [*CAP_METHODS, *SEND_FIELDS, *APP_ONLY, *REGISTRY_CAPS]


def _fake_platform(key, shim, lacks: frozenset = frozenset(), usd_ledger: bool = True):
    return SimpleNamespace(key=key, backend=SimpleNamespace(Shim=shim), bind_login_proxy=False,
                           send_reads_chat=False, spend_from_ledger=False, usd_ledger=usd_ledger, lacks=lacks)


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


def _own_currency(text: str) -> dict[str, bool]:
    return {r.key: not r.fields["usdLedger"] for r in parse(text)[1]}


def case_the_app_and_the_ledger_agree_on_who_bills_in_usd():
    row = 'export const PLATFORMS = [{ key: "made_up", label: "Made up", lacks: []%s }] as const'
    assert _own_currency(row % "") == {"made_up": False}
    assert _own_currency(row % ", priceCurrency: null") == {"made_up": True}
    assert _own_currency(row % ", /* priceCurrency: null */") == {"made_up": False}
    text = TABLE.read_text()
    assert _own_currency(text) == {p.key: not p.usd_ledger for p in platforms.ALL}, _own_currency(text)

    def got(usd_ledger: bool, **over) -> list[str]:
        registry = (_OF, _fake_platform("fake", _AllRefused, usd_ledger=usd_ledger))
        return failures(_ALL_CAPS, _rows(_ALL_CAPS, **over), registry)

    assert got(True) == [] and got(False, usdLedger=False) == []
    assert got(False) == ["fake: priceCurrency says USD True but registry usd_ledger False"], got(False)
    assert got(True, usdLedger=False) == ["fake: priceCurrency says USD False but registry usd_ledger True"]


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


def case_reason_fixture_matches_the_committed_copy():
    committed = FIXTURE.read_text() if FIXTURE.exists() else None
    got = fixture_failures(committed, _current_fixture_text())
    assert got == [], got


def case_fanvue_scheduled_mass_screen_reason_is_the_shim_s_refusal_reason():
    shim = next(p for p in platforms.ALL if p.key == "fanvue").backend.Shim
    status, why = classify(shim, "schedule_mass_message")
    text = (TABLE.parent / "capabilityPresentation.ts").read_text()
    assert status == "unsupported" and f'"fanvue:scheduled_mass": "{why}"' in text, (status, why)


def case_every_fixture_code_names_a_mapped_method_or_a_lack():
    fx = reason_fixture(*parse(TABLE.read_text()), platforms.ALL)
    known = set(fx["refusal_caps"]) | {lack.value.lower() for lack in platforms.Lack} | {"unproven_kind"}
    codes = [c for caps in fx["platforms"].values() for e in caps.values() for c in e["relay"]]
    codes += [c for cs in fx["broadcast"].values() for c in cs]
    assert codes and fx["broadcast"]["fanvue"], fx["broadcast"]
    assert [c for c in codes if c.split(":")[1] not in known] == [], codes


_FANVUE_TARGET = {
    "lacks": {"pin_message", "restrict", "chat_search", "filter_tips", "filter_priority", "rich_text",
              "notifications_read", "native_welcome", "locked_text", "tagged_users", "like_message", "delete_chat",
              "gif_search", "follow", "scheduled_mass", "accept_consent"},
    "unproven": {"block", "mass_message", "discount", "ready_made_mass", "posts", "stories"},
}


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


if __name__ == "__main__" and WRITE:
    FIXTURE.write_text(_current_fixture_text())
    print(f"wrote {FIXTURE}")
    sys.exit(0)

if __name__ == "__main__":
    _harness.run()
