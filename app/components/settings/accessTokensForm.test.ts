import { describe, expect, it } from "vitest";

import {
  accessTokensFormReducer, buildPayload, canSubmit, INITIAL_FORM, toTokenDays, type AccessTokensForm, type Action,
} from "./accessTokensForm";

const run = (actions: Action[], from: AccessTokensForm = INITIAL_FORM) => actions.reduce(accessTokensFormReducer, from);
const OPEN: Action = { type: "open" };
const name = (value: string): Action => ({ type: "name", value });
const created: Action = { type: "created", name: "claude", token: "ifw_x" };

describe("accessTokensFormReducer", () => {
  it.each<[string, Action[], Partial<AccessTokensForm>]>([
    ["open starts a blank 90-day full form", [name("old"), OPEN], { open: true, name: "", days: 90, access: "full", created: null }],
    ["picking read only", [OPEN, { type: "access", value: "read" }], { access: "read" }],
    ["the shown token's access cannot change", [OPEN, created, { type: "access", value: "read" }], { access: "full" }],
    ["typing and picking", [OPEN, name("claude"), { type: "days", value: 365 }], { name: "claude", days: 365 }],
    ["created shows the token", [OPEN, name("claude"), created], { created: { name: "claude", token: "ifw_x" } }],
    ["the shown token cannot be edited away", [OPEN, created, name("x"), { type: "days", value: 30 }],
      { name: "", days: 90, created: { name: "claude", token: "ifw_x" } }],
    ["close forgets the token", [OPEN, created, { type: "close" }], INITIAL_FORM],
    ["a late created after close is dropped", [OPEN, { type: "close" }, created], INITIAL_FORM],
    ["reopen after a token is a fresh form", [OPEN, created, { type: "close" }, OPEN], { open: true, created: null, revoking: false, error: null, unrevoked: null }],
    ["revoking sets pending state and clears error", [OPEN, { type: "revoking" }], { revoking: true, error: null, unrevoked: null }],
    ["error shows on open form and clears revoking", [OPEN, { type: "revoking" }, { type: "error", value: "mismatch", unrevoked: { id: 8, name: "clara" } }],
      { revoking: false, error: "mismatch", unrevoked: { id: 8, name: "clara" }, created: null }],
    ["editing clears error", [OPEN, { type: "error", value: "mismatch" }, { type: "access", value: "read" }], { error: null, access: "read", unrevoked: null }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });
});

describe("canSubmit / buildPayload", () => {
  it.each<[string, Action[], boolean]>([
    ["closed", [name("x")], false],
    ["blank", [OPEN], false],
    ["spaces only", [OPEN, name("   ")], false],
    ["a name", [OPEN, name("claude")], true],
    ["64 chars", [OPEN, name("a".repeat(64))], true],
    ["65 chars", [OPEN, name("a".repeat(65))], false],
    ["token showing", [OPEN, name("claude"), created], false],
    ["revoking", [OPEN, name("claude"), { type: "revoking" }], false],
  ])("%s → %s", (_n, actions, want) => {
    expect(canSubmit(run(actions))).toBe(want);
  });

  it("trims the name and sends the days", () => {
    expect(buildPayload(run([OPEN, name("  claude desktop "), { type: "days", value: 30 }]))).toEqual({ name: "claude desktop", days: 30, access: "full" });
    expect(buildPayload(run([OPEN, name("x")]))).toEqual({ name: "x", days: 90, access: "full" });
    expect(buildPayload(run([OPEN, name("clara"), { type: "access", value: "read" }]))).toEqual({ name: "clara", days: 90, access: "read" });
  });
});

describe("toTokenDays", () => {
  it.each([["30", 30], ["365", 365], [90, 90], ["7", 90], ["", 90], ["abc", 90]] as const)(
    "%j → %d",
    (v, want) => expect(toTokenDays(v)).toBe(want),
  );
});
