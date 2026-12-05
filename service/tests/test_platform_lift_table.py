#!/usr/bin/env python3
import _harness

import ast
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import platforms
import smart_list_rules
from side_effect_gate import (BROADCAST_CALLER_REFUSALS, BROADCAST_REFUSALS, LIVE_CHECK_LANES, PLATFORM_LACKS_PREFIX,
                              PLATFORM_UNKNOWN_PREFIX, classify)

ROOT = Path(__file__).resolve().parents[2]
PARITY_DOCS = {"fansly": ROOT / "fansly" / "FANSLY_PARITY_STATUS.md",
               "privacy": ROOT / "privacy" / "PRIVACY_PARITY_STATUS.md"}
VERDICTS = Path(__file__).resolve().parent / "test_platform_kind_verdicts.py"
HEADING = "## Lift table"
COLUMNS = ["Reason", "Where it refuses", "Grade + evidence", "Lifted by", "Owner action", "Follow-up PR", "Ticket"]
UNKNOWN_ROW = f"{PLATFORM_UNKNOWN_PREFIX}<key>"

_COUNTED = re.compile(r":\d+$")
_TICKED = re.compile(r"`([^`]+)`")
_RAISED = re.compile(rf'reason="({PLATFORM_LACKS_PREFIX}[^"{{]+)"')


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


def table_rows(text: str) -> list[list[str]]:
    lines = text.splitlines()
    try:
        start = lines.index(HEADING)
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
            out |= set(_RAISED.findall(inspect.getsource(cls)))
        except (OSError, TypeError):
            continue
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
    out |= {f"{PLATFORM_LACKS_PREFIX}{n}" for n in dir(shim) if classify(shim, n)[0] not in ("built", "missing")}
    out |= set(shim.SEND_REFUSALS.values()) | raised_reasons(shim) | dynamic_reasons(shim)
    for branches in verdicts.get(platform.key, {}).values():
        for verdict in branches.values():
            head, _, tail = verdict.partition(":")
            if head == "gated":
                out.add(tail)
    return {normalise(r) for r in out}


def platform_failures(registry, docs: dict[str, str], lacks, verdicts: dict, **shared) -> dict[str, list[str]]:
    out = {}
    for p in registry:
        if p.backend is None:
            continue
        text = docs.get(p.key)
        out[p.key] = (failures(table_rows(text), expected_reasons(p, lacks, verdicts, **shared)) if text is not None
                      else [f"no parity doc for {p.key}"])
    return out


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


def case_dynamic_reasons_read_every_backend_shim():
    for p in platforms.ALL:
        if p.backend is not None:
            assert dynamic_reasons(p.backend.Shim), p.key
    assert platforms.FANSLY.backend.Shim.ROSTER_INCOMPLETE in dynamic_reasons(platforms.FANSLY.backend.Shim)


def case_bad_header_and_missing_table_fail():
    assert _fake_failures(_doc(*_FULL).replace("| Ticket |", "| Tix |"))[0].startswith("columns ")
    assert _fake_failures("no heading") == [f"no table under {HEADING!r}"]


if __name__ == "__main__":
    _harness.run()
