#!/usr/bin/env python3
import _harness

import ast
import inspect
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import platforms
import smart_list_rules
from side_effect_gate import (BROADCAST_CALLER_REFUSALS, BROADCAST_REFUSALS, LIVE_CHECK_LANES, NOT_BUILT_PREFIX,
                              PLATFORM_LACKS_PREFIX, PLATFORM_UNKNOWN_PREFIX, classify, method_reason)

ROOT = Path(__file__).resolve().parents[2]
PARITY_DOCS = {"fansly": ROOT / "fansly" / "FANSLY_PARITY_STATUS.md",
               "privacy": ROOT / "privacy" / "PRIVACY_PARITY_STATUS.md"}
DOC_HOST = {"fanvue": "fansly"}
PARITY = PARITY_DOCS["fansly"]
VERDICTS = Path(__file__).resolve().parent / "test_platform_kind_verdicts.py"
HEADING = "## Lift table"
COLUMNS = ["Reason", "Where it refuses", "Grade + evidence", "Lifted by", "Owner action", "Follow-up PR", "Ticket"]
UNKNOWN_ROW = f"{PLATFORM_UNKNOWN_PREFIX}<key>"

_COUNTED = re.compile(r":\d+$")
_TICKED = re.compile(r"`([^`]+)`")
_RAISED = re.compile(rf'reason="((?:{PLATFORM_LACKS_PREFIX}|{NOT_BUILT_PREFIX})[^"{{]+)"')
_CONSTRUCTED = re.compile(r'\b([A-Z]\w+)\("([a-z_]+)"')


def normalise(reason: str) -> str:
    return _COUNTED.sub("", reason)


def _literal(path: Path, name: str) -> dict:
    node = next(n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == name for t in n.targets))
    return ast.literal_eval(node.value)


def kind_verdicts() -> dict:
    out = _literal(VERDICTS, "KIND_VERDICTS")
    for path in sorted(VERDICTS.parent.glob("_kind_verdicts_*.py")):
        for platform, kinds in _literal(path, "VERDICTS").items():
            out[platform] = dict(sorted({**out[platform], **kinds}.items()))
    return out


def table_rows(text: str, heading: str = HEADING) -> list[list[str]]:
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        return []
    table = []
    for line in lines[start + 1:]:
        if line.startswith("|"):
            table.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif table:
            break
    return table


def table_reasons(rows: list[list[str]]) -> list[str]:
    return [normalise(r) for row in rows[2:] for r in _TICKED.findall(row[0])]


def raised_reasons(shim: type) -> set[str]:
    out: set[str] = set()
    for cls in shim.__mro__:
        try:
            source = inspect.getsource(cls)
        except (OSError, TypeError):
            continue
        out |= set(_RAISED.findall(source))
        names = vars(sys.modules[cls.__module__])
        for error, name in _CONSTRUCTED.findall(source):
            prefix = getattr(names.get(error), "prefix", None)
            if isinstance(names.get(error), type) and issubclass(names[error], Exception) and isinstance(prefix, str):
                out.add(f"{prefix}{name}")
    return out


def _assigned(fn: ast.FunctionDef, name: str) -> ast.expr:
    for n in ast.walk(fn):
        if isinstance(n, ast.NamedExpr) and n.target.id == name:
            return n.value
        if isinstance(n, ast.Assign) and any(getattr(t, "id", None) == name for t in n.targets):
            return n.value
    raise LookupError(f"{fn.name}: {name} is never assigned")


def _branches(fn: ast.FunctionDef, name: str) -> list[str]:
    source = next(n.func.value.id for n in ast.walk(_assigned(fn, name))
                  if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "items")
    return [k.value for k in _assigned(fn, source).keys]


PASSED_ON = {("check_sendable", "reason"), ("_mass_broadcast", "reason")}


def _shim_sources(shim: type) -> list[str]:
    out = []
    for cls in shim.__mro__:
        try:
            out.append(Path(inspect.getsourcefile(cls)).read_text())
        except (OSError, TypeError):
            continue
    return list(dict.fromkeys(out))


