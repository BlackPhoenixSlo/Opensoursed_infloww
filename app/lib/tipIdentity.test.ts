import { describe, expect, it } from "vitest";

import { TIP_ENTRIES_MAX, TIP_PAIR_MS, lookTip, seeTip, tipCents, type TipEntry, type TipSeen } from "./tipIdentity";

const chat = (id: string, at: number | undefined, cents: number | null, fan = "7", aid = "a"): TipSeen =>
  ({ aid, fan, cents, at, ids: [id] });
const toast = (ids: string[], at: number | undefined, cents: number | null, fan = "7", aid = "a"): TipSeen =>
  ({ aid, fan, cents, at, ids, chatLink: true });
const post = (ids: string[], at: number | undefined, cents: number | null): TipSeen => ({ ...toast(ids, at, cents), chatLink: false });

function run(seen: TipSeen[]) {
  let entries: TipEntry[] = [];
  return seen.map((t) => {
    const r = seeTip(entries, t, t.at ?? 0);
    entries = r.entries;
    return r;
  });
}
const canon = (seen: TipSeen[]) => run(seen).map((r) => r.ids[0]);

describe("seeTip: one id per tip across the chat frame, the toasts frame and Web Push", () => {
  it.each<[string, TipSeen[], string[]]>([
    ["chat tip, then its toasts frame naming the message", [chat("m1", 0, 1500), toast(["m1", "900"], 500, 1500)], ["m1", "m1"]],
    ["toasts frame naming the message, then the chat tip", [toast(["m1", "900"], 0, 1500), chat("m1", 500, 1500)], ["m1", "m1"]],
    ["chat tip, then a toasts frame naming no message", [chat("m1", 0, 1500), toast(["900"], 2_000, 1500)], ["m1", "m1"]],
    ["toasts frame linking the fan's chat, naming no message, then the chat tip", [toast(["900"], 0, 1500), chat("m1", 2_000, 1500)], ["900", "900"]],
    ["post tip (no chat link), then a same-amount chat tip: never guessed", [post(["900"], 0, 1500), chat("m1", 2_000, 1500)], ["900", "m1"]],
    ["chat tip, then a same-amount post tip: never guessed", [chat("m1", 0, 1500), post(["900"], 2_000, 1500)], ["m1", "900"]],
    ["a badge (no amount), then the toasts frame: an unknown amount never guesses", [chat("m1", 0, null), toast(["900"], 1_000, 1500)], ["m1", "900"]],
    ["toasts frame, then a chat frame with no amount: never guessed", [toast(["900"], 0, 1500), chat("m1", 500, null)], ["900", "m1"]],
    ["post tip, chat tip, the chat tip's own toasts frame", [post(["900"], 0, 1500), chat("m1", 500, 1500), toast(["m1", "901"], 900, 1500)], ["900", "m1", "m1"]],
    ["a toasts frame with no amount never guesses", [chat("m1", 0, 1500), toast(["900"], 500, null)], ["m1", "900"]],
    ["a toasts frame the relay stamped 3 min after the chat frame still pairs", [chat("m1", 0, 1500), toast(["900"], 180_000, 1500)], ["m1", "m1"]],
    ["old relay, no `__st` on either frame: never guessed, alert each", [chat("m1", undefined, 1500), toast(["900"], undefined, 1500)], ["m1", "900"]],
    ["no `__st` on the toasts frame only: never guessed", [chat("m1", 0, 1500), toast(["900"], undefined, 1500)], ["m1", "900"]],
    ["no `__st` on the chat frame only: never guessed", [toast(["900"], 0, 1500), chat("m1", undefined, 1500)], ["900", "m1"]],
    ["no `__st` still matches by a named message id", [chat("m1", undefined, 1500), toast(["m1", "900"], undefined, 1500)], ["m1", "m1"]],
    ["a replayed old toast never takes a new tip's identity", [toast(["900"], -3_600_000, 1500), chat("m1", 0, 1500)], ["900", "m1"]],
    ["its push (raw toast id) after the pair", [chat("m1", 0, 1500), toast(["900"], 500, 1500), toast(["900"], 900, 1500)], ["m1", "m1", "m1"]],
    ["another fan", [chat("m1", 0, 1500), toast(["900"], 1_000, 1500, "8")], ["m1", "900"]],
    ["another amount", [chat("m1", 0, 1500), toast(["900"], 1_000, 500)], ["m1", "900"]],
    ["another Creator", [chat("m1", 0, 1500), toast(["900"], 1_000, 1500, "7", "b")], ["m1", "900"]],
    ["past the pairing window", [chat("m1", 0, 1500), toast(["900"], TIP_PAIR_MS + 1, 1500)], ["m1", "900"]],
    ["two chat tips never pair", [chat("m1", 0, 1500), chat("m2", 1_000, 1500)], ["m1", "m2"]],
    ["two toasts frames never pair", [toast(["900"], 0, 1500), toast(["901"], 1_000, 1500)], ["900", "901"]],
    ["a paired tip takes no third", [chat("m1", 0, 1500), toast(["900"], 1_000, 1500), toast(["901"], 2_000, 1500)], ["m1", "m1", "901"]],
    ["a chat tip whose toasts frame named it never pairs a bare toasts frame",
      [chat("m1", 0, 1500), toast(["m1", "900"], 100, 1500), toast(["901"], 200, 1500)], ["m1", "m1", "901"]],
    ["two tips from one fan, frames naming none, each pairs once with the closest",
      [chat("m1", 0, 1500), chat("m2", 300, 1500), toast(["901"], 300, 1500), toast(["900"], 0, 1500)], ["m1", "m2", "m2", "m1"]],
    ["two tips from one fan, toasts frames first, each chat tip pairs once with the closest",
      [toast(["900"], 0, 1500), toast(["901"], 300, 1500), chat("m2", 300, 1500), chat("m1", 0, 1500)], ["900", "901", "901", "900"]],
  ])("%s", (_name, seen, want) => {
    expect(canon(seen)).toEqual(want);
  });

  it.each<[string, TipSeen[], string[], string, TipSeen, string[]]>([
    ["chat tip, a same-amount toasts frame naming none, the chat tip's own toasts frame → the guessed toast is freed",
      [chat("m1", 0, 1500), toast(["900"], 500, 1500), toast(["m1", "901"], 900, 1500)], ["m1", "m1", "m1"], "900", toast(["900"], 1_000, 1500), ["900"]],
    ["chat tip, a guessed toasts frame, that toast coming back naming another message → two tips, the toast is freed",
      [chat("m1", 0, 1500), toast(["900"], 500, 1500), toast(["m2", "900"], 900, 1500)], ["m1", "m1", "m2"], "900", chat("m1", 1_000, 1500), ["m1"]],
    ["toasts frame, a guessed chat tip, the toast coming back naming another message → two tips, the chat tip is freed",
      [toast(["900"], 0, 1500), chat("m1", 500, 1500), toast(["m2", "900"], 900, 1500)], ["900", "900", "900"], "m1", chat("m1", 1_000, 1500), ["m1"]],
  ])("%s", (_name, seen, want, freed, again, alone) => {
    const rs = run(seen);
    expect(rs.map((r) => r.ids[0])).toEqual(want);
    expect(rs.map((r) => r.freed)).toEqual([undefined, undefined, freed]);
    expect(seeTip(rs[2].entries, again, 1_000).ids).toEqual(alone);
  });

  it("a stale frame never guesses", () => {
    expect(seeTip(seeTip([], chat("m1", 0, 1500), 0).entries, toast(["900"], 0, 1500), 3_600_000).ids).toEqual(["900"]);
  });

  it("collects every id the tip is known by", () => {
    let entries: TipEntry[] = [];
    for (const t of [chat("m1", 0, 1500), toast(["900"], 100, 1500)]) entries = seeTip(entries, t, 100).entries;
    expect(seeTip(entries, toast(["900"], 200, 1500), 200).ids).toEqual(["m1", "900"]);
  });

  it("is bounded", () => {
    let entries: TipEntry[] = [];
    for (let i = 0; i < TIP_ENTRIES_MAX + 5; i++) entries = seeTip(entries, chat(`m${i}`, i, 100), i).entries;
    expect(entries).toHaveLength(TIP_ENTRIES_MAX);
  });
});

