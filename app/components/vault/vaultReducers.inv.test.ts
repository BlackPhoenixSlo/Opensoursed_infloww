import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  buildPayload as buildFolderPricePayload,
  canSave as canSaveFolderPrice,
  folderPriceReducer,
  formatPrice,
  initForm,
  MAX_CENTS,
  MIN_CENTS,
  parseDollars,
} from "./folderPriceForm";
import {
  buildPayload as buildPickerPayload,
  canFile,
  canSubmit as canSubmitPicker,
  initialPickerState,
  isTicked,
  keyAction,
  pickerReducer,
  type PickerState,
} from "./packPickerState";
import { applyCustomOrder, customizeReducer, moveFolder } from "./vaultFolderOrder";
import {
  buildPatch,
  canSave as canSaveEditor,
  fieldsFromAi,
  initialEditorState,
  vaultItemEditorReducer,
  type EditorField,
} from "./vaultItemEditorReducer";
import { dollarsToCents, mergeSubtotals, type Subtotal } from "@/lib/format";
import type { PackCandidate } from "@/hooks/useVaultCache";

const FC_OPTS = { seed: 42, numRuns: Number(process.env.FC_RUNS) || 100 };
const RUNGS = ["tease", "nude", "nude-body"];

describe("vault reducers and money format invariants", () => {
  it("PROVED: folderPriceForm formatPrice round-trips through parseDollars across all 19,001 valid cent values", () => {
    let checked = 0;
    for (let cents = MIN_CENTS; cents <= MAX_CENTS; cents++) {
      const formatted = formatPrice(cents);
      expect(parseDollars(formatted)).toBe(cents);
      const state = folderPriceReducer(initForm(null), { type: "edit", text: formatted });
      expect(canSaveFolderPrice(state, null)).toBe(true);
      expect(canSaveFolderPrice(state, cents)).toBe(false);
      expect(buildFolderPricePayload("a1", "vf:1", state).price_cents).toBe(cents);
      checked++;
    }
    expect(checked).toBe(MAX_CENTS - MIN_CENTS + 1);
    expect(parseDollars("9.99")).toBeNull();
    expect(parseDollars("200.01")).toBeNull();
    expect(parseDollars("-10")).toBeNull();
  });

  it("packPickerState: digit keys and ticks never file videos or free-unsafe photos on the free rung", () => {
    const itemArb = fc
      .tuple(
        fc.integer({ min: 1, max: 20 }),
        fc.constantFrom<"photo" | "video" | "gif">("photo", "video", "gif"),
        fc.constantFrom<string | null>(null, "tease", "nude", "nude-body"),
        fc.constantFrom<string | null>(null, "tease", "nude", "nude-body"),
        fc.constantFrom<boolean | null>(true, false, null),
        fc.boolean(),
      )
      .map(
        ([media_id, kind, rung, suggested, free_ok, preselect]): PackCandidate => ({
          media_id,
          kind,
          rung,
          suggested,
          tier: null,
          score: 0.5,
          description: "",
          jev: true,
          free_ok,
          preselect,
        }),
      );

    fc.assert(
      fc.property(
        itemArb,
        fc.array(fc.constantFrom("1", "2", "3", "x", "j", "k"), { maxLength: 10 }),
        (cand, keys) => {
          let state: PickerState = initialPickerState;
          for (const k of keys) {
            const act = keyAction(k, { focused: cand, rungs: RUNGS, order: [cand.media_id], cols: 4 });
            if (act && act.type === "rule" && act.rung !== null) {
              expect(canFile(cand, act.rung, RUNGS)).toBe(true);
            }
            if (act) state = pickerReducer(state, act);
          }
          expect(canSubmitPicker(state, false)).toBe(buildPickerPayload(state).length > 0);
          expect(canSubmitPicker(state, true)).toBe(false);
          if (isTicked(cand, state, RUNGS)) {
            expect(cand.suggested).not.toBeNull();
            expect(canFile(cand, cand.suggested!, RUNGS)).toBe(true);
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("vaultItemEditorReducer: canSave implies non-empty buildPatch and refresh never clobbers edited fields", () => {
    const baseFields = fieldsFromAi({ description: "init", tags: ["a"], suggested_price_cents: 1500 });
    const fieldArb = fc.constantFrom<EditorField>("desc", "tags", "tier", "cap", "script");

    fc.assert(
      fc.property(
        fc.array(
          fc.oneof(
            fc.record({ op: fc.constant("edit" as const), field: fieldArb, value: fc.constantFrom("init", "x", "y", "") }),
            fc.record({ op: fc.constant("refresh" as const), desc: fc.constantFrom("r1", "r2"), tags: fc.constantFrom("t1", "t2") }),
            fc.constant({ op: "saveStart" as const }),
            fc.constant({ op: "saveOk" as const }),
            fc.constant({ op: "saveFail" as const }),
          ),
          { maxLength: 20 },
        ),
        (ops) => {
          let s = initialEditorState(baseFields);
          for (const op of ops) {
            const prev = s;
            if (op.op === "edit") {
              s = vaultItemEditorReducer(s, { type: "edit", field: op.field, value: op.value });
            } else if (op.op === "refresh") {
              s = vaultItemEditorReducer(s, {
                type: "refresh",
                fields: { ...baseFields, desc: op.desc, tags: op.tags },
              });
              for (const f of ["desc", "tags", "tier", "cap", "script"] as const) {
                if (prev.draft[f] !== prev.base[f]) expect(s.draft[f]).toBe(prev.draft[f]);
              }
            } else if (op.op === "saveStart") {
              s = vaultItemEditorReducer(s, { type: "saveStart" });
            } else if (op.op === "saveOk") {
              s = vaultItemEditorReducer(s, { type: "saveOk", locked: [] });
            } else {
              s = vaultItemEditorReducer(s, { type: "saveFail", msg: "err" });
            }
            if (canSaveEditor(s)) {
              expect(Object.keys(buildPatch(s)).length).toBeGreaterThan(0);
              expect(s.pending).toBeNull();
            }
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("vaultFolderOrder: moveFolder, customizeReducer, and applyCustomOrder preserve exact id set", () => {
    fc.assert(
      fc.property(
        fc.uniqueArray(fc.integer({ min: 1, max: 30 }), { minLength: 1, maxLength: 12 }),
        fc.array(fc.tuple(fc.integer({ min: 0, max: 11 }), fc.integer({ min: 0, max: 11 })), { maxLength: 15 }),
        (ids, moves) => {
          let state = customizeReducer(null, { type: "start", ids });
          for (const [i, j] of moves) {
            const from = ids[i % ids.length];
            const to = ids[j % ids.length];
            state = customizeReducer(state, { type: "drag", id: from });
            state = customizeReducer(state, { type: "over", id: to });
            state = customizeReducer(state, { type: "drop" });
            const moved = moveFolder(ids, from, to);
            expect([...moved].sort((a, b) => Number(a) - Number(b))).toEqual([...ids].sort((a, b) => a - b));
          }
          const rows = ids.map((id) => ({ id }));
          const ordered = applyCustomOrder(rows, state!.order);
          expect(ordered.map((r) => r.id).sort((a, b) => Number(a) - Number(b))).toEqual(
            [...ids].sort((a, b) => a - b),
          );
          expect(applyCustomOrder(ordered, state!.order)).toEqual(ordered);
        },
      ),
      FC_OPTS,
    );
  });

  it("format: dollarsToCents is never negative/NaN and mergeSubtotals conserves sums with USD first", () => {
    fc.assert(
      fc.property(
        fc.oneof(
          fc.string({ maxLength: 20 }),
          fc.integer({ min: -1e6, max: 1e6 }).map(String),
          fc.double({ min: -1e12, max: 1e12, noNaN: true }).map(String),
          fc.stringMatching(/^-?\d{1,6}(\.\d{1,3})?$/),
        ),
        (raw) => {
          const c = dollarsToCents(raw);
          if (c !== null) {
            expect(Number.isFinite(c)).toBe(true);
            expect(c).toBeGreaterThanOrEqual(0);
          }
        },
      ),
      FC_OPTS,
    );

    const subArb: fc.Arbitrary<Subtotal> = fc.record({
      currency: fc.constantFrom("USD", "EUR", "BRL", "GBP"),
      cents: fc.integer({ min: -100_000, max: 100_000 }),
    });
    fc.assert(
      fc.property(fc.array(fc.array(subArb, { maxLength: 6 }), { maxLength: 6 }), (lists) => {
        const merged = mergeSubtotals(lists);
        const flat = lists.flat();
        const byCur = new Map<string, number>();
        for (const s of flat) byCur.set(s.currency, (byCur.get(s.currency) ?? 0) + s.cents);
        expect(merged.length).toBe(byCur.size);
        for (const s of merged) expect(s.cents).toBe(byCur.get(s.currency));
        if (byCur.has("USD")) expect(merged[0].currency).toBe("USD");
        expect(mergeSubtotals([lists.flat().reverse()])).toEqual(merged);
      }),
      FC_OPTS,
    );
  });
});
