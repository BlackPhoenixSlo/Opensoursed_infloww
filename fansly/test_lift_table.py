import copy
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))

import _harness  # noqa: E402
import platforms  # noqa: E402
import test_platform_lift_table as lift  # noqa: E402

PARITY = lift.PARITY_DOCS["fansly"]
CAPTURE_TODO = ROOT / "fansly" / "capture" / "CAPTURE_TODO.md"
COL = {name: i for i, name in enumerate(lift.COLUMNS)}

_CAPTURE = re.compile(r"§(\d+\.\d+)")
_PROOF = re.compile(r"P\d+[a-z]?")
_LIVE_CHECK = re.compile(r"PLATFORM_LIVE_CHECK=(<aid>|\d+):[a-z_]+(:[a-z]+=(<id>|\d+))?")
_PATH = re.compile(r"(?:[\w.-]+/)+[\w.-]+|[\w.-]+\.(?:md|py|json|ts|tsx|js|har)")
_FOLLOW_UP = re.compile(r"#\d+\b.*|https://github\.com/\S+/pull/\d+.*|pending \S.*")


def lift_rows() -> list[list[str]]:
    return lift.table_rows(PARITY.read_text())[2:]


def capture_rows() -> set[str]:
    return {m.group(1) for m in re.finditer(r"^\| ([^|]+?) \|", CAPTURE_TODO.read_text(), re.M)}


def lifted_by_problems(cell: str, known: set[str]) -> list[str]:
    if cell in ("Never", "code-only"):
        return []
    out, ranks = [], []
    for token in cell.split(" + "):
        if m := _CAPTURE.fullmatch(token):
            ranks.append(0)
            if m.group(1) not in known:
                out.append(f"{token} is no row in CAPTURE_TODO.md")
        elif _PROOF.fullmatch(token):
            ranks.append(1)
            if token not in known:
                out.append(f"{token} is no row in CAPTURE_TODO.md")
        elif token == "code-fix":
            ranks.append(2)
        elif _LIVE_CHECK.fullmatch(token):
            ranks.append(3)
        else:
            return [f"Lifted by does not parse: {cell!r}"]
    if ranks != sorted(ranks):
        out.append(f"Lifted by out of order: {cell!r}")
    return out


def owner_cell_problems(row: list[str]) -> list[str]:
    out = [f"{col} is a placeholder: {row[COL[col]]!r}" for col in lift.COLUMNS
           if col not in ("Owner action", "Follow-up PR") and row[COL[col]].startswith("owner:")]
    for col in ("Owner action", "Follow-up PR"):
        cell = row[COL[col]]
        if not cell or "owner:" in cell or "TBD" in cell:
            out.append(f"{col} is a placeholder: {cell!r}")
    follow_up, never = row[COL["Follow-up PR"]], row[COL["Lifted by"]] == "Never"
    if never and follow_up != "none":
        out.append(f"Follow-up PR of a Never row is not none: {follow_up!r}")
    if not never and not _FOLLOW_UP.fullmatch(follow_up):
        out.append(f"Follow-up PR is not #<n>, a PR URL or pending <trigger>: {follow_up!r}")
    return out


def owner_verdicts(verdicts: dict) -> list[str]:
    return [f"{kind}.{branch}" for kind, branches in verdicts["fansly"].items()
            for branch, verdict in branches.items() if verdict.startswith("owner:")]


def _report(problems: list[str]) -> None:
    assert not problems, f"{len(problems)} failures:\n  " + "\n  ".join(problems)


def case_a_each_reason_in_exactly_one_row_and_the_set_equals_every_refusal():
    hosted = (platforms.FANSLY, platforms.FANVUE)
    _report(lift.platform_failures(hosted, {"fansly": PARITY.read_text()}, tuple(platforms.Lack), lift.kind_verdicts())["fansly"])


def case_b_every_lifted_by_parses_and_resolves_in_capture_todo():
    known = capture_rows()
    _report([f"{row[0]}: {p}" for row in lift_rows() for p in lifted_by_problems(row[COL["Lifted by"]], known)])


def evidence_path_problems(rows: list[list[str]]) -> list[str]:
    missing = []
    for row in rows:
        for cited in re.findall(r"`([^`]+)`", row[COL["Grade + evidence"]]):
            path = re.split(r":\d+$", cited.split("#", 1)[0], maxsplit=1)[0]
            if _PATH.fullmatch(path) and not any((base / path).exists() for base in (ROOT, PARITY.parent)):
                missing.append(f"{row[0]}: {cited} does not exist")
    return missing


def case_c_every_grade_evidence_path_exists():
    _report(evidence_path_problems(lift_rows()))


def case_c_fails_on_missing_yml_with_line_and_anchor():
    row = [""] * len(lift.COLUMNS)
    row[0] = "missing evidence"
    row[COL["Grade + evidence"]] = "W: `fansly/capture/missing-lift-evidence.yml:42#capture`"
    assert evidence_path_problems([row]) == [
        "missing evidence: fansly/capture/missing-lift-evidence.yml:42#capture does not exist",
    ]


def case_d_no_owner_action_or_follow_up_pr_is_a_placeholder():
    _report([f"{row[0]}: {p}" for row in lift_rows() for p in owner_cell_problems(row)])


def case_e_no_fansly_verdict_is_owner():
    _report(owner_verdicts(lift.kind_verdicts()))


def case_e_fails_on_an_owner_verdict_in_a_copy():
    mutated = copy.deepcopy(lift.kind_verdicts())
    kind = next(iter(mutated["fansly"]))
    branch = next(iter(mutated["fansly"][kind]))
    mutated["fansly"][kind][branch] = "owner:NN"
    assert owner_verdicts(mutated) == [f"{kind}.{branch}"], "(e) cannot see owner:NN in a copy"


if __name__ == "__main__":
    _harness.run()
