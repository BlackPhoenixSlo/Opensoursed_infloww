import { describe, expect, it } from "vitest";

import type { VaultMedia } from "@/lib/relay";
import { VAULT_PICK_MAX } from "@/lib/sendGuards";

import { scriptInsert, type ScriptDraft, type ScriptPick } from "./scriptInsert";

const m = (id: number) => ({ id, type: "photo" }) as VaultMedia;
const draft = (o: Partial<ScriptDraft> = {}): ScriptDraft => ({ text: "hi there", at: [2, 2], media: [], price: "", ...o });
const pick = (o: Partial<ScriptPick> = {}): ScriptPick => ({ text: " babe", media: [], price: 0, ...o });
const ids = (x?: { media: VaultMedia[]; price: string }) => x && { media: x.media.map((v) => v.id), price: x.price };

describe("scriptInsert text", () => {
  it.each([
    ["at the cursor", [2, 2], "hi babe there", 7],
    ["replaces a selection", [3, 8], "hi  babe", 8],
    ["at the start", [0, 0], " babehi there", 5],
    ["past the end clamps to the end", [99, 99], "hi there babe", 13],
    ["reversed selection", [8, 3], "hi  babe", 8],
  ] as const)("%s", (_, at, text, caret) => {
    expect(scriptInsert(draft({ at }), pick())).toEqual({ text, caret });
  });
});

type Want = { media: number[]; price: string } | undefined;

describe("scriptInsert media/price", () => {
  it.each<[string, Partial<ScriptDraft>, Partial<ScriptPick>, Want, Want]>([
    ["no extras: trigger untouched", { media: [m(1)], price: "10" }, {}, undefined, undefined],
    ["no extras, empty trigger stays empty", {}, {}, undefined, undefined],
    ["empty trigger takes media + price", {}, { media: [m(5), m(6)], price: 12.5 }, { media: [5, 6], price: "12.5" }, undefined],
    ["empty trigger takes free media", {}, { media: [m(5)] }, { media: [5], price: "" }, undefined],
    ["price 0 string counts as empty", { price: "0" }, { media: [m(5)], price: 9 }, { media: [5], price: "9" }, undefined],
    ["trigger media set: ask", { media: [m(1)] }, { media: [m(5)], price: 9 }, undefined, { media: [5], price: "9" }],
    ["trigger price set: ask", { price: "20" }, { media: [m(5)], price: 9 }, undefined, { media: [5], price: "9" }],
    ["free script over a paid trigger: ask clears the price", { media: [m(1)], price: "20" }, { media: [m(5)] }, undefined, { media: [5], price: "" }],
    ["bad trigger price is not empty", { price: "abc" }, { media: [m(5)] }, undefined, { media: [5], price: "" }],
    ["price without media fills the price", {}, { price: 9 }, { media: [], price: "9" }, undefined],
    ["price without media over a set trigger: ask", { media: [m(1)] }, { price: 9 }, undefined, { media: [], price: "9" }],
    ["price above max is kept for the save check", {}, { media: [m(5)], price: 500 }, { media: [5], price: "500" }, undefined],
    ["price rounds to cents", {}, { media: [m(5)], price: 9.999 }, { media: [5], price: "10" }, undefined],
  ])("%s", (_, d, p, fill, ask) => {
    const r = scriptInsert(draft(d), pick(p));
    expect({ text: r.text, fill: ids(r.fill), ask: ids(r.ask) }).toEqual({ text: "hi babe there", fill, ask });
  });

  it("caps media at VAULT_PICK_MAX", () => {
    const media = Array.from({ length: VAULT_PICK_MAX + 5 }, (_, i) => m(i + 1));
    expect(scriptInsert(draft(), pick({ media })).fill?.media).toHaveLength(VAULT_PICK_MAX);
  });
});
