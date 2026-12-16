import { describe, expect, it } from "vitest";

import {
  buildPatch,
  fieldsFromAi,
  initialEditorState,
  parsePriceCents,
  priceError,
  vaultItemEditorReducer,
} from "./vaultItemEditorReducer";

describe("vaultItemEditorReducer parsePriceCents invariants", () => {
  it("accepts trailing dollar sign and comma decimal keypad input", () => {
    expect(parsePriceCents("10$")).toBe(1000);
    expect(parsePriceCents("10,50")).toBe(1050);
  });

  it("rejects negative prices, embedded garbage, and overflowing numbers", () => {
    expect(parsePriceCents("-10")).toBeUndefined();
    expect(parsePriceCents("$-5.50")).toBeUndefined();
    expect(parsePriceCents("10abc20")).toBeUndefined();
    expect(parsePriceCents("9".repeat(308))).toBeUndefined();
  });

  it("reports an inline priceError and never emits invalid suggested_price_cents in buildPatch", () => {
    const base = initialEditorState(fieldsFromAi({ suggested_price_cents: 1000 }));
    for (const ok of ["", "10$", "10,50", "12.50"]) {
      const s = vaultItemEditorReducer(base, { type: "edit", field: "price", value: ok });
      expect(priceError(s)).toBeNull();
    }
    for (const raw of ["-10", "$-5", "10x20", "9".repeat(308)]) {
      const s = vaultItemEditorReducer(base, { type: "edit", field: "price", value: raw });
      expect(priceError(s)).toEqual(expect.any(String));
      expect(buildPatch(s)).toEqual({});
    }
  });
});