def dynamic_reasons(shim: type, source: str | None = None) -> frozenset[str]:
    out = set()
    for text in [source] if source is not None else _shim_sources(shim):
        for fn in (n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)):
            for kw in (k for r in ast.walk(fn) if isinstance(r, ast.Raise)
                       for k in ast.walk(r) if isinstance(k, ast.keyword) and k.arg == "reason"):
                value = kw.value
                if isinstance(value, ast.Constant):
                    out.add(value.value)
                elif isinstance(value, ast.JoinedStr):
                    head, var = value.values
                    out |= {head.value + b for b in _branches(fn, var.value.id)}
                elif isinstance(value, ast.Attribute) and getattr(value.value, "id", None) == "self":
                    out.add(getattr(shim, value.attr))
                elif (fn.name, ast.unparse(value)) not in PASSED_ON:
                    raise ValueError(f"{fn.name}: reason={ast.unparse(value)} is no shape this test reads")
    return frozenset(out)


def expected_reasons(platform, lacks, verdicts: dict, lanes=LIVE_CHECK_LANES,
                     rules=smart_list_rules.RULE_REFUSALS,
                     gate=BROADCAST_REFUSALS | BROADCAST_CALLER_REFUSALS) -> set[str]:
    out = {platforms.lack_reason(lack) for lack in lacks} | {UNKNOWN_ROW}
    out |= {f"{PLATFORM_LACKS_PREFIX}{n}" for n in lanes} | set(rules) | set(gate)
    shim = platform.backend.Shim
    out |= {method_reason(shim, n) for n in dir(shim) if classify(shim, n)[0] not in ("built", "missing")}
    out |= set(shim.SEND_REFUSALS.values()) | raised_reasons(shim) | dynamic_reasons(shim)
    for branches in verdicts.get(platform.key, {}).values():
        for verdict in branches.values():
            head, _, tail = verdict.partition(":")
            if head == "gated":
                out.add(tail)
    return {normalise(r) for r in out}


def registry_reasons(registry, lacks, verdicts: dict, *args, **kw) -> set[str]:
    return set().union(*(expected_reasons(p, lacks, verdicts, *args, **kw) for p in registry if p.backend is not None))


def platform_failures(registry, docs: dict[str, str], lacks, verdicts: dict, **shared) -> dict[str, list[str]]:
    expected: dict[str, set[str]] = {}
    for p in registry:
        if p.backend is not None:
            expected.setdefault(DOC_HOST.get(p.key, p.key), set()).update(
                expected_reasons(p, lacks, verdicts, **shared))
    return {key: failures(table_rows(docs[key]), want) if key in docs else [f"no parity doc for {key}"]
            for key, want in expected.items()}


def _texts() -> dict[str, str]:
    return {key: doc.read_text() for key, doc in PARITY_DOCS.items()}


def failures(rows: list[list[str]], expected: set[str]) -> list[str]:
    if not rows:
        return [f"no table under {HEADING!r}"]
    out = []
    if rows[0] != COLUMNS:
        out.append(f"columns {rows[0]} != {COLUMNS}")
    out += [f"row {r[0]!r} has {len(r)} cells" for r in rows[2:] if len(r) != len(COLUMNS)]
    got = table_reasons(rows)
    out += [f"reason in more than one row: {r}" for r in sorted({r for r in got if got.count(r) > 1})]
    out += [f"refusal without a Lift row: {r}" for r in sorted(expected - set(got))]
    out += [f"Lift row for no refusal: {r}" for r in sorted(set(got) - expected)]
    return out


def case_lift_table_matches_every_refusal():
    texts = _texts()
    for key, text in texts.items():
        rows = table_rows(text)
        print(f"{key}: {len(rows[2:])} Lift rows, {len(table_reasons(rows))} reasons")
    got = platform_failures(platforms.ALL, texts, tuple(platforms.Lack), kind_verdicts())
    problems = [f"{key}: {p}" for key, found in got.items() for p in found]
    assert not problems, f"{len(problems)} Lift-table failures:\n  " + "\n  ".join(problems)


def case_no_phase_1b_row_claims_a_live_check_pass():
    for doc in PARITY_DOCS.values():
        rows = [line for line in doc.read_text().splitlines() if line.startswith("|")]
        assert not [r for r in rows if "✅ `Live check" in r], doc


