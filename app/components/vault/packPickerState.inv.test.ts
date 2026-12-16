import { describe, expect, it } from "vitest";

import type { PackCandidate } from "@/hooks/useVaultCache";
import { initialPickerState, keyAction, pickerReducer } from "./packPickerState";

const RUNGS = ["tease", "nude", "nude-body"];
const ORDER = [1, 2];

const candidate = (media_id: number, over: Partial<PackCandidate>): PackCandidate => ({
  media_id,
  kind: "photo",
  rung: null,
  suggested: null,
  tier: null,
  score: 0.5,
  description: "",
  ...over,
});

describe("packPickerState keyAction Enter respects canFile", () => {
  it("refuses Enter on a Jev free-unsafe photo suggested for the free rung", () => {
    const unsafe = candidate(1, { kind: "photo", jev: true, free_ok: false, suggested: "tease" });
    const act = keyAction("Enter", { focused: unsafe, rungs: RUNGS, order: ORDER, cols: 4 });
    expect(act).toBeNull();
    if (act) {
      const next = pickerReducer(initialPickerState, act);
      expect(next.draft[1]).toBeUndefined();
    }
  });

  it("refuses Enter on a video clip suggested for any rung", () => {
    const clip = candidate(2, { kind: "video", suggested: "nude" });
    const act = keyAction("Enter", { focused: clip, rungs: RUNGS, order: ORDER, cols: 4 });
    expect(act).toBeNull();
  });

  it("still allows Enter on a filable suggestion or an already saved tile", () => {
    const ok = candidate(1, { kind: "photo", jev: true, free_ok: false, suggested: "nude" });
    expect(keyAction("Enter", { focused: ok, rungs: RUNGS, order: ORDER, cols: 4 })).toEqual({
      type: "confirm",
      item: ok,
      order: ORDER,
    });
    const saved = candidate(2, { kind: "video", rung: "nude", suggested: "nude" });
    expect(keyAction("Enter", { focused: saved, rungs: RUNGS, order: ORDER, cols: 4 })).toEqual({
      type: "confirm",
      item: saved,
      order: ORDER,
    });
  });
});
