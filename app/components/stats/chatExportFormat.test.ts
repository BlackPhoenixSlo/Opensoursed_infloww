import { describe, expect, it } from "vitest";

import type { ChatExportRow, ChatThreadMsg } from "@/hooks/useStats";

import { exportFileName, foldMass, toJson, toTxt, type ExportThread, type SkippedChat } from "./chatExportFormat";

const msg = (over: Partial<ChatThreadMsg>): ChatThreadMsg => ({
  id: 1, dir: "in", body: "", at: "2026-03-01T12:00:00.000000Z", price_cents: 0, bought: false, tip: false,
  unsent: false, mass: false, ai: null, n_media: 0, ...over,
});
const base: ChatExportRow = {
  fan_id: 42, name: "Mike", username: "mike1", first_at: "2026-03-01T12:00:00.000000Z", last_at: null, chat_cents: 12000,
  unverified_cents: 0, lifetime_cents: 25000, cut_at: null, made_cents: 12000, msgs: 4, history_complete: true,
  ai_sold: false, currency: "USD", pull: null, pull_result: null,
};

const skipped: SkippedChat[] = [
  { rank: 3, row: { ...base, fan_id: 5, name: "Mia", username: null }, reason: "deleted OnlyFans account" },
  { rank: 5, row: { ...base, fan_id: 77, name: null, username: null }, reason: "OnlyFans is busy, try again later" },
];

const threads: ExportThread[] = [
  {
    rank: 1, row: { ...base, unverified_cents: 800 }, complete: true, messages: [
      msg({ id: 1, body: "hey  there\nyou" }),
      msg({ id: 2, dir: "out", body: "hi babe", at: "2026-03-01T12:01:30.000000Z" }),
      msg({ id: 3, dir: "out", body: "for you", at: "2026-03-01T12:05:00.000000Z", price_cents: 2500, bought: true, n_media: 3 }),
      msg({ id: 4, body: "$5 tip", at: "2026-03-01T12:06:00.000000Z", tip: true }),
      msg({ id: 5, dir: "out", body: "new set", at: "2026-03-02T09:00:00.000000Z", price_cents: 1499, mass: true }),
      msg({ id: 7, dir: "out", body: "promo", at: "2026-03-02T09:30:00.000000Z", mass: true }),
      msg({ id: 6, dir: "out", body: "miss me?", at: "2026-03-02T10:00:00.000000Z", ai: "full_ai_chat", unsent: true }),
    ],
  },
  {
    rank: 7, row: { ...base, fan_id: 9, name: null, username: null, currency: "EUR", cut_at: "2026-03-03T12:05:00.000000Z",
      made_cents: 60000, chat_cents: 80000, lifetime_cents: 90000 }, complete: false, messages: [
      msg({ id: 10, dir: "out", body: "pic", price_cents: 1000 }),
    ],
  },
];

describe("chat export file", () => {
  it("txt: one header per fan like the list row, then one line per message (golden)", () => {
    expect(toTxt(threads, skipped)).toBe([
      "Skipped 2 chats:",
      "- #3 Mia: deleted OnlyFans account",
      "- #5 Fan 77: OnlyFans is busy, try again later",
      "",
      "#1 · 2026-03-01 · Mike (@mike1) · made $120 · fan's lifetime $250 · 7 msgs · $8 unverified · 2 mass hidden",
      "[2026-03-01 12:00] Fan: hey there you",
      "[2026-03-01 12:01] Creator: hi babe",
      "[2026-03-01 12:05] Creator: for you  ($25 bought) [3 media]",
      "[2026-03-01 12:06] Fan: $5 tip  (tip)",
      "[2026-03-02 09:00] (2 mass hidden)",
      "[2026-03-02 10:00] Creator: miss me?  [AI] [unsent]",
      "",
      "#7 · 2026-03-01 · Fan 9 · made €600.00 · fan's lifetime €900.00 · 1 msgs · cut at 2026-03-03 12:05 · partial history",
      "[2026-03-01 12:00] Creator: pic  (€10.00 not bought)",
      "",
    ].join("\n"));
  });

  it("txt without skips starts at the first chat", () => {
    expect(toTxt(threads).startsWith("#1 · ")).toBe(true);
  });

  it("json: rows, flags and every message as-is, mass included, plus who was skipped and why", () => {
    const out = JSON.parse(toJson("acc1", { min: 1000, max: 50000 }, threads, skipped));
    expect(out.threads[0].messages.map((m: { id: number }) => m.id)).toEqual([1, 2, 3, 4, 5, 7, 6]);
    expect(out.skipped).toEqual([
      { rank: 3, fan_id: 5, name: "Mia", username: null, reason: "deleted OnlyFans account" },
      { rank: 5, fan_id: 77, name: null, username: null, reason: "OnlyFans is busy, try again later" },
    ]);
    expect(out).toMatchObject({ account_id: "acc1", min_cents: 1000, max_cents: 50000, times: "UTC" });
    expect(out.threads.map((t: { rank: number; fan_id: number; history_complete: boolean }) =>
      [t.rank, t.fan_id, t.history_complete])).toEqual([[1, 42, true], [7, 9, false]]);
    expect(out.threads[0]).not.toHaveProperty("pull");
    expect(out.threads[0]).not.toHaveProperty("pull_result");
    expect(out.threads[0].messages[2]).toEqual(threads[0].messages[2]);
  });

  it.each<[string, boolean[], string[]]>([
    ["no mass", [false, false], ["m1", "m2"]],
    ["one mass alone", [true], ["mass 1 t1"]],
    ["a run folds into one line", [false, true, true, true, false], ["m1", "mass 3 t2", "m5"]],
    ["runs split by a 1:1 message fold apart", [true, true, false, true], ["mass 2 t1", "m3", "mass 1 t4"]],
    ["empty", [], []],
  ])("foldMass: %s", (_name, mass, want) => {
    const ms = mass.map((m, i) => msg({ id: i + 1, mass: m, at: `t${i + 1}` }));
    expect(foldMass(ms).map((it) => (it.kind === "msg" ? `m${it.m.id}` : `mass ${it.n} ${it.at}`))).toEqual(want);
  });

  it.each<[string, string]>([["Violet Rose", "violet-rose"], ["  ", "creator"], ["Ünï 1!", "n-1"]])(
    "file name for %j", (name, slug) => {
      expect(exportFileName(name, "txt", new Date("2026-12-05T10:00:00Z"))).toBe(`chat-export-${slug}-2026-12-05.txt`);
    });
});
