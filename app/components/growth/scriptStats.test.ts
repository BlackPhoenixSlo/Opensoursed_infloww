import { describe, expect, it } from "vitest";

import { ALL, UNCATEGORIZED, entryIds, type EntryKind, type SidebarItem } from "./scriptsPageState";
import {
  cardStats, fmtConv, fmtRevenue, showsSales, entriesWithStats, type GroupStats,
  type ScriptStat, type ScriptStats,
} from "./scriptStats";
import type { SavedReply } from "@/lib/relay";

const stat = (sends: number, paidSends = 0, buys = 0, revenueCents = 0): ScriptStat => ({ sends, paidSends, buys, revenueCents });
const reply = (id: number, extra: Partial<SavedReply> = {}) => ({ id, text: "t", sent_count: 0, ...extra }) as SavedReply;
const MAP: ScriptStats = new Map([[1, stat(5, 4, 3, 247601)], [2, stat(6, 6, 1, 500)], [3, stat(0)]]);
const group = (kind: EntryKind, items: SidebarItem[], replies: SavedReply[], map?: ScriptStats) =>
  entriesWithStats({ tag: [], sequence: [], [kind]: items }, replies, map)[kind];

describe("cardStats", () => {
  it.each<[string, Pick<SavedReply, "id" | "sent_count">, ScriptStats | undefined, ScriptStat]>([
    ["stats row provides sends and sales", { id: 1, sent_count: 1 }, MAP, stat(5, 4, 3, 247601)],
    ["stats row can report zero sends", { id: 3, sent_count: 1 }, MAP, stat(0)],
    ["absent id: sends from sent_count, rest 0", { id: 7, sent_count: 4 }, MAP, stat(4)],
    ["no map: Phase 1 sends", { id: 1, sent_count: 2 }, undefined, stat(2)],
    ["no sent_count", { id: 7 }, undefined, stat(0)],
  ])("%s", (_n, r, map, want) => expect(cardStats(r, map)).toEqual(want));
});

describe("showsSales", () => {
  it.each<[ScriptStat, boolean]>([
    [stat(3, 1), true],
    [stat(3, 0, 0, 0), false],
    [stat(0, 2, 0, 0), true],
  ])("%o → %s", (s, want) => expect(showsSales(s)).toBe(want));
});

describe("entriesWithStats pools one Entry", () => {
  it.each<[string, number[], ScriptStats, GroupStats]>([
    ["pooled 3/4 + 1/6 → 40%", [1, 2], MAP, { count: 2, convPct: 40, revenueCents: 248101 }],
    ["no Paid sends → nulls", [3, 8], MAP, { count: 2, convPct: null, revenueCents: null }],
    ["empty Entry", [], MAP, { count: 0, convPct: null, revenueCents: null }],
    ["Paid sends, no Buy → 0", [9], new Map([[9, stat(2, 2)]]), { count: 1, convPct: 0, revenueCents: 0 }],
  ])("%s", (_n, ids, map, want) => {
    const replies = ids.map((id) => reply(id, { tags: ["X"] }));
    expect(group("tag", [{ id: "X", name: "X", count: ids.length }], replies, map)[0].stats).toEqual(want);
  });
});

describe("fmtConv / fmtRevenue", () => {
  it.each<[number | null, string]>([[40, "40.00%"], [49.3, "49.30%"], [0, "0.00%"], [100 / 3, "33.33%"], [null, "—"]])(
    "fmtConv(%s) = %s", (p, want) => expect(fmtConv(p)).toBe(want));

  it.each<[number | null, boolean, string]>([
    [247601, true, "$2476.01"],
    [247601, false, "2476.01"],
    [77054, false, "770.54"],
    [0, true, "$0.00"],
    [null, true, "—"],
    [null, false, "—"],
  ])("fmtRevenue(%s, dollar %s) = %s", (c, dollar, want) => expect(fmtRevenue(c, { dollar })).toBe(want));
});