WHERE = COLUMNS.index("Where it refuses")


def fanvue_gate_failures(rows: list[list[str]], fanvue) -> list[str]:
    import fanvue_earnings

    by_reason = {normalise(r): row for row in rows[2:] for r in _TICKED.findall(row[0])}
    out = []
    for method, name in fanvue_earnings.EarningsMixin.LACK_GATED.items():
        lack = platforms.Lack[name]
        held, row = lack in fanvue.lacks, by_reason.get(platforms.lack_reason(lack))
        named = row is not None and "Fanvue: " in row[WHERE] and f"`{method}`" in row[WHERE]
        if held and not named:
            out.append(f"{platforms.lack_reason(lack)}: Fanvue holds {name} but the row does not name `{method}`")
        elif named and not held:
            out.append(f"{platforms.lack_reason(lack)}: the row names Fanvue's `{method}` but Fanvue lifted {name}")
    return out


def case_each_fanvue_lack_gated_read_is_named_in_its_row_while_fanvue_holds_the_lack():
    assert fanvue_gate_failures(table_rows(PARITY.read_text()), platforms.FANVUE) == []


def fanvue_sweep_failures(rows: list[list[str]], fanvue) -> list[str]:
    by_reason = {normalise(r): row for row in rows[2:] for r in _TICKED.findall(row[0])}
    out = []
    for kind, lack in platforms.SWEEP_LACKS.items():
        reason, row = platforms.lack_reason(lack), by_reason.get(platforms.lack_reason(lack))
        held = lack in fanvue.lacks and kind in (fanvue.open_kinds or ())
        named = row is not None and f"Fanvue: `{kind}` is an open kind" in row[WHERE]
        if held and not named:
            out.append(f"{reason}: Fanvue holds {lack.name} on its open `{kind}` but the row does not name it")
        elif named and not held:
            out.append(f"{reason}: the row names Fanvue's `{kind}` but Fanvue lifted {lack.name}")
    return out


def case_each_fanvue_open_kind_held_by_a_sweep_lack_is_named_in_its_row():
    assert fanvue_sweep_failures(table_rows(PARITY.read_text()), platforms.FANVUE) == []


_RENEWAL_STATE_FANVUE = re.compile(r"; Fanvue: `expiry_message` is an open kind.*?`service/tests/test_fanvue_renewal_state\.py`\)")


def renewal_state_lifted_doc(text: str) -> str:
    lifted, n = _RENEWAL_STATE_FANVUE.subn("", text)
    assert n == 1, n
    return lifted


def renewal_lifted_verdicts() -> dict:
    out = kind_verdicts()
    for name, var in (("lifecycle", "_LIFTED"), ("smart_list_sync", "_RENEWAL_LIFTED")):
        for kind, branches in _literal(VERDICTS.parent / f"_kind_verdicts_{name}.py", var).items():
            out["fanvue"] = {**out["fanvue"], kind: {**out["fanvue"][kind], **branches}}
    return out


def case_the_renewal_state_lift_keeps_its_row_for_fansly_and_drops_only_the_fanvue_clause():
    import dataclasses

    lifted = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - {platforms.Lack.RENEWAL_STATE})
    registry = (platforms.ONLYFANS, platforms.FANSLY, lifted)
    shipped, narrowed = PARITY.read_text(), renewal_state_lifted_doc(PARITY.read_text())
    assert failures(table_rows(narrowed), registry_reasons(registry, tuple(platforms.Lack),
                                                           renewal_lifted_verdicts())) == []
    assert fanvue_sweep_failures(table_rows(narrowed), lifted) == []
    assert fanvue_gate_failures(table_rows(narrowed), lifted) == []
    assert fanvue_sweep_failures(table_rows(shipped), lifted) == [
        "platform_lacks:renewal_state: the row names Fanvue's `expiry_message` but Fanvue lifted RENEWAL_STATE"]
    assert fanvue_sweep_failures(table_rows(narrowed), platforms.FANVUE) == [
        "platform_lacks:renewal_state: Fanvue holds RENEWAL_STATE on its open `expiry_message` but the row does not "
        "name it"]
    fanvue = renewal_lifted_verdicts()["fanvue"]
    assert fanvue["expiry_message"] == {"run": "same", "forced": "same", "dry": "same"}, fanvue["expiry_message"]
    assert fanvue["smart_list_sync"]["renewal"] == "same"
    assert "renewal_state" not in repr(fanvue), fanvue


