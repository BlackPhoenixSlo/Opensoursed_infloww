import { describe, expect, it } from "vitest";

import {
  buildPatch,
  canSave,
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

  it("accepts thousands grouping and keeps a 1–2 digit comma as decimal", () => {
    expect(parsePriceCents("1,000")).toBe(100000);
    expect(parsePriceCents("$1,000.00")).toBe(100000);
    expect(parsePriceCents("12,345,678.9")).toBe(1234567890);
    expect(parsePriceCents("1,50")).toBe(150);
    expect(parsePriceCents("1,0000")).toBeUndefined();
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

  it("canSave is false while the price is invalid, even with another field dirty", () => {
    const base = initialEditorState(fieldsFromAi({ suggested_price_cents: 1000 }));
    let s = vaultItemEditorReducer(base, { type: "edit", field: "desc", value: "new desc" });
    expect(canSave(s)).toBe(true);
    s = vaultItemEditorReducer(s, { type: "edit", field: "price", value: "10x20" });
    expect(canSave(s)).toBe(false);
  });
});
