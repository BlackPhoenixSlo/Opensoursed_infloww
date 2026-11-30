import type { LiveCheckMethod } from "@/lib/platform";
import { describe, expect, it } from "vitest";

import type { Platform } from "@/lib/platform";

import type { FanOutResult } from "./fanOut";
import { initMassForm, massMessageReducer, type MassForm } from "./massMessageReducer";
import { massSendFrom, massSenders, openPlatform } from "./massSenders";

type Row = { id: string; platform?: string | null; live_check?: LiveCheckMethod[] };
const of1: Row = { id: "of1", platform: "onlyfans" };
const of2: Row = { id: "of2", platform: "onlyfans" };
const legacy: Row = { id: "legacy" };
const legacyNull: Row = { id: "legacyNull", platform: null };
const fs1: Row = { id: "fs1", platform: "fansly" };
const odd: Row = { id: "odd", platform: "mym" };
const nova: Row = { id: "nova", platform: "fansly", live_check: ["send_mass_message"] };
const cancelOnly: Row = { id: "cancelOnly", platform: "fansly", live_check: ["cancel_scheduled_mass_message"] };

const ids = (rows: Row[]) => rows.map((r) => r.id);

describe("massSenders", () => {
  it.each<[string, Row[], Platform, string[]]>([
    ["Fansly dropped, OnlyFans kept", [fs1, of1], "onlyfans", ["of1"]],
    ["legacy no-platform kept", [legacy, legacyNull], "onlyfans", ["legacy", "legacyNull"]],
    ["unregistered platform is never an OnlyFans sender", [odd], "onlyfans", []],
    ["mixed list keeps only OnlyFans, in input order", [of2, fs1, legacy, of1], "onlyfans", ["of2", "legacy", "of1"]],
    ["Fansly Platform yields none while Fansly lacks mass_message", [fs1, of1, legacy], "fansly", []],
    ["empty list", [], "onlyfans", []],
    ["a granted Fansly Creator is a Fansly sender, the ungranted ones are not", [fs1, nova, cancelOnly, of1], "fansly", ["nova"]],
    ["a granted Fansly Creator is never an OnlyFans sender", [nova, of1], "onlyfans", ["of1"]],
  ])("%s", (_label, accounts, platform, want) => {
    expect(ids(massSenders(accounts, platform))).toEqual(want);
  });
});

it.each<[string, Row[], Platform, Platform]>([
  ["keeps the fallback when it has a sender", [nova, of1], "onlyfans", "onlyfans"],
  ["uses the first eligible sender when the fallback lacks one", [odd, fs1, of1], "fansly", "onlyfans"],
  ["opens Fansly for a grant when OnlyFans has no sender", [fs1, cancelOnly, nova], "onlyfans", "fansly"],
  ["keeps the fallback when no Creator can send", [odd, fs1, cancelOnly], "onlyfans", "onlyfans"],
  ["keeps the fallback on an empty roster", [], "fansly", "fansly"],
])("openPlatform %s", (_label, roster, fallback, expected) => {
  expect(openPlatform(roster, fallback)).toBe(expected);
});

describe("massSendFrom: the ids the confirm counts and the send POSTs", () => {
  const roster: Row[] = [of1, fs1, of2, legacy];
  const all = (over: Partial<MassForm> = {}): MassForm => ({ ...initMassForm(), allModels: true, ...over });
  const solo = (id: string, over: Partial<MassForm> = {}): MassForm => ({ ...initMassForm(id), ...over });
  const everyone = () => true;
  const fail = (accountId: string): FanOutResult => ({ accountId, ok: false, error: "500" });
  it.each<[string, MassForm, (id: string) => boolean, boolean, string[]]>([
    ["All-models on a mixed roster with a preseeded Fansly id: only the OnlyFans ids", all(), everyone, true, ["of1", "of2", "legacy"]],
    ["an excluded chip is no target", all(), (id) => id !== "of2", true, ["of1", "legacy"]],
    ["the retry: only the failed OnlyFans ids, never the failed Fansly one",
      all({ results: [{ accountId: "of1", ok: true }, fail("fs1"), fail("of2")] }), everyone, true, ["of2", "legacy"]],
    ["a Fansly composer has no target while Fansly lacks mass_message", all({ platform: "fansly" }), everyone, true, []],
    ["one OnlyFans sender", solo("of1"), everyone, true, ["of1"]],
    ["an off-roster OnlyFans Creator (expired session) still sends", solo("ofX"), everyone, true, ["ofX"]],
    ["a Creator whose Platform can't mass message is dropped", solo("fs1", { platform: "fansly" }), everyone, false, []],
    ["no account, no sender", solo("", { accountId: null }), everyone, true, []],
  ])("%s", (_n, form, isIncluded, accountMaySend, want) => {
    expect(massSendFrom(form, roster, isIncluded, accountMaySend, null)).toEqual(want);
  });
});

it.each<["unknown" | "fansly" | "onlyfans", Row | null, string[]]>([
  ["unknown", null, []],
  ["fansly", { id: "saved", platform: "fansly" }, []],
  ["onlyfans", { id: "saved", platform: "onlyfans" }, ["of1", "of2"]],
  ["onlyfans", null, []],
])("forced launch with roster platform %s", (platform, row, expected) => {
  const form = { ...initMassForm("saved"), allModels: true };
  const resolved = massMessageReducer(form, { type: "launchPlatform", platform });
  expect(massSendFrom(resolved, [of1, of2], () => true, true, row)).toEqual(expected);
});

describe("forced launch checks the launch Creator's own row", () => {
  const form = (id: string) => massMessageReducer(initMassForm(id), { type: "launchPlatform", platform: "fansly" });
  it.each<[string, Row, string[]]>([
    ["a granted Fansly Creator sends", nova, ["nova"]],
    ["an ungranted Fansly Creator is refused", fs1, []],
    ["a cancel-only grant is refused", cancelOnly, []],
  ])("%s", (_n, row, want) => {
    expect(massSendFrom(form(row.id), [of1, row], () => true, true, row)).toEqual(want);
  });
  it("an All-models forced launch of a granted Fansly Creator keeps only granted Fansly senders", () => {
    const all = { ...form("nova"), allModels: true };
    expect(massSendFrom(all, [of1, fs1, nova], () => true, true, nova)).toEqual(["nova"]);
  });
});
