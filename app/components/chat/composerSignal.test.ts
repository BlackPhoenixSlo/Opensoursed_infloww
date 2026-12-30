import { describe, expect, it } from "vitest";

import { sameTextSignal, textSignal } from "./composerSignal";

describe("composerSignal", () => {
  it.each([
    ["steady-state typing keeps the signal", "hello world", null, true],
    ["outSendMatches flip changes it", "hello!", "hello!", false],
    ["emptying the text changes it", "", null, false],
  ])("%s", (_name, text, outSendDraft, same) => {
    expect(sameTextSignal(textSignal("hello", null, null), textSignal(text, outSendDraft, null))).toBe(same);
  });

  it("textSignal seeds the flags", () => {
    expect(textSignal("/hey", null, null)).toEqual({
      hasRaw: true, hasTrimmed: true, outSendMatches: false, richMatches: false,
    });
  });
});
