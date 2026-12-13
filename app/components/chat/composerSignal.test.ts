import { describe, expect, it } from "vitest";

import {
  activeSlashQuery, composerSignalReducer, initialComposerSignal, textSignal,
  type ComposerSignalAction, type ComposerSignalState,
} from "./composerSignal";

const state = (text: string, slashClosedFor: string | null = null, outSendDraft: string | null = null): ComposerSignalState => ({
  signal: textSignal(text, outSendDraft, null),
  slashClosedFor,
});

describe("composerSignalReducer", () => {
  it.each<[string, ComposerSignalState, ComposerSignalAction, { slash: string | null; closed: string | null; query: string | null; sameRef: boolean }]>([
    [
      "steady-state typing returns the exact same state ref",
      state("hello"),
      { type: "signal", next: textSignal("hello world", null, null) },
      { slash: null, closed: null, query: null, sameRef: true },
    ],
    [
      "typing a slash command opens activeSlashQuery",
      state(""),
      { type: "signal", next: textSignal("/vip", null, null) },
      { slash: "vip", closed: null, query: "vip", sameRef: false },
    ],
    [
      "dismissSlash suppresses activeSlashQuery for the current slash token",
      state("/vip"),
      { type: "dismissSlash", text: "/vip" },
      { slash: "vip", closed: "vip", query: null, sameRef: false },
    ],
    [
      "repeating dismissSlash on the same token keeps state ref",
      state("/vip", "vip"),
      { type: "dismissSlash", text: "/vip" },
      { slash: "vip", closed: "vip", query: null, sameRef: true },
    ],
    [
      "editing the slash token after dismiss clears slashClosedFor and reopens query",
      state("/vip", "vip"),
      { type: "signal", next: textSignal("/vips", null, null) },
      { slash: "vips", closed: null, query: "vips", sameRef: false },
    ],
    [
      "leaving slash text after dismiss clears slashClosedFor",
      state("/vip", "vip"),
      { type: "signal", next: textSignal("/vip hi", null, null) },
      { slash: null, closed: null, query: null, sameRef: false },
    ],
    [
      "outSendMatches flip updates signal",
      state("hello", null, "hello"),
      { type: "signal", next: textSignal("hello!", "hello", null) },
      { slash: null, closed: null, query: null, sameRef: false },
    ],
    [
      "resetSlash clears slashClosedFor after send/clear",
      state("/vip", "vip"),
      { type: "resetSlash" },
      { slash: "vip", closed: null, query: "vip", sameRef: false },
    ],
    [
      "resetSlash is a no-op when already null",
      state("hello"),
      { type: "resetSlash" },
      { slash: null, closed: null, query: null, sameRef: true },
    ],
  ])("%s", (_name, prev, action, want) => {
    const next = composerSignalReducer(prev, action);
    expect(next === prev).toBe(want.sameRef);
    expect(next.signal.slash).toBe(want.slash);
    expect(next.slashClosedFor).toBe(want.closed);
    expect(activeSlashQuery(next)).toBe(want.query);
  });

  it("initialComposerSignal seeds flags and leaves slashClosedFor null", () => {
    const init = initialComposerSignal("/hey", null);
    expect(init.signal).toEqual({
      hasRaw: true,
      hasTrimmed: true,
      slash: "hey",
      outSendMatches: false,
      richMatches: false,
    });
    expect(init.slashClosedFor).toBeNull();
    expect(activeSlashQuery(init)).toBe("hey");
  });
});
