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
               "privacy": ROOT / "privacy" / "PRIVACY_PARITY_STATUS.md",
               "loyalfans": ROOT / "loyalfans" / "LOYALFANS_PARITY_STATUS.md"}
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


PASSED_ON = {("check_sendable", "reason"), ("_mass_broadcast", "reason"), ("send_mass_message", "refused")}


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
    out |= {f"{NOT_BUILT_PREFIX}{n}" for n in lanes} | set(rules) | set(gate)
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


class _RaisingShim:
    SEND_REFUSALS = {"tagged_users": "platform_lacks:tagged_users"}

    def read(self):
        return dict(reason="platform_lacks:raised_only")


def _drop_reason(text: str, reason: str) -> str:
    lines = text.splitlines(keepends=True)
    start = lines.index(HEADING + "\n")
    i = next(i for i in range(start, len(lines)) if lines[i].startswith("|")
             and f"`{reason}`" in lines[i].split("|")[1])
    lines[i] = lines[i].replace(f"`{reason}`", "", 1)
    return "".join(lines)


REFUSAL_CLASS_SHIMS = frozenset({"fanvue"})


if __name__ == "__main__":
    _harness.run()