_ROSTER_CLAUSES = {
    platforms.Lack.LAPSE_DETECTION: (
        re.compile(r"; Fanvue: `expired_message` is an open kind.*?`service/tests/test_fanvue_lapse_return\.py`\)"),
        "_LAPSE_LIFTED"),
    platforms.Lack.RETURN_DETECTION: (
        re.compile(r"; Fanvue: `resubscribe_message` is an open kind.*?`service/tests/test_fanvue_lapse_return\.py`\)"),
        "_RETURN_LIFTED"),
}


def _held(lacks) -> list:
    return [lack for lack in _ROSTER_CLAUSES if lack in lacks and lack in platforms.FANVUE.lacks]


def roster_lifted_doc(text: str, *lacks) -> str:
    for lack in _held(lacks):
        text, n = _ROSTER_CLAUSES[lack][0].subn("", text)
        assert n == 1, (lack, n)
    return text


def roster_lifted_verdicts(*lacks) -> dict:
    out = kind_verdicts()
    for lack in _held(lacks):
        for kind, branches in _literal(VERDICTS.parent / "_kind_verdicts_lifecycle.py", _ROSTER_CLAUSES[lack][1]).items():
            out["fanvue"] = {**out["fanvue"], kind: {**out["fanvue"][kind], **branches}}
    return out


def roster_lifted_fanvue(*lacks):
    import dataclasses

    return dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - set(lacks),
                               confirms_empty_active_roster=True)


def case_the_lapse_detection_lift_keeps_its_row_for_fansly_and_drops_only_the_fanvue_clause():
    lapse = platforms.Lack.LAPSE_DETECTION
    lifted = roster_lifted_fanvue(lapse)
    registry = (platforms.ONLYFANS, platforms.FANSLY, lifted)
    shipped, narrowed = PARITY.read_text(), roster_lifted_doc(PARITY.read_text(), lapse)
    assert failures(table_rows(narrowed), registry_reasons(registry, tuple(platforms.Lack),
                                                           roster_lifted_verdicts(lapse))) == []
    assert fanvue_sweep_failures(table_rows(narrowed), lifted) == []
    assert fanvue_gate_failures(table_rows(narrowed), lifted) == []
    assert fanvue_sweep_failures(table_rows(shipped), lifted) == [
        "platform_lacks:lapse_detection: the row names Fanvue's `expired_message` but Fanvue lifted LAPSE_DETECTION"]
    assert fanvue_sweep_failures(table_rows(narrowed), platforms.FANVUE) == [
        "platform_lacks:lapse_detection: Fanvue holds LAPSE_DETECTION on its open `expired_message` but the row does "
        "not name it"]
    fanvue = roster_lifted_verdicts(lapse)["fanvue"]
    assert fanvue["expired_message"] == {"run": "same", "forced": "same", "dry": "same"}, fanvue["expired_message"]
    assert "lapse_detection" not in repr(fanvue) and "return_detection" in repr(fanvue), fanvue


def case_the_return_detection_lift_on_the_lapse_keeps_its_row_for_fansly_and_drops_only_the_fanvue_clause():
    both = (platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION)
    lifted = roster_lifted_fanvue(*both)
    registry = (platforms.ONLYFANS, platforms.FANSLY, lifted)
    narrowed = roster_lifted_doc(PARITY.read_text(), *both)
    assert failures(table_rows(narrowed), registry_reasons(registry, tuple(platforms.Lack),
                                                           roster_lifted_verdicts(*both))) == []
    assert fanvue_sweep_failures(table_rows(narrowed), lifted) == []
    assert fanvue_sweep_failures(table_rows(roster_lifted_doc(PARITY.read_text(), both[0])), lifted) == [
        "platform_lacks:return_detection: the row names Fanvue's `resubscribe_message` but Fanvue lifted "
        "RETURN_DETECTION"]
    fanvue = roster_lifted_verdicts(*both)["fanvue"]
    assert fanvue["resubscribe_message"] == {"run": "same", "forced": "same", "dry": "same"}
    assert "return_detection" not in repr(fanvue) and "lapse_detection" not in repr(fanvue), fanvue


