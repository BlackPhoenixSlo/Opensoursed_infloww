import { describe, expect, it } from "vitest";

import {
  buildLinkPayload, buildReviewPayload, canAddApplicant, canReview, hiringReducer, INITIAL_HIRING,
  INITIAL_LINK, INITIAL_REVIEW, INITIAL_SHIFT, linkReducer, reviewReducer, shiftReducer,
  type HiringAction, type LinkAction, type ReviewAction, type ShiftAction,
} from "./standOutForms";

describe("shift form", () => {
  it.each<[string, ShiftAction[], { fans: number; minutes: number }]>([
    ["defaults", [], { fans: 3, minutes: 15 }],
    ["both picked", [{ type: "fans", value: 4 }, { type: "minutes", value: 30 }], { fans: 4, minutes: 30 }],
  ])("%s", (_n, a, want) => expect(a.reduce(shiftReducer, INITIAL_SHIFT)).toEqual(want));
});

describe("hiring link form", () => {
  it.each<[string, LinkAction[], { label: string; max_starts: number }]>([
    ["defaults", [], { label: "", max_starts: 20 }],
    ["trimmed label", [{ type: "label", value: " Dec " }, { type: "max", value: 5, cap: 100 }], { label: "Dec", max_starts: 5 }],
    ["max clamped to the cap", [{ type: "max", value: 500, cap: 50 }], { label: "", max_starts: 50 }],
    ["max at least 1", [{ type: "max", value: 0, cap: 100 }], { label: "", max_starts: 1 }],
    ["max NaN → 1", [{ type: "max", value: Number.NaN, cap: 100 }], { label: "", max_starts: 1 }],
  ])("%s", (_n, a, want) => expect(buildLinkPayload(a.reduce(linkReducer, INITIAL_LINK))).toEqual(want));

  it("made clears the label, keeps max", () => {
    const a: LinkAction[] = [{ type: "label", value: "x" }, { type: "max", value: 7, cap: 100 }, { type: "made" }];
    expect(a.reduce(linkReducer, INITIAL_LINK)).toEqual({ label: "", max: 7 });
  });
});

describe("hiring applicant form", () => {
  it.each<[string, HiringAction[], boolean]>([
    ["empty", [], false],
    ["blank", [{ type: "name", value: "  " }], false],
    ["named", [{ type: "name", value: "Jo" }], true],
  ])("%s", (_n, a, ok) => expect(canAddApplicant(a.reduce(hiringReducer, INITIAL_HIRING))).toBe(ok));

  it("added shows the login and clears the name", () => {
    const login = { name: "Jo", username: "jo1", password: "pw" };
    const a: HiringAction[] = [{ type: "name", value: "Jo" }, { type: "added", login }];
    expect(a.reduce(hiringReducer, INITIAL_HIRING)).toEqual({ name: "", login });
  });
});

describe("real review form", () => {
  it.each<[string, ReviewAction[], boolean, ReturnType<typeof buildReviewPayload>]>([
    ["empty", [], false, null],
    ["creator only", [{ type: "account", id: "a1" }], false, null],
    ["creator + fan", [{ type: "account", id: "a1" }, { type: "fan", id: "f1" }], true, { account_id: "a1", fan_id: "f1" }],
    ["new creator drops the fan", [{ type: "account", id: "a1" }, { type: "fan", id: "f1" }, { type: "account", id: "a2" }], false, null],
    ["cleared creator", [{ type: "account", id: "a1" }, { type: "account", id: null }], false, null],
  ])("%s", (_n, a, ok, want) => {
    const f = a.reduce(reviewReducer, INITIAL_REVIEW);
    expect(canReview(f)).toBe(ok);
    expect(buildReviewPayload(f)).toEqual(want);
  });
});
