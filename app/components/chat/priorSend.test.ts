import { describe, expect, it } from "vitest";

import type { AttributionEntry } from "@/hooks/useChatAttribution";
import type { OFMessage } from "@/lib/relayTypes";

import { findPriorSend, isLongEnough, normalize, priorSendQuestion } from "./priorSend";

const OWNER = 100;
const FAN = 7;
const GERMAN = "mmm gut.. zu wissen, dass du mich das machen lässt, bringt mich in Schwung :c";
const msg = (id: number | string, text: string, from = OWNER, extra: Partial<OFMessage> = {}): OFMessage => ({
  id, text, fromUser: { id: from } as OFMessage["fromUser"], createdAt: "2026-12-14T15:43:07Z", media: [], ...extra,
});
const attr = (e: Partial<AttributionEntry>): AttributionEntry => ({
  employee_id: 3, display_name: null, automation_kind: null, sender_name: null, color: null, ...e,
});

describe("normalize", () => {
  it.each<[string, string]>([
    ["  Hello   THERE  babe!!! ", "hello there babe"],
    ["<p>Miss you so much</p><p>baby 😘😘</p>", "miss you so much baby"],
    ["are you there?? 👍🏽", "are you there"],
    ["ok", "ok"],
    [GERMAN, "mmm gut.. zu wissen, dass du mich das machen lässt, bringt mich in schwung :c"],
  ])("%j → %j", (raw, want) => expect(normalize(raw)).toBe(want));
});

describe("isLongEnough", () => {
  it.each<[string, boolean]>([
    ["ok", false],
    ["yesssssssssssssssssssss", false],
    ["hahahahahahahahahahahahahahaha", false],
    ["👍", false],
    ["mmmh", false],
    ["i miss you", false],
    ["ok ok ok 😘 😘", false],
    ["i miss you babe", true],
    [normalize(GERMAN), true],
  ])("%j → %s", (text, want) => expect(isLongEnough(normalize(text))).toBe(want));
});

describe("findPriorSend", () => {
  it.each<[string, string, OFMessage[], Record<string, AttributionEntry> | null, ReturnType<typeof findPriorSend>]>([
    ["same long line already sent", GERMAN, [msg(1, `<p>${GERMAN}</p>`)], null, { at: "2026-12-14T15:43:07Z", by: null }],
    ["names the chatter from attribution", GERMAN, [msg(1, GERMAN)], { 1: attr({ display_name: "003" }) },
      { at: "2026-12-14T15:43:07Z", by: "003" }],
    ["case, spacing and trailing emoji differ", "I MISS you  babe 😘", [msg(1, "i miss you babe!!")], null,
      { at: "2026-12-14T15:43:07Z", by: null }],
    ["short text never matches", "ok", [msg(1, "ok")], null, null],
    ["fan sent it, not us", GERMAN, [msg(1, GERMAN, FAN)], null, null],
    ["different text", GERMAN, [msg(1, "something else entirely here")], null, null],
    ["failed send did not reach the fan", GERMAN, [msg(1, GERMAN, OWNER, { _failed: true })], null, null],
    ["unconfirmed send may have reached the fan", GERMAN, [msg(1, GERMAN, OWNER, { _failed: true, _failedUncertain: true })], null,
      { at: "2026-12-14T15:43:07Z", by: null }],
    ["withdrawn message", GERMAN, [msg(1, GERMAN)], { 1: attr({ unsent_at: "2026-12-14T15:44:00Z" }) }, null],
    ["scheduled, not sent yet", GERMAN, [{ ...msg("sched-4", GERMAN), _isFutureScheduled: true } as OFMessage], null, null],
    ["optimistic bubble counts as ours", GERMAN, [msg(-2, GERMAN, 0, { _tempId: -2 })], null,
      { at: "2026-12-14T15:43:07Z", by: null }],
  ])("%s", (_name, text, messages, attribution, want) => {
    expect(findPriorSend(text, messages, OWNER, attribution)).toEqual(want);
  });

  it("returns the newest match", () => {
    const messages = [msg(1, GERMAN, OWNER, { createdAt: "2026-12-14T15:00:00Z" }), msg(2, GERMAN, OWNER, { createdAt: "2026-12-14T15:44:04Z" })];
    expect(findPriorSend(GERMAN, messages, OWNER, null)?.at).toBe("2026-12-14T15:44:04Z");
  });
});

describe("priorSendQuestion", () => {
  const now = Date.parse("2026-12-14T15:44:07Z");
  it.each<[Parameters<typeof priorSendQuestion>[0], string | null, string]>([
    [{ at: "2026-12-14T15:43:07Z", by: "003" }, "Anna", "Already sent to Anna 1 min ago by 003. Send again?"],
    [{ at: "2026-12-14T15:43:07Z", by: null }, "Anna", "Already sent to Anna 1 min ago. Send again?"],
    [{ at: "2026-12-14T15:43:07Z", by: null }, null, "Already sent to this fan 1 min ago. Send again?"],
  ])("%j", (prior, fan, want) => expect(priorSendQuestion(prior, fan, now)).toBe(want));
});