describe("entriesWithStats", () => {
  const replies = [reply(1, { tags: ["A"] }), reply(2, { tags: ["A", "B"] }), reply(3), reply(4, { script_id: "S" })];

  it("tag rows pool their Scripts, fixed rows their sets, a fresh tag reads nulls", () => {
    const items: SidebarItem[] = [
      { id: ALL, name: "All scripts", count: 4, fixed: true },
      { id: "A", name: "A", count: 2 },
      { id: "fresh", name: "fresh", count: 0 },
      { id: UNCATEGORIZED, name: "Uncategorized", count: 2, fixed: true },
    ];
    expect(group("tag", items, replies, MAP).map((i) => [i.id, i.stats])).toEqual([
      [ALL, { count: 4, convPct: 40, revenueCents: 248101 }],
      ["A", { count: 2, convPct: 40, revenueCents: 248101 }],
      ["fresh", { count: 0, convPct: null, revenueCents: null }],
      [UNCATEGORIZED, { count: 2, convPct: null, revenueCents: null }],
    ]);
  });

  it("sequence rows use script_id; no map leaves items without stats", () => {
    const seq: SidebarItem[] = [{ id: "S", name: "S", count: 1 }];
    expect(group("sequence", seq, replies, new Map([[4, stat(1, 1, 1, 900)]]))[0].stats)
      .toEqual({ count: 1, convPct: 100, revenueCents: 900 });
    expect(group("sequence", seq, replies, undefined)[0].stats).toBeUndefined();
  });
});

describe("entriesWithStats at library scale", () => {
  const library = (n: number) =>
    Array.from({ length: n }, (_, i) => reply(i + 1, {
      tags: i % 7 === 0 ? [] : [`t${i}`, `t${i % 13}`, `t${i % 13}`],
      script_id: i % 5 === 0 ? null : `s${i % 977}`,
    }));
  const statsOf = (replies: SavedReply[]): ScriptStats =>
    new Map(replies.filter((r) => r.id % 3).map((r) => [r.id, stat(5, r.id % 5, r.id % 2, r.id * 10)]));
  const itemsOf = (kind: EntryKind, replies: SavedReply[]): SidebarItem[] => {
    const names = new Set(replies.flatMap((r) => (kind === "tag" ? r.tags ?? [] : r.script_id ? [r.script_id] : [])));
    const named = [...names, "fresh"].map((n) => ({ id: n, name: n, count: 0 }));
    return kind === "tag"
      ? [{ id: ALL, name: "All", count: 0, fixed: true }, ...named, { id: UNCATEGORIZED, name: "U", count: 0, fixed: true }]
      : named;
  };

  it.each<EntryKind>(["tag", "sequence"])("%s rows match pooling each Entry's ids one by one", (kind) => {
    const replies = library(600);
    const map = statsOf(replies);
    const idsOf = (id: string) =>
      kind === "tag" && id === ALL ? replies.map((r) => r.id)
        : kind === "tag" && id === UNCATEGORIZED ? replies.filter((r) => !(r.tags ?? []).length).map((r) => r.id)
          : entryIds(kind, id, replies);
    const want = itemsOf(kind, replies).map((i): GroupStats => {
      const rows = idsOf(i.id).map((id) => map.get(id));
      const paid = rows.reduce((n, r) => n + (r?.paidSends ?? 0), 0);
      const buys = rows.reduce((n, r) => n + (r?.buys ?? 0), 0);
      const cents = rows.reduce((n, r) => n + (r?.revenueCents ?? 0), 0);
      return paid > 0 ? { count: rows.length, convPct: (buys / paid) * 100, revenueCents: cents }
        : { count: rows.length, convPct: null, revenueCents: null };
    });
    expect(group(kind, itemsOf(kind, replies), replies, map).map((i) => i.stats)).toEqual(want);
  });

  it("20k Scripts with distinct Tags and Sequences aggregate in one pass", () => {
    const replies = Array.from({ length: 20_000 }, (_, i) => reply(i + 1, { tags: [`t${i}`], script_id: `s${i}` }));
    const map = statsOf(replies);
    const tags = itemsOf("tag", replies);
    const seqs = itemsOf("sequence", replies);
    const t0 = performance.now();
    entriesWithStats({ tag: tags, sequence: seqs }, replies, map);
    expect(performance.now() - t0).toBeLessThan(200);
  });
});
