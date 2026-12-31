import { describe, expect, it } from "vitest";

import type { AttributionEntry } from "@/hooks/useChatAttribution";
import { relayNow, setRelayOffset } from "@/lib/ageClock";
import type { OFMessage } from "@/lib/relayTypes";

import { findPriorSend, isLongEnough, normalize, priorSendMeta, priorSendQuestion } from "./priorSend";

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
    ["你好", false],
    ["你今天晚上想不想看我发的新视频", true],
    ["今夜新しい動画を見たいですか", true],
  ])("%j → %s", (text, want) => expect(isLongEnough(normalize(text))).toBe(want));
});

describe("findPriorSend", () => {
  it.each<[string, string, OFMessage[], Record<string, AttributionEntry> | null, ReturnType<typeof findPriorSend>]>([
    ["same long line already sent", GERMAN, [msg(1, `<p>${GERMAN}</p>`)], null, { text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "sent" }],
    ["names the chatter from attribution", GERMAN, [msg(1, GERMAN)], { 1: attr({ display_name: "003" }) },
      { text: GERMAN, at: "2026-12-14T15:43:07Z", by: "003", status: "sent" }],
    ["case, spacing and trailing emoji differ", "I MISS you  babe 😘", [msg(1, "i miss you babe!!")], null,
      { text: "i miss you babe!!", at: "2026-12-14T15:43:07Z", by: null, status: "sent" }],
    ["short text never matches", "ok", [msg(1, "ok")], null, null],
    ["fan sent it, not us", GERMAN, [msg(1, GERMAN, FAN)], null, null],
    ["different text", GERMAN, [msg(1, "something else entirely here")], null, null],
    ["failed send did not reach the fan", GERMAN, [msg(1, GERMAN, OWNER, { _failed: true })], null, null],
    ["unconfirmed send may have reached the fan", GERMAN, [msg(1, GERMAN, OWNER, { _failed: true, _failedUncertain: true })], null,
      { text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "uncertain" }],
    ["withdrawn message", GERMAN, [msg(1, GERMAN)], { 1: attr({ unsent_at: "2026-12-14T15:44:00Z" }) }, null],
    ["scheduled, not sent yet", GERMAN, [{ ...msg("sched-4", GERMAN), _isFutureScheduled: true } as OFMessage], null, null],
    ["optimistic bubble counts as ours", GERMAN, [msg(-2, GERMAN, 0, { _tempId: -2 })], null,
      { text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "sent" }],
    ["uploading optimistic bubble reports sending", GERMAN, [msg(-2, GERMAN, 0, { _tempId: -2, _pending: true, _uploading: true })], null,
      { text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "sending" }],
    ["queued optimistic bubble reports sending", GERMAN, [msg(-2, GERMAN, 0, { _tempId: -2, _pending: true, _queued: true })], null,
      { text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "sending" }],
  ])("%s", (_name, text, messages, attribution, want) => {
    expect(findPriorSend(text, messages, OWNER, attribution)).toEqual(want);
  });

  it("returns the newest match", () => {
    const messages = [msg(1, GERMAN, OWNER, { createdAt: "2026-12-14T15:00:00Z" }), msg(2, GERMAN, OWNER, { createdAt: "2026-12-14T15:44:04Z" })];
    expect(findPriorSend(GERMAN, messages, OWNER, null)?.at).toBe("2026-12-14T15:44:04Z");
  });
});

describe("priorSendMeta", () => {
  const now = Date.parse("2026-12-14T15:44:07Z");
  it.each<[Parameters<typeof priorSendMeta>[0], string]>([
    [{ text: GERMAN, at: "2026-12-14T15:43:07Z", by: "003", status: "sent" }, "1 min ago by 003"],
    [{ text: GERMAN, at: "2026-12-14T15:43:07Z", by: null, status: "sent" }, "1 min ago"],
  ])("%j", (prior, want) => expect(priorSendMeta(prior, now)).toBe(want));

  it("counts from server time when the PC clock is off", () => {
    setRelayOffset(10 * 60_000);
    try {
      const at = new Date(relayNow() - 5 * 60_000).toISOString();
      expect(priorSendMeta({ text: GERMAN, at, by: null, status: "uncertain" })).toBe("5 min ago");
    } finally {
      setRelayOffset(0);
    }
  });
});

it("priorSendQuestion quotes the exact text and status for the plain confirm fallback", () => {
  expect(priorSendQuestion({ text: "Miss You babe!!", at: "2026-12-14T15:43:07Z", by: null, status: "sent" })).toBe('Sent "Miss You babe!!"\nSend again?');
  expect(priorSendQuestion({ text: "Miss You babe!!", at: "2026-12-14T15:43:07Z", by: null, status: "uncertain" })).toBe('May have been sent "Miss You babe!!"\nSend again?');
  expect(priorSendQuestion({ text: "Miss You babe!!", at: "2026-12-14T15:43:07Z", by: null, status: "sending" })).toBe('Sending "Miss You babe!!"\nSend again?');
});