FANVUE_W_READS = {platforms.Lack.UNREAD_TOTAL: "/admin/accounts/roster-counts",
                  platforms.Lack.WALL_MEDIA: "/admin/vault/wall-media",
                  platforms.Lack.PROMOTION_TYPE: "/admin/promotions"}


def case_each_fanvue_lack_row_names_the_w_read_that_lifts_it():
    rows = {normalise(r): row for row in table_rows(PARITY.read_text())[2:] for r in _TICKED.findall(row[0])}
    for lack, route in FANVUE_W_READS.items():
        assert lack in platforms.FANVUE.lacks, lack
        row = rows[platforms.lack_reason(lack)]
        assert f"W read of `{route}` on the sandbox session" in row[COLUMNS.index("Owner action")], row
        assert "56" in row[COLUMNS.index("Ticket")], row


ORDER_HEADING = "## Fanvue Lift order"
ORDER_COLUMNS = ["#", "Method", "Branch", "Grant", "Live check"]
FANVUE_LIFT_ORDER = [("send_message", ""), ("unsend_message", ""), ("send_media_message", ""),
                     ("send_mass_message", ""), ("send_mass_message", "media"),
                     ("send_mass_message", "exclude_lists"), ("unsend_mass_message", "unsend"), ("delete_list", "")]
_LIVE_CHECK_CELL = re.compile(r"^Live check \d{4}-\d{2}-\d{2}, Relay [0-9a-f]{7,40}$")


def order_rows(text: str) -> list[list[str]]:
    return table_rows(text, ORDER_HEADING)


def row_live(shim: type, method: str, branch: str, allowed: frozenset[str]) -> bool:
    return classify(shim, method)[0] != "live_check" and (not branch or branch in allowed)


def order_failures(rows: list[list[str]], shim: type, allowed: frozenset[str]) -> list[str]:
    if not rows:
        return [f"no table under {ORDER_HEADING!r}"]
    out = [] if rows[0] == ORDER_COLUMNS else [f"columns {rows[0]} != {ORDER_COLUMNS}"]
    body = [[c.strip("`") for c in r] for r in rows[2:]]
    got = [(r[1], r[2]) for r in body]
    if got != FANVUE_LIFT_ORDER:
        out.append(f"order {got} != {FANVUE_LIFT_ORDER}")
    out += [f"row {r[0]} numbered out of order" for i, r in enumerate(body, 1) if r[0] != str(i)]
    gated = {n for n in dir(shim) if classify(shim, n)[0] == "live_check"}
    out += [f"Live-check method without an order row: {m}" for m in sorted(gated - {m for m, _ in got})]
    out += [f"allowed Branch without an order row: {b}" for b in sorted(allowed - {b for _, b in got if b})]
    gap = None
    for r in body:
        method, branch, cell = r[1], r[2], r[4]
        name = f"{method}:{branch}" if branch else method
        live = row_live(shim, method, branch, allowed)
        if cell and not _LIVE_CHECK_CELL.match(cell):
            out.append(f"{name}: cell {cell!r} is not 'Live check <date>, Relay <sha>'")
        elif live and not cell:
            out.append(f"{name}: live without a Live check record")
        elif cell and not live:
            out.append(f"{name}: still held, so its Live check cell must stay empty, got {cell!r}")
        elif cell and gap:
            out.append(f"{name}: Live check recorded before {gap}'s")
        if not cell:
            gap = gap or name
    return out


def case_fanvue_lift_order_has_one_row_per_method_and_branch_with_its_live_check_cell():
    import fanvue_backend

    shim = fanvue_backend.Shim
    problems = order_failures(order_rows(PARITY.read_text()), shim, shim.BROADCAST_BRANCHES_ALLOWED)
    assert not problems, "\n  ".join(problems)


