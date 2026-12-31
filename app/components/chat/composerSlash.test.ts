import { describe, expect, it } from "vitest";

import { activeSlashQuery, initialSlash, slashReducer, slashToken, type SlashAction, type SlashState } from "./composerSlash";

const state = (token: string | null, closedFor: string | null = null, sticky = true): SlashState => ({ token, closedFor, sticky });

describe("slashToken", () => {
  it.each<[string, string, string | null]>([
    ["bare slash", "/", ""],
    ["single word", "/shower", "shower"],
    ["spaces inside query", "/shower t", "shower t"],
    ["trailing space", "/shower ", "shower "],
    ["space right after slash is not a query", "/ hi", null],
    ["multi-line text is not a query", "/a\nb", null],
    ["plain text", "hello", null],
  ])("%s", (_name, text, want) => {
    expect(slashToken(text)).toBe(want);
  });
});

describe("slashReducer", () => {
  it.each<[string, SlashState, SlashAction, { closed: string | null; query: string | null; sameRef: boolean }]>([
    ["plain typing keeps the state ref", state(null), { type: "text", text: "hello" }, { closed: null, query: null, sameRef: true }],
    ["typing a slash command opens the query", state(null), { type: "text", text: "/vip" }, { closed: null, query: "vip", sameRef: false }],
    ["spaces stay in the slash query", state("shower"), { type: "text", text: "/shower t" }, { closed: null, query: "shower t", sameRef: false }],
    ["a space right after slash is not a query", state(null), { type: "text", text: "/ hi" }, { closed: null, query: null, sameRef: true }],
    ["multi-line slash text is not a query", state("a"), { type: "text", text: "/a\nb" }, { closed: null, query: null, sameRef: false }],
    ["a bare slash opens an empty query", state(null), { type: "text", text: "/" }, { closed: null, query: "", sameRef: false }],
    ["dismiss closes the current token", state("vip"), { type: "dismiss", sticky: true }, { closed: "vip", query: null, sameRef: false }],
    ["dismissing the same token again keeps the state ref", state("vip", "vip"), { type: "dismiss", sticky: true }, { closed: "vip", query: null, sameRef: true }],
    ["the same text after a dismiss stays closed", state("vip", "vip"), { type: "text", text: "/vip" }, { closed: "vip", query: null, sameRef: true }],
    ["extending the dismissed token with spaces stays inactive", state("shower", "shower"), { type: "text", text: "/shower t" }, { closed: "shower", query: null, sameRef: false }],
    ["extending the dismissed token without spaces stays inactive", state("shower", "shower"), { type: "text", text: "/showers" }, { closed: "shower", query: null, sameRef: false }],
    ["backspacing below the dismissed token reopens", state("shower", "shower"), { type: "text", text: "/show" }, { closed: null, query: "show", sameRef: false }],
    ["leaving slash text via newline forgets the dismiss", state("vip", "vip"), { type: "text", text: "/vip\nhi" }, { closed: null, query: null, sameRef: false }],
    ["a press outside closes the current token", state("shower"), { type: "dismiss", sticky: false }, { closed: "shower", query: null, sameRef: false }],
    ["the same text after a press outside stays closed", state("shower", "shower", false), { type: "text", text: "/shower" }, { closed: "shower", query: null, sameRef: true }],
    ["typing on after a press outside reopens", state("shower", "shower", false), { type: "text", text: "/shower t" }, { closed: null, query: "shower t", sameRef: false }],
    ["Escape after a reopen is sticky again", state("shower t", null, false), { type: "dismiss", sticky: true }, { closed: "shower t", query: null, sameRef: false }],
    ["reset reopens after send or clear", state("vip", "vip"), { type: "reset" }, { closed: null, query: "vip", sameRef: false }],
    ["reset with nothing dismissed keeps the state ref", state(null), { type: "reset" }, { closed: null, query: null, sameRef: true }],
  ])("%s", (_name, prev, action, want) => {
    const next = slashReducer(prev, action);
    expect(next === prev).toBe(want.sameRef);
    expect(next.closedFor).toBe(want.closed);
    expect(activeSlashQuery(next)).toBe(want.query);
  });

  it("starts open on a restored slash draft", () => {
    expect(activeSlashQuery(initialSlash("/hey"))).toBe("hey");
  });
});
