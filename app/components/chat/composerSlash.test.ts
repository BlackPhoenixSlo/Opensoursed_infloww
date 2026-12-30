import { describe, expect, it } from "vitest";

import { activeSlashQuery, initialSlash, slashReducer, type SlashAction, type SlashState } from "./composerSlash";

const state = (token: string | null, closedFor: string | null = null): SlashState => ({ token, closedFor });

describe("slashReducer", () => {
  it.each<[string, SlashState, SlashAction, { closed: string | null; query: string | null; sameRef: boolean }]>([
    ["plain typing keeps the state ref", state(null), { type: "text", text: "hello" }, { closed: null, query: null, sameRef: true }],
    ["typing a slash command opens the query", state(null), { type: "text", text: "/vip" }, { closed: null, query: "vip", sameRef: false }],
    ["a bare slash opens an empty query", state(null), { type: "text", text: "/" }, { closed: null, query: "", sameRef: false }],
    ["dismiss closes the current token", state("vip"), { type: "dismiss" }, { closed: "vip", query: null, sameRef: false }],
    ["dismissing the same token again keeps the state ref", state("vip", "vip"), { type: "dismiss" }, { closed: "vip", query: null, sameRef: true }],
    ["the same text after a dismiss stays closed", state("vip", "vip"), { type: "text", text: "/vip" }, { closed: "vip", query: null, sameRef: true }],
    ["editing the token after a dismiss reopens", state("vip", "vip"), { type: "text", text: "/vips" }, { closed: null, query: "vips", sameRef: false }],
    ["leaving slash text forgets the dismiss", state("vip", "vip"), { type: "text", text: "/vip hi" }, { closed: null, query: null, sameRef: false }],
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