describe("lookTip: a Web Push only reads the tip entries", () => {
  const push = (id: string, cents: number | null, fan = "7", at?: number): TipSeen => ({ aid: "a", fan, cents, at, ids: [id] });
  const after = (seen: TipSeen[]) => run(seen).at(-1)!.entries;

  it.each<[string, TipSeen[], TipSeen, number, string[]]>([
    ["push for a chat-named tip finds it by id", [toast(["m1", "900"], 0, 1500)], push("m1", 1500), 1_000, ["m1", "900"]],
    ["push (raw toast id) after the guessed pair", [chat("m1", 0, 1500), toast(["900"], 500, 1500)], push("900", 1500), 1_000, ["m1", "900"]],
    ["push before its toasts frame finds the lone same-amount chat tip", [chat("m1", 0, 1500)], push("900", 1500), 1_000, ["m1", "900"]],
    ["push for a chat message finds the lone same-amount toasts frame linking the chat", [toast(["900"], 0, 1500)], push("m1", 1500), 1_000, ["900", "m1"]],
    ["push for a chat message never reads a post tip", [post(["900"], 0, 1500)], push("m1", 1500), 1_000, ["m1"]],
    ["a badge (no amount) never guesses", [toast(["900"], 0, 1500)], push("m1", null), 1_000, ["m1"]],
    ["a badge finds its chat tip's pair by id", [toast(["900"], 0, 1500), chat("m1", 500, 1500)], push("m1", null), 1_000, ["900", "m1"]],
    ["push with no amount never guesses", [chat("m1", 0, 1500)], push("900", null), 1_000, ["900"]],
    ["push with two candidates never guesses", [chat("m1", 0, 1500), chat("m2", 10, 1500)], push("900", 1500), 1_000, ["900"]],
    ["push for another fan", [chat("m1", 0, 1500)], push("900", 1500, "8"), 1_000, ["900"]],
    ["push long after a stale chat tip never guesses", [chat("m1", 0, 1500)], push("900", 1500), 3_600_000, ["900"]],
    ["push next to a chat tip with no `__st` never guesses", [chat("m1", undefined, 1500)], push("900", 1500), 1_000, ["900"]],
    ["push timed 7 min after an open toasts frame: outside the pair window, as the stream decides", [toast(["900"], 0, 1500)], push("m1", 1500, "7", 7 * 60_000), 7 * 60_000, ["m1"]],
    ["push timed 2 min after its toasts frame, read 8 min on: the pair window runs on the push's time", [toast(["900"], 0, 1500)], push("m1", 1500, "7", 2 * 60_000), 8 * 60_000, ["900", "m1"]],
  ])("%s", (_name, seen, p, now, want) => {
    const entries = after(seen);
    const before = structuredClone(entries);
    expect(lookTip(entries, p, now)).toEqual(want);
    expect(entries).toEqual(before);
  });
});

describe("tipCents", () => {
  it.each<[string, number | null]>([
    ["Tipped you $10", 1000], ["sent you a $15.00 tip", 1500], ["Tipped you $7.50", 750], ["$1,234.56 tip", 123456], ["Sent you a tip", null],
  ])("%s", (text, want) => {
    expect(tipCents(text)).toBe(want);
  });
});
