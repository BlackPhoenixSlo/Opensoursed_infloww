import importlib.util
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "service" / "tests"))

import _harness  # noqa: E402
import platforms  # noqa: E402
import test_platform_lift_table as lift  # noqa: E402

_spec = importlib.util.spec_from_file_location("fansly_lift_rows", ROOT / "fansly" / "test_lift_table.py")
fansly_rows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fansly_rows)

DOC = HERE / "PRIVACY_PARITY_STATUS.md"
SHIM = HERE / "privacy_shim.py"
RECIPES = HERE / "RECIPES.md"
COL = fansly_rows.COL
PRIVACY = platforms.PRIVACY

_RECIPE = re.compile(r"RECIPES (\d+\.[a-z_]+)")
_LIVE_CHECK = re.compile(r"PLATFORM_LIVE_CHECK=<aid>:[a-z_]+(:fan=<id>)?")
_VERDICT_CELL = re.compile(r"\b(?:gated|noop|owner):\S")
_VERDICT_LINK = re.compile(r"\[`KIND_VERDICTS`\]\(([^)]+)\)")


def expected() -> set[str]:
    return lift.expected_reasons(PRIVACY, tuple(platforms.Lack), lift.kind_verdicts())


def check(text: str) -> list[str]:
    return lift.failures(lift.table_rows(text), expected())


def rows() -> list[list[str]]:
    return lift.table_rows(DOC.read_text())[2:]


def recipe_actions() -> set[str]:
    return set(re.findall(r"^\| (\d+\.[a-z_]+) \|", RECIPES.read_text(), re.M))


def lifted_by_problems(cell: str, known: set[str]) -> list[str]:
    if cell in ("Never", "code-only"):
        return []
    out, ranks = [], []
    for token in cell.split(" + "):
        if m := _RECIPE.fullmatch(token):
            ranks.append(0)
            if m.group(1) not in known:
                out.append(f"{token} is no Actions row in privacy/RECIPES.md")
        elif token in ("capture", "step 10"):
            ranks.append(0)
        elif token == "code-fix":
            ranks.append(2)
        elif _LIVE_CHECK.fullmatch(token):
            ranks.append(3)
        else:
            return [f"Lifted by does not parse: {cell!r}"]
    if ranks != sorted(ranks):
        out.append(f"Lifted by out of order: {cell!r}")
    return out


def evidence_path_problems(table: list[list[str]]) -> list[str]:
    out = []
    for row in table:
        for cited in re.findall(r"`([^`]+)`", row[COL["Grade + evidence"]]):
            path = re.split(r":\d+$", cited.split("#", 1)[0], maxsplit=1)[0]
            if fansly_rows._PATH.fullmatch(path) and not any((b / path).exists() for b in (ROOT, HERE)):
                out.append(f"{row[0]}: {cited} does not exist")
    return out


def _drop_row(text: str, i: int) -> str:
    lines = text.splitlines(keepends=True)
    start = lines.index(lift.HEADING + "\n")
    table = [n for n in range(start, len(lines)) if lines[n].startswith("|")]
    del lines[table[2 + i]]
    return "".join(lines)


def case_a_every_privacy_refusal_has_exactly_one_row():
    got = check(DOC.read_text())
    print(f"privacy: {len(rows())} Lift rows, {len(lift.table_reasons(lift.table_rows(DOC.read_text())))} reasons, "
          f"{len(expected())} expected")
    fansly_rows._report(got)


def case_a_dynamic_reasons_are_read_from_the_shim_source():
    got = lift.dynamic_reasons(PRIVACY.backend.Shim)
    assert {"peek_marks_read", "platform_lacks:list_chats:query", "platform_lacks:get_messages:offset"} <= got, got


def case_a_an_unknown_reason_shape_fails():
    try:
        lift.dynamic_reasons(PRIVACY.backend.Shim,
                             SHIM.read_text() + "\n\ndef f():\n    raise E('x', reason=SOME_CONST)\n")
    except ValueError as e:
        assert "f: reason=SOME_CONST" in str(e), e
    else:
        raise AssertionError("reason=SOME_CONST was skipped")


def case_a_deleting_any_row_fails():
    text = DOC.read_text()
    for i, row in enumerate(rows()):
        reasons = [lift.normalise(r) for r in lift._TICKED.findall(row[0])]
        got = check(_drop_row(text, i))
        assert got == [f"refusal without a Lift row: {r}" for r in sorted(reasons)], (row[0], got)


def case_b_every_lifted_by_parses_and_resolves_in_recipes():
    known = recipe_actions()
    assert known
    fansly_rows._report([f"{row[0]}: {p}" for row in rows()
                         for p in lifted_by_problems(row[COL["Lifted by"]], known)])


def case_b_fails_on_an_unknown_recipe_and_disorder():
    assert lifted_by_problems("RECIPES 9.nope", {"3.dm_send"}) == ["RECIPES 9.nope is no Actions row in privacy/RECIPES.md"]
    assert lifted_by_problems("code-fix + capture", set()) == ["Lifted by out of order: 'code-fix + capture'"]
    assert lifted_by_problems("§6.1", set()) == ["Lifted by does not parse: '§6.1'"]


def case_c_every_grade_evidence_path_exists():
    fansly_rows._report(evidence_path_problems(rows()))


def case_c_fails_on_a_missing_path():
    row = [""] * len(lift.COLUMNS)
    row[0] = "x"
    row[COL["Grade + evidence"]] = "M: `privacy/MISSING.md`"
    assert evidence_path_problems([row]) == ["x: privacy/MISSING.md does not exist"]


def case_d_no_owner_action_or_follow_up_pr_is_a_placeholder():
    fansly_rows._report([f"{row[0]}: {p}" for row in rows() for p in fansly_rows.owner_cell_problems(row)])


def case_e_links_the_verdict_table_and_holds_no_verdict_cell():
    text = DOC.read_text()
    links = _VERDICT_LINK.findall(text)
    assert links and all((HERE / link).resolve() == lift.VERDICTS for link in links), links
    assert not _VERDICT_CELL.findall(text), _VERDICT_CELL.findall(text)


if __name__ == "__main__":
    _harness.run()
