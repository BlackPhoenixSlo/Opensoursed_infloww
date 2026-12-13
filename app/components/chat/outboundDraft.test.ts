import { describe, expect, it } from "vitest";

import {
  initialOutboundDraft, outboundDraftReducer, outboundDraftStale, type OutboundDraftAction, type OutboundDraftState,
} from "./outboundDraft";

const run = (actions: OutboundDraftAction[], from: OutboundDraftState = initialOutboundDraft("")) =>
  actions.reduce(outboundDraftReducer, from);
const input = (draft: string): OutboundDraftAction => ({ type: "input", draft });
const settle = (draft: string): OutboundDraftAction => ({ type: "settle", draft });

describe("outboundDraftReducer", () => {
  it.each<[string, OutboundDraftAction[], OutboundDraftState]>([
    ["typing marks dirty, keeps the last settled text", [settle("hi"), input("hi there")],
      { settled: "hi", dirty: true, hasDraft: true }],
    ["settle after typing is clean", [input("hi"), settle("hi")], { settled: "hi", dirty: false, hasDraft: true }],
    ["typing back to the settled text is clean", [settle("hi"), input("hi!"), input("hi")],
      { settled: "hi", dirty: false, hasDraft: true }],
    ["clearing the draft drops settled", [settle("hi"), input("")], { settled: "", dirty: false, hasDraft: false }],
    ["settle empty resets a dirty draft", [input("hi"), settle("")], { settled: "", dirty: false, hasDraft: false }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it.each<[string, OutboundDraftState, OutboundDraftAction]>([
    ["input with no change", { settled: "hi", dirty: true, hasDraft: true }, input("hi there")],
    ["settle of the settled text", { settled: "hi", dirty: false, hasDraft: true }, settle("hi")],
  ])("%s keeps the same state object", (_name, from, action) => {
    expect(outboundDraftReducer(from, action)).toBe(from);
  });

  it("initial state is the settled draft", () => {
    expect(initialOutboundDraft("hey")).toEqual({ settled: "hey", dirty: false, hasDraft: true });
  });
});

describe("outboundDraftStale", () => {
  it.each<[string, OutboundDraftState, string, boolean]>([
    ["same settled text", { settled: "hi", dirty: false, hasDraft: true }, "hi", false],
    ["empty and clean", { settled: "", dirty: false, hasDraft: false }, "", false],
    ["text moved on", { settled: "hi", dirty: false, hasDraft: true }, "hey", true],
    ["dirty", { settled: "hi", dirty: true, hasDraft: true }, "hi", true],
    ["cleared while off", { settled: "hi", dirty: false, hasDraft: true }, "", true],
  ])("%s", (_name, s, draft, want) => {
    expect(outboundDraftStale(s, draft)).toBe(want);
  });
});
