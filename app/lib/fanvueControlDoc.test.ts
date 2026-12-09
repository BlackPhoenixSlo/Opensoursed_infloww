import { describe, expect, it } from "vitest";
import { join } from "node:path";

import { FANVUE_CONTROL_TABLE, REGENERATE, controlTableDoc, rowProblems, staticControlStatus } from "@/lib/fanvueControlDoc";
import { FANVUE_CONTROLS, type ControlRow, type ControlStatus } from "@/lib/fanvueControls";
import { INVENTORY } from "@/lib/fanvueManagerRoute";

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;

const doc = controlTableDoc(FANVUE_CONTROL_TABLE);
const row = (id: string, page: ControlRow["page"] = "/vault"): ControlRow => ({ id, page, label: id, backs: "none" });

describe("docs/fanvue-manager-controls.md", () => {
  it(`matches the Control table (regenerate: ${REGENERATE})`, async () => {
    await expect(doc).toMatchFileSnapshot(join(__dirname, "../../docs/fanvue-manager-controls.md"));
  });

  it("names its regenerate command, then totals, pages and the Not yet section", () => {
    expect(doc).toContain(REGENERATE);
    const at = ["## Totals", "## Pages", "## Not yet"].map((h) => doc.indexOf(`\n${h}\n`));
    expect(at.every((i) => i > 0)).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
  });

  it("lists every control row exactly once under Pages, with its status and totals that add up", () => {
    const pages = doc.split("\n## Pages\n")[1].split("\n## Not yet\n")[0];
    const ids = [...pages.matchAll(/^\| `([^`]+)` \|/gm)].map((m) => m[1]);
    expect(ids).toEqual(expect.arrayContaining(FANVUE_CONTROLS.map((r) => r.id)));
    expect(ids).toHaveLength(FANVUE_CONTROLS.length);
    const n = { wired: 0, lacks: 0, not_wired: 0, hidden: 0 };
    for (const r of FANVUE_CONTROLS) {
      const st = staticControlStatus(r);
      n[st.status === "greyed" ? st.kind : st.status] += 1;
    }
    expect(doc).toContain(`| Wired | ${n.wired} |`);
    expect(doc).toContain(`| Greyed, Lacks | ${n.lacks} |`);
    expect(doc).toContain(`| Greyed, Not wired | ${n.not_wired} |`);
    expect(doc).toContain(`| Hidden | ${n.hidden} |`);
    expect(doc).toContain(`| Total | ${FANVUE_CONTROLS.length} |`);
  });

  it("puts pages in registry order", () => {
    const heads = [...doc.matchAll(/^### `([^`]+)` · /gm)].map((m) => m[1]);
    expect(heads).toEqual(INVENTORY.map((r) => r.pattern));
  });

  it("lists every Not wired control once under Not yet, under its park", () => {
    const notYet = doc.split("\n## Not yet\n")[1];
    for (const park of ["writes", "relay"] as const) {
      const part = notYet.split(`### \`${park}\``)[1].split("\n### ")[0];
      const want = FANVUE_CONTROLS.filter((r) => {
        const st = staticControlStatus(r);
        return st.status === "greyed" && st.kind === "not_wired" && st.park === park;
      }).map((r) => r.id);
      expect(want.length, park).toBeGreaterThan(0);
      expect([...part.matchAll(/^\| `([^`]+)` \|/gm)].map((m) => m[1]), park).toEqual(want);
    }
  });

  it("holds no UUID- or email-shaped string", () => {
    expect(doc).not.toMatch(UUID);
    expect(doc).not.toMatch(EMAIL);
  });

  it.each([
    ["a UUID", "ab12cd34-0000-4abc-8def-0123456789ab"],
    ["an email", "someone@example.test"],
  ])("would catch %s in a label", (_k, bad) => {
    const planted = controlTableDoc({ ...FANVUE_CONTROL_TABLE, rows: [...FANVUE_CONTROLS, { ...row("shell#x", "shell"), label: bad }] });
    expect(planted).toMatch(bad.includes("@") ? EMAIL : UUID);
  });

  it("escapes pipes so a cell cannot split its row", () => {
    const planted = controlTableDoc({ rows: [{ ...row("shell#x", "shell"), label: "a | b" }], pages: [] });
    expect(planted).toContain("| `shell#x` | a \\| b | wired |  |");
  });

  it("throws on a row whose page is neither a registry page, the nav nor the shell", () => {
    expect(() => controlTableDoc({ rows: [row("/vault#x")], pages: [] })).toThrow(/\/vault#x/);
  });
});

describe("row checks", () => {
  it("every Not wired row has a reason and a park; every greyed or hidden row a reason", () => {
    expect(rowProblems(FANVUE_CONTROLS)).toEqual([]);
  });

  const fake = (st: ControlStatus) => () => st;
  it.each<[string, ControlStatus, string[]]>([
    ["wired", { status: "wired" }, []],
    ["Not wired with reason and park", { status: "greyed", kind: "not_wired", reason: "r", park: "writes" }, []],
    ["Not wired without a reason", { status: "greyed", kind: "not_wired", reason: " ", park: "relay" }, ["/vault#x: greyed row without a reason"]],
    ["Not wired without a park", { status: "greyed", kind: "not_wired", reason: "r", park: undefined as never }, ["/vault#x: Not wired row without a park"]],
    ["Not wired with an unknown park", { status: "greyed", kind: "not_wired", reason: "r", park: "later" as never }, ["/vault#x: Not wired row without a park"]],
    ["Lacks without a reason", { status: "greyed", kind: "lacks", reason: "" }, ["/vault#x: greyed row without a reason"]],
    ["hidden without a reason", { status: "hidden", reason: "" }, ["/vault#x: hidden row without a reason"]],
    ["hidden with a reason", { status: "hidden", reason: "fan side" }, []],
  ])("%s", (_k, st, want) => {
    expect(rowProblems([row("/vault#x")], fake(st))).toEqual(want);
  });
});
