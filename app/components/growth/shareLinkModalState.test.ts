import { describe, expect, it } from "vitest";

import {
  INITIAL_SHARE_MODAL_STATE,
  MAX_SHARE_LINKS,
  buildSharePayload,
  displayedMetricsSummary,
  filterSharesByName,
  linkCountLabel,
  shareModalReducer,
  validateShareModal,
  type ShareModalAction,
  type ShareModalState,
} from "@/components/growth/shareLinkModalState";

describe("shareModalReducer", () => {
  it.each<[string, ShareModalState, ShareModalAction, Partial<ShareModalState>]>([
    ["sets name and clears error", { ...INITIAL_SHARE_MODAL_STATE, err: "bad" }, { type: "setName", value: "Reddit" }, { name: "Reddit", err: null }],
    ["adds link id when checked", INITIAL_SHARE_MODAL_STATE, { type: "toggleLink", id: 10, checked: true }, { picked: [10] }],
    ["does not duplicate link id", { ...INITIAL_SHARE_MODAL_STATE, picked: [10] }, { type: "toggleLink", id: 10, checked: true }, { picked: [10] }],
    ["removes link id when unchecked", { ...INITIAL_SHARE_MODAL_STATE, picked: [10, 20] }, { type: "toggleLink", id: 10, checked: false }, { picked: [20] }],
    ["toggles earnings", INITIAL_SHARE_MODAL_STATE, { type: "setEarnings", value: true }, { earnings: true }],
    ["updates search", INITIAL_SHARE_MODAL_STATE, { type: "setSearch", value: "ig" }, { search: "ig" }],
    ["sets error", INITIAL_SHARE_MODAL_STATE, { type: "setError", value: "boom" }, { err: "boom" }],
  ])("%s", (_label, start, action, want) => {
    expect(shareModalReducer(start, action)).toMatchObject(want);
  });

  it("caps picked links at MAX_SHARE_LINKS", () => {
    const full: ShareModalState = {
      ...INITIAL_SHARE_MODAL_STATE,
      picked: Array.from({ length: MAX_SHARE_LINKS }, (_, i) => i + 1),
    };
    const next = shareModalReducer(full, { type: "toggleLink", id: 999, checked: true });
    expect(next.picked).toHaveLength(MAX_SHARE_LINKS);
    expect(next.picked).not.toContain(999);
  });
});

describe("validateShareModal / buildSharePayload", () => {
  it.each<[string, ShareModalState, string | null]>([
    ["blank name", INITIAL_SHARE_MODAL_STATE, "This is a required field"],
    ["whitespace name", { ...INITIAL_SHARE_MODAL_STATE, name: "   ", picked: [1] }, "This is a required field"],
    ["no picked links", { ...INITIAL_SHARE_MODAL_STATE, name: "Agency" }, "Pick at least one link"],
    ["valid", { ...INITIAL_SHARE_MODAL_STATE, name: "Agency", picked: [1, 2], earnings: true }, null],
  ])("%s", (_label, state, wantErr) => {
    expect(validateShareModal(state)).toBe(wantErr);
  });

  it("trims name when building payload", () => {
    const payload = buildSharePayload(
      { ...INITIAL_SHARE_MODAL_STATE, name: "  Partner A  ", picked: [3, 4], earnings: true },
      "campaign",
    );
    expect(payload).toEqual({
      kind: "campaign",
      name: "Partner A",
      of_ids: [3, 4],
      include_earnings: true,
    });
  });
});

describe("displayedMetricsSummary / filterSharesByName / linkCountLabel", () => {
  it.each<[Parameters<typeof displayedMetricsSummary>[0], boolean, string]>([
    ["trial", false, "Claims & clicks"],
    ["trial", true, "Claims & clicks + Earnings"],
    ["campaign", false, "Clicks & subscribers"],
    ["campaign", true, "Clicks & subscribers + Earnings"],
  ])("displayedMetricsSummary(%s, %s)", (kind, includeEarnings, want) => {
    expect(displayedMetricsSummary(kind, includeEarnings)).toBe(want);
  });

  it.each<[number, string]>([
    [0, "0 links"],
    [1, "1 link"],
    [2, "2 links"],
    [12, "12 links"],
  ])("linkCountLabel(%d)", (n, want) => {
    expect(linkCountLabel(n)).toBe(want);
  });

  it("filters shares case-insensitively by trimmed query", () => {
    const shares = [{ name: "Reddit agency" }, { name: "TikTok promo" }, { name: "IG bio" }];
    expect(filterSharesByName(shares, "")).toHaveLength(3);
    expect(filterSharesByName(shares, "  TIK ")).toEqual([{ name: "TikTok promo" }]);
    expect(filterSharesByName(shares, "none")).toEqual([]);
  });
});