def _order_doc(*rows: tuple[str, str, str]) -> str:
    body = "\n".join(f"| {i} | `{m}` | {b} | g | {c} |" for i, (m, b, c) in enumerate(rows, 1))
    return f"x\n{ORDER_HEADING}\n\n| {' | '.join(ORDER_COLUMNS)} |\n|{'---|' * 5}\n{body}\n\nafter\n"


def _order_shim(**verdicts: str) -> type:
    shim = type("Shim", (), {})
    for name, verdict in verdicts.items():
        fn = lambda self: None
        if verdict != "built":
            setattr(fn, f"platform_{verdict}", "why")
        setattr(shim, name, fn)
    return shim


_ORDER_SHIM = dict(send_message="built", unsend_message="live_check", send_media_message="live_check",
                   send_mass_message="live_check", unsend_mass_message="live_check", delete_list="live_check")
_REC = "Live check 2026-12-04, Relay 1d2d116ad8"
_ORDER_FULL = [(m, b, _REC if m == "send_message" else "") for m, b in FANVUE_LIFT_ORDER]
_BRANCHES = frozenset({"media", "exclude_lists", "unsend"})


def _fails(rows, shim=None, branches=_BRANCHES) -> list[str]:
    return order_failures(order_rows(_order_doc(*rows)), shim or _order_shim(**_ORDER_SHIM), branches)


def _filled(n: int) -> list[tuple[str, str, str]]:
    return [(m, b, _REC if i < n else "") for i, (m, b, _) in enumerate(_ORDER_FULL)]


def case_order_fake_passes_and_each_drift_fails():
    shim = _order_shim(**_ORDER_SHIM)
    assert _fails(_ORDER_FULL) == []
    assert _fails([_ORDER_FULL[1], _ORDER_FULL[0], *_ORDER_FULL[2:]])[0].startswith("order ")
    assert _fails([*_ORDER_FULL[:-1], ("delete_list", "", "Live check 2026-12-05, Relay abcdef1")]) == [
        "delete_list: still held, so its Live check cell must stay empty, got 'Live check 2026-12-05, Relay abcdef1'"]
    assert _fails([("send_message", "", ""), *_ORDER_FULL[1:]]) == ["send_message: live without a Live check record"]
    assert _fails([("send_message", "", "done"), *_ORDER_FULL[1:]]) == [
        "send_message: cell 'done' is not 'Live check <date>, Relay <sha>'"]
    assert _fails(_ORDER_FULL, _order_shim(**_ORDER_SHIM, mark_chat_read="live_check")) == [
        "Live-check method without an order row: mark_chat_read"]
    assert _fails(_ORDER_FULL, branches=_BRANCHES | {"filters"}) == ["allowed Branch without an order row: filters"]
    renumbered = _order_doc(*_ORDER_FULL).replace("| 2 | `unsend_message`", "| 7 | `unsend_message`")
    assert order_failures(order_rows(renumbered), shim, _BRANCHES) == ["row 7 numbered out of order"]
    assert order_failures(order_rows("no heading"), shim, _BRANCHES) == [f"no table under {ORDER_HEADING!r}"]


def case_a_branch_lifts_on_its_own_record_not_its_parents():
    lifted = _order_shim(**{**_ORDER_SHIM, "unsend_message": "built", "send_media_message": "built",
                            "send_mass_message": "built"})
    assert _fails(_filled(4), lifted, frozenset({"unsend"})) == []
    assert _fails(_filled(4), lifted) == ["send_mass_message:media: live without a Live check record",
                                          "send_mass_message:exclude_lists: live without a Live check record"]
    assert _fails(_filled(5), lifted, frozenset({"unsend"})) == [
        "send_mass_message:media: still held, so its Live check cell must stay empty, got "
        "'Live check 2026-12-04, Relay 1d2d116ad8'"]
    assert row_live(lifted, "unsend_mass_message", "unsend", _BRANCHES) is False
    early = _order_shim(**{**_ORDER_SHIM, "send_media_message": "built"})
    rows = [_ORDER_FULL[0], _ORDER_FULL[1], ("send_media_message", "", _REC), *_ORDER_FULL[3:]]
    assert _fails(rows, early) == ["send_media_message: Live check recorded before unsend_message's"]


