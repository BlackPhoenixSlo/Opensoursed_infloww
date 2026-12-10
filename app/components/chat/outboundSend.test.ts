import { describe, expect, it } from "vitest";

import { autoTarget, sendPlan, translateDocRuns, TRANSLATE_MAX, type SendPlan, type SubmitOpts } from "./outboundSend";

describe("autoTarget", () => {
  it.each([
    [{ on: true, allowed: true, language: "de", detecting: false, failed: false }, { target: "de", detecting: false, failed: false }],
    [{ on: false, allowed: true, language: "de", detecting: false, failed: false }, { target: null, detecting: false, failed: false }],
    [{ on: true, allowed: false, language: "de", detecting: false, failed: false }, { target: null, detecting: false, failed: false }],
    [{ on: true, allowed: true, language: null, detecting: false, failed: false }, { target: null, detecting: false, failed: false }],
    [{ on: true, allowed: true, language: "en", detecting: false, failed: false }, { target: null, detecting: false, failed: false }],
    [{ on: true, allowed: true, language: null, detecting: true, failed: false }, { target: null, detecting: true, failed: false }],
    [{ on: true, allowed: true, language: "en", detecting: true, failed: false }, { target: null, detecting: false, failed: false }],
    [{ on: true, allowed: true, language: null, detecting: false, failed: true }, { target: null, detecting: false, failed: true }],
    [{ on: true, allowed: true, language: "de", detecting: false, failed: true }, { target: "de", detecting: false, failed: false }],
    [{ on: false, allowed: true, language: null, detecting: false, failed: true }, { target: null, detecting: false, failed: false }],
  ] as const)("%o → %o", (input, want) => {
    expect(autoTarget(input)).toEqual(want);
  });
});

describe("sendPlan", () => {
  const original: SendPlan = { kind: "original" };
  const detected = { detecting: false, failed: false };
  it.each<[string, { target: string | null; detecting: boolean; failed: boolean }, string, SubmitOpts | undefined, SendPlan]>([
    ["empty text (media / GIF only)", { ...detected, target: "de" }, "  ", undefined, original],
    ["waiting for detection", { ...detected, target: null, detecting: true }, "hello", undefined, { kind: "wait" }],
    ["detection failed", { ...detected, target: null, failed: true }, "hello", undefined, { kind: "detect-failed" }],
    ["Send in English after detection failed", { ...detected, target: null, failed: true }, "hello", { english: true }, original],
    ["auto off", { ...detected, target: null }, "hello", undefined, original],
    ["Send in English while detecting", { ...detected, target: null, detecting: true }, "hello", { english: true }, original],
    ["auto on with text", { ...detected, target: "de" }, "hello", undefined, { kind: "translate", target: "de" }],
    ["auto on, scheduled", { ...detected, target: "de" }, "hello", { delayMinutes: 5, next: "advance" }, { kind: "translate", target: "de" }],
    ["over the translate limit", { ...detected, target: "de" }, "x".repeat(TRANSLATE_MAX + 1), undefined, { kind: "blocked", why: "too-long" }],
    ["at the translate limit", { ...detected, target: "de" }, ` ${"x".repeat(TRANSLATE_MAX)} `, undefined, { kind: "translate", target: "de" }],
  ])("%s", (_name, state, text, opts, want) => {
    expect(sendPlan({ ...state, text, opts })).toEqual(want);
  });
});

describe("translateDocRuns", () => {
  it.each([
    ["<p>hello <strong>friend</strong></p>", ["hello ", "friend"], ["<strong>", "DE:friend"]],
    ["<p><em>hello</em></p><p>friend</p>", ["hello", "friend"], ["<em>", "DE:friend"]],
  ] as const)("preserves markup in %s", async (markup, texts, fragments) => {
    const translated = await translateDocRuns(markup, async (runs) => {
      expect(runs).toEqual(texts);
      return runs.map((run) => `DE:${run}`);
    });
    for (const fragment of fragments) expect(translated).toContain(fragment);
  });
});
