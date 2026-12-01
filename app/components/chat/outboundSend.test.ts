import { describe, expect, it } from "vitest";

import { autoTarget, sendPlan, translateDocRuns, TRANSLATE_MAX, type SendPlan, type SubmitOpts } from "./outboundSend";

describe("autoTarget", () => {
  it.each([
    [{ on: true, allowed: true, language: "de" }, "de"],
    [{ on: false, allowed: true, language: "de" }, null],
    [{ on: true, allowed: false, language: "de" }, null],
    [{ on: true, allowed: true, language: null }, null],
    [{ on: true, allowed: true, language: "en" }, null],
  ])("%o → %s", (input, want) => {
    expect(autoTarget(input)).toBe(want);
  });
});

describe("sendPlan", () => {
  const original: SendPlan = { kind: "original" };
  it.each<[string, string | null, string, SubmitOpts | undefined, SendPlan]>([
    ["empty text (media / GIF only)", "de", "  ", undefined, original],
    ["auto off", null, "hello", undefined, original],
    ["Send in English", "de", "hello", { english: true }, original],
    ["auto on with text", "de", "hello", undefined, { kind: "translate", target: "de" }],
    ["auto on, scheduled", "de", "hello", { delayMinutes: 5, advance: true }, { kind: "translate", target: "de" }],
    ["over the translate limit", "de", "x".repeat(TRANSLATE_MAX + 1), undefined, { kind: "blocked", why: "too-long" }],
    ["at the translate limit", "de", ` ${"x".repeat(TRANSLATE_MAX)} `, undefined, { kind: "translate", target: "de" }],
  ])("%s", (_name, target, text, opts, want) => {
    expect(sendPlan({ target, text, opts })).toEqual(want);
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