def case_counted_reason_collapses_to_its_row():
    assert normalise("x:contact_guard:3") == "x:contact_guard"
    assert normalise("platform_lacks:create_post:media") == "platform_lacks:create_post:media"
    assert normalise("x:1:2") == "x:1"


def _doc(*reasons: str) -> str:
    rows = "\n".join(f"| {' '.join(f'`{r}`' for r in group)} | a | b | c | d | e | f |" for group in reasons)
    return f"{HEADING}\n\n| {' | '.join(COLUMNS)} |\n|{'---|' * len(COLUMNS)}\n{rows}\n\nafter\n| `stray` |\n"


def _fake_platform(key="fake", **marks):
    shim = type("Shim", (), {"SEND_REFUSALS": {"tagged_users": "platform_lacks:tagged_users"}})
    for name, verdict in marks.items():
        fn = lambda self: None
        setattr(fn, f"platform_{verdict}", "why")
        setattr(shim, name, fn)
    return SimpleNamespace(key=key, backend=SimpleNamespace(Shim=shim))


_LACKS = (platforms.Lack.REFERRALS,)
_VERDICTS = {"fake": {"k": {"run": "same", "x": "gated:x:contact_guard:3"}}}
_FULL = (("platform_lacks:referrals",), ("platform_lacks:pin", "platform_lacks:tagged_users"),
         ("x:contact_guard", UNKNOWN_ROW))


def _fake_failures(text: str, platform=None, lacks=_LACKS, verdicts=None, lanes=frozenset(),
                   gate=frozenset()) -> list[str]:
    return failures(table_rows(text), expected_reasons(platform or _fake_platform(pin="blocked"), lacks,
                                                       verdicts or _VERDICTS, lanes, frozenset(), gate))


def case_full_fake_table_passes():
    assert _fake_failures(_doc(*_FULL)) == []


def case_removed_row_fails():
    assert _fake_failures(_doc(*_FULL[:2])) == [
        f"refusal without a Lift row: {UNKNOWN_ROW}", "refusal without a Lift row: x:contact_guard"]


def case_new_marker_without_row_fails():
    got = _fake_failures(_doc(*_FULL), platform=_fake_platform(pin="blocked", nudge="live_check"))
    assert got == ["refusal without a Lift row: platform_lacks:nudge"], got


def case_a_marker_with_its_own_reason_needs_that_reason_row():
    platform = _fake_platform(pin="blocked")
    platform.backend.Shim.pin.refusal_reason = "not_built:pin"
    got = _fake_failures(_doc(*_FULL), platform=platform)
    assert got == ["refusal without a Lift row: not_built:pin", "Lift row for no refusal: platform_lacks:pin"], got


def case_new_lane_without_row_fails():
    got = _fake_failures(_doc(*_FULL), lanes=frozenset({"priority_mass"}))
    assert got == ["refusal without a Lift row: platform_lacks:priority_mass"], got


def case_new_lack_without_row_fails():
    got = _fake_failures(_doc(*_FULL), lacks=(platforms.Lack.REFERRALS, platforms.Lack.TIP_LEDGER))
    assert got == ["refusal without a Lift row: platform_lacks:tip_ledger"], got


class _RaisingShim:
    SEND_REFUSALS = {"tagged_users": "platform_lacks:tagged_users"}

    def read(self):
        return dict(reason="platform_lacks:raised_only")


def case_new_raised_reason_without_row_fails():
    got = _fake_failures(_doc(*_FULL), platform=SimpleNamespace(key="fake", backend=SimpleNamespace(Shim=_RaisingShim)))
    assert got == ["refusal without a Lift row: platform_lacks:raised_only",
                   "Lift row for no refusal: platform_lacks:pin"], got
    assert raised_reasons(type("Shim", (), {})) == set()


