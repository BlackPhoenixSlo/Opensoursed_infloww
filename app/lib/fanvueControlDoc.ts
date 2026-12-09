import { FANVUE_CONTROLS, controlStatus, fanvuePresentation, statusReason, type ControlRow, type ControlStatus } from "@/lib/fanvueControls";
import { INVENTORY, type InventoryRow } from "@/lib/fanvueManagerRoute";

export const REGENERATE = "cd app && pnpm exec vitest run lib/fanvueControlDoc -u";

export type ControlTable = {
  rows: readonly ControlRow[];
  pages: readonly Pick<InventoryRow, "pattern" | "title" | "kind">[];
};

type Bucket = "wired" | "lacks" | "not_wired" | "hidden";
const BUCKETS: readonly (readonly [Bucket, string])[] = [
  ["wired", "Wired"], ["lacks", "Greyed, Lacks"], ["not_wired", "Greyed, Not wired"], ["hidden", "Hidden"],
];
const PARKS = [
  ["writes", "later writes planning run"],
  ["relay", "a Relay read not landed yet (named in the reason)"],
] as const;

export const staticControlStatus = (row: ControlRow) => controlStatus(row, fanvuePresentation, () => true);

const bucketOf = (st: ControlStatus): Bucket => (st.status === "greyed" ? st.kind : st.status);
const cell = (s: string) => s.replace(/\|/g, "\\|").replace(/\s+/g, " ").trim();
const code = (s: string) => `\`${s}\``;

function statusCell(r: ControlRow, st: ControlStatus): string {
  const base = st.status !== "greyed" ? st.status : st.kind === "lacks" ? "greyed (Lacks)" : `greyed (Not wired, park ${st.park})`;
  return r.plugin ? `${base} (plugin-gated: ${r.plugin}; hidden in builds without it)` : base;
}

const reasonOf = (st: ControlStatus) =>
  st.status === "wired" ? "" : st.status === "greyed" && st.kind === "lacks" && st.text ? `${st.text} (${statusReason(st)})` : statusReason(st);

function counts(statuses: readonly ControlStatus[]): Record<Bucket, number> {
  const n: Record<Bucket, number> = { wired: 0, lacks: 0, not_wired: 0, hidden: 0 };
  for (const st of statuses) n[bucketOf(st)] += 1;
  return n;
}

const countLine = (n: Record<Bucket, number>) => BUCKETS.map(([b, label]) => `${label.toLowerCase()} ${n[b]}`).join(" · ");

function table(rows: readonly (readonly [ControlRow, ControlStatus])[]): string[] {
  return [
    "| Id | Label | Status | Reason |",
    "| --- | --- | --- | --- |",
    ...rows.map(([r, st]) => `| ${code(r.id)} | ${cell(r.label)} | ${statusCell(r, st)} | ${cell(reasonOf(st))} |`),
  ];
}

export function rowProblems(rows: readonly ControlRow[], status: (row: ControlRow) => ControlStatus = staticControlStatus): string[] {
  return rows.flatMap((r) => {
    const st = status(r);
    if (st.status === "wired") return [];
    const out: string[] = [];
    if (!st.reason.trim()) out.push(`${r.id}: ${st.status === "hidden" ? "hidden" : "greyed"} row without a reason`);
    if (st.status === "greyed" && st.kind === "not_wired" && !PARKS.some(([p]) => p === st.park)) out.push(`${r.id}: Not wired row without a park`);
    return out;
  });
}

export function controlTableDoc({ rows, pages }: ControlTable): string {
  const rated = rows.map((r) => [r, staticControlStatus(r)] as const);
  const total = counts(rated.map(([, st]) => st));
  const placed = new Set<ControlRow>();
  const sections: string[] = [];
  const section = (heading: string, members: readonly (readonly [ControlRow, ControlStatus])[]) => {
    if (!members.length) return;
    for (const [r] of members) placed.add(r);
    sections.push(`### ${heading}`, "", countLine(counts(members.map(([, st]) => st))), "", ...table(members), "");
  };
  for (const p of pages) {
    section(`${code(p.pattern)} · ${cell(p.title)} · ${p.kind}`, rated.filter(([r]) => r.page === p.pattern || r.id === `nav#${p.pattern}`));
  }
  section("Manager nav, our own pages", rated.filter(([r]) => r.page === "nav" && !placed.has(r)));
  section("Shell", rated.filter(([r]) => r.page === "shell"));
  const orphans = rated.filter(([r]) => !placed.has(r));
  if (orphans.length) throw new Error(`controlTableDoc: rows on no known page: ${orphans.map(([r]) => r.id).join(", ")}`);

  const notYet = PARKS.flatMap(([park, means]) => {
    const parked = rated.filter(([, st]) => st.status === "greyed" && st.kind === "not_wired" && st.park === park);
    return [
      `### ${code(park)}: ${means} (${parked.length})`,
      "",
      "| Id | Page | Label | Reason |",
      "| --- | --- | --- | --- |",
      ...parked.map(([r, st]) => `| ${code(r.id)} | ${code(r.page)} | ${cell(r.label)} | ${cell(reasonOf(st))} |`),
      "",
    ];
  });

  return [
    "# Fanvue Manager controls",
    "",
    `Generated from \`app/lib/fanvueControls.ts\`; do not edit by hand. Regenerate: \`${REGENERATE}\`.`,
    "",
    "## Totals",
    "",
    "| Status | Controls |",
    "| --- | --- |",
    ...BUCKETS.map(([b, label]) => `| ${label} | ${total[b]} |`),
    `| Total | ${rated.length} |`,
    "",
    "## Pages",
    "",
    ...sections,
    "## Not yet",
    "",
    "Every Not wired control, grouped by what unparks it.",
    "",
    ...notYet,
  ].join("\n");
}

export const FANVUE_CONTROL_TABLE: ControlTable = { rows: FANVUE_CONTROLS, pages: INVENTORY };