def case_new_gated_reason_without_row_fails():
    verdicts = {"fake": {**_VERDICTS["fake"], "j": {"run": "gated:platform_lacks:create_post:media"}}}
    got = _fake_failures(_doc(*_FULL), verdicts=verdicts)
    assert got == ["refusal without a Lift row: platform_lacks:create_post:media"], got


def case_new_gate_reason_without_row_fails():
    got = _fake_failures(_doc(*_FULL), gate=frozenset({"platform_lacks:send_mass_message:media"}))
    assert got == ["refusal without a Lift row: platform_lacks:send_mass_message:media"], got


def case_row_for_no_refusal_and_duplicate_fail():
    got = _fake_failures(_doc(*_FULL, ("platform_lacks:gone", "platform_lacks:referrals")))
    assert got == ["reason in more than one row: platform_lacks:referrals", "Lift row for no refusal: platform_lacks:gone"], got


def case_set_equality_ignores_cell_content_cell_grammar_is_fansly_test_lift_table():
    text = _doc(*_FULL).replace("| a | b | c | d | e | f |", "| a | owner: | owner: | owner: | owner: | owner: |", 1)
    assert _fake_failures(text) == []


def _drop_reason(text: str, reason: str) -> str:
    lines = text.splitlines(keepends=True)
    start = lines.index(HEADING + "\n")
    i = next(i for i in range(start, len(lines)) if lines[i].startswith("|")
             and f"`{reason}`" in lines[i].split("|")[1])
    lines[i] = lines[i].replace(f"`{reason}`", "", 1)
    return "".join(lines)


def case_fansly_doc_missing_one_of_its_own_reasons_fails():
    shim = platforms.FANSLY.backend.Shim
    reason = min(f"{PLATFORM_LACKS_PREFIX}{n}" for n in dir(shim) if classify(shim, n)[0] not in ("built", "missing"))
    texts = _texts()
    clean = platform_failures(platforms.ALL, texts, tuple(platforms.Lack), kind_verdicts())
    got = platform_failures(platforms.ALL, {**texts, "fansly": _drop_reason(texts["fansly"], reason)},
                            tuple(platforms.Lack), kind_verdicts())
    assert got == {**clean, "fansly": [*clean["fansly"], f"refusal without a Lift row: {reason}"]}, got


def case_each_platform_is_held_to_its_own_doc():
    registry = (SimpleNamespace(key="onlyfans", backend=None), _fake_platform("a", pin="blocked"),
                _fake_platform("b", pin="blocked", nudge="live_check"))
    verdicts = {"a": _VERDICTS["fake"], "b": _VERDICTS["fake"]}
    none = dict(lanes=frozenset(), rules=frozenset(), gate=frozenset())

    def check(docs):
        return platform_failures(registry, docs, _LACKS, verdicts, **none)
    full = _doc(*_FULL)
    assert check({"a": full, "b": _doc(*_FULL, ("platform_lacks:nudge",))}) == {"a": [], "b": []}
    assert check({"a": full, "b": full}) == {"a": [], "b": ["refusal without a Lift row: platform_lacks:nudge"]}
    assert check({"a": full}) == {"a": [], "b": ["no parity doc for b"]}


def case_gated_reasons_count_only_for_their_own_platform():
    platform = _fake_platform(pin="blocked")
    verdicts = {**_VERDICTS, "other": {"k": {"run": "gated:platform_lacks:other_only"}}}
    assert _fake_failures(_doc(*_FULL), platform=platform, verdicts=verdicts) == []


REFUSAL_CLASS_SHIMS = frozenset({"fanvue"})


def case_dynamic_reasons_read_every_backend_shim():
    for p in platforms.ALL:
        if p.backend is not None and p.key not in REFUSAL_CLASS_SHIMS:
            assert dynamic_reasons(p.backend.Shim), p.key
    assert platforms.FANSLY.backend.Shim.ROSTER_INCOMPLETE in dynamic_reasons(platforms.FANSLY.backend.Shim)


def case_bad_header_and_missing_table_fail():
    assert _fake_failures(_doc(*_FULL).replace("| Ticket |", "| Tix |"))[0].startswith("columns ")
    assert _fake_failures("no heading") == [f"no table under {HEADING!r}"]


if __name__ == "__main__":
    _harness.run()
