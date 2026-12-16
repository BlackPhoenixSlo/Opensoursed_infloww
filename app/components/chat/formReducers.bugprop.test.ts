import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  assistantReducer,
  historyFromParts,
  initialAssistantState,
  type AssistantCore,
} from "@/components/assistant/assistantReducer";
import { initMassForm, massMessageReducer } from "@/components/compose/massMessageReducer";
import {
  INITIAL_FORM,
  fanDrawerFormReducer,
} from "@/components/chat/fanDrawerForm";
import {
  buildEdits,
  fanGroupOf,
  initialForm,
  splitInboxFormReducer,
} from "@/components/chat/splitInboxForm";
import {
  INITIAL_CREATE,
  RECREATE_MAX,
  RECREATE_MIN,
  buildPayload,
  canSubmit,
  createPromotionReducer,
  landed,
} from "@/components/growth/createPromotionForm";
import { aliasLane } from "@/components/leaks/leakIdentityForm";
import {
  decideUserSession,
  gateScreen,
  initialUserSession,
} from "@/contexts/userSessionReducer";

const FC_OPTS = { seed: 20261216, numRuns: Number(process.env.FC_RUNS) || 80 };

const idArb = fc.stringMatching(/^[a-z0-9]{1,10}$/);

describe("form and session reducer bug properties", () => {
  it("6e284191f5 fanDrawerFormReducer ofWriteFailed names Creator platform site and adopt keeps edits", () => {
    fc.assert(
      fc.property(
        fc.constantFrom("nick" as const, "notes" as const),
        fc.constantFrom("OnlyFans", "Fanvue", "Fansly"),
        fc.string({ minLength: 1, maxLength: 20 }),
        (field, site, editedVal) => {
          const s1 = fanDrawerFormReducer(INITIAL_FORM, { type: "ofWriteFailed", field, site });
          expect(s1.ofWriteError).toContain(site);

          const sEdit = fanDrawerFormReducer(INITIAL_FORM, { type: "edit", field, value: editedVal });
          const sAdopt = fanDrawerFormReducer(sEdit, { type: "adopt", nick: "srvNick", notes: "srvNote", tags: "" });
          expect(sAdopt[field]).toBe(editedVal);
        },
      ),
      FC_OPTS,
    );
  });

  it("2f72ed5c60 aliasLane puts short plain letter-only names in with_handle and longer or mixed aliases alone", () => {
    fc.assert(
      fc.property(
        fc.stringMatching(/^[A-Za-z]{5,8}$/),
        fc.stringMatching(/^[a-z]{5,7}[0-9]{1,3}$/),
        (plainShort, withDigit) => {
          expect(aliasLane(plainShort)).toBe("with_handle");
          expect(aliasLane(withDigit)).toBe("alone");
        },
      ),
      FC_OPTS,
    );
  });

  it("e36dbd2102 createPromotionForm landed recognizes only detail.reason create_landed", () => {
    fc.assert(
      fc.property(
        fc.string({ minLength: 1, maxLength: 24 }),
        (reason) => {
          fc.pre(reason !== "create_landed");
          expect(landed({ detail: { reason: "create_landed" } })).toBe(true);
          expect(landed({ detail: { reason } })).toBe(false);
          expect(landed(null)).toBe(false);
          expect(landed({ reason: "create_landed" })).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("7333a5e9fd createPromotionForm allows null recreateLimit indefinite trial and bounds non-null", () => {
    fc.assert(
      fc.property(
        fc.stringMatching(/^[A-Za-z0-9]{2,12}$/),
        fc.integer({ min: 1, max: 100 }),
        fc.integer({ min: RECREATE_MIN, max: RECREATE_MAX }),
        fc.oneof(fc.integer({ min: -5, max: 0 }), fc.integer({ min: RECREATE_MAX + 1, max: 50 })),
        (name, limit, okLim, badLim) => {
          let s = createPromotionReducer(INITIAL_CREATE, { type: "name", value: name });
          s = createPromotionReducer(s, { type: "edit", patch: { kind: "trial", limit } });
          s = createPromotionReducer(s, { type: "keepRunning", on: true });

          expect(s.recreateLimit).toBeNull();
          expect(canSubmit(s)).toBe(true);
          const payloadIndef = buildPayload(s);
          expect("recreate_limit" in payloadIndef).toBe(false);

          const sOk = createPromotionReducer(s, { type: "recreateLimit", value: okLim });
          expect(canSubmit(sOk)).toBe(true);
          expect(buildPayload(sOk).recreate_limit).toBe(okLim);

          const sBad = createPromotionReducer(s, { type: "recreateLimit", value: badLim });
          expect(canSubmit(sBad)).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("aecc62cba4 gateScreen returns retry when chatter endpoint is unreachable instead of login", () => {
    const fakeUser = {
      user_id: "u1",
      username: "owner",
      is_admin: true,
      created_at: "2026-01-01T00:00:00Z",
    };
    fc.assert(
      fc.property(
        fc.constantFrom("probing" as const, "settled" as const, "unreachable" as const),
        fc.boolean(),
        fc.boolean(),
        fc.boolean(),
        fc.boolean(),
        (boot, hasUser, present, loading, unreachable) => {
          const screen = gateScreen(
            { user: hasUser ? fakeUser : null, boot, formUp: false },
            { present, loading, unreachable },
          );
          const signedIn = hasUser || present;
          const isLoading = !signedIn && (boot === "probing" || loading);
          const expectRetry = !signedIn && !isLoading && (boot === "unreachable" || unreachable);
          expect(screen === "retry").toBe(expectRetry);
        },
      ),
      FC_OPTS,
    );
  });

  it("4d5197f9ea forced revalidateStart while hidden clears checkedAt so cooldown cannot skip logout", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1000, max: 10_000_000 }),
        fc.boolean(),
        (checkedAt, revalidating) => {
          const s0 = {
            ...initialUserSession,
            boot: "settled" as const,
            checkedAt,
            revalidating,
          };
          const step = decideUserSession(s0, { type: "revalidateStart", hidden: true, force: true });
          expect(step.state.checkedAt).toBeNull();
        },
      ),
      FC_OPTS,
    );
  });

  it("7d6489125e assistantReducer resets active thread and turns on principal change", () => {
    fc.assert(
      fc.property(idArb, idArb, idArb, (p1, p2, threadId) => {
        fc.pre(p1 !== p2);
        const s0: AssistantCore = {
          ...initialAssistantState,
          principal: p1,
          active: threadId,
          held: true,
          turns: [
            {
              id: 1,
              question: "q",
              answer: "a",
              error: null,
              rowId: 10,
              thread: threadId,
              accountId: null,
              ts: "2026-12-01T00:00:00Z",
            },
          ],
        };
        const s1 = assistantReducer(s0, { type: "principal", id: p2 });
        expect(s1.principal).toBe(p2);
        expect(s1.active).toBeNull();
        expect(s1.turns).toEqual([]);
        expect(s1.held).toBe(false);
      }),
      FC_OPTS,
    );
  });

  it("a9f5eb4959 historyFromParts merges multi-cell rows chronologically and namespaces legacy threads", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 500 }),
        fc.integer({ min: 1, max: 500 }),
        fc.integer({ min: 1, max: 50 }),
        (rowA, rowB, gapSec) => {
          const t1 = new Date(1_700_000_000_000).toISOString();
          const t2 = new Date(1_700_000_000_000 + gapSec * 1000).toISOString();
          const out = historyFromParts([
            {
              ok: true,
              cell: "cell-a",
              control: false,
              value: {
                turns: [
                  { id: rowA, ts: t2, question: "q2", answer: "a2", error: null, account_id: "acc1", thread_id: null },
                ],
              },
            },
            {
              ok: true,
              cell: "cell-b",
              control: false,
              value: {
                turns: [
                  { id: rowB, ts: t1, question: "q1", answer: "a1", error: null, account_id: "acc2", thread_id: null },
                ],
              },
            },
          ]);
          expect(out.length).toBe(2);
          expect(out[0].ts).toBe(t1);
          expect(out[1].ts).toBe(t2);
          expect(out[0].thread).toBe(`legacy-cell-b-${rowB}`);
          expect(out[1].thread).toBe(`legacy-cell-a-${rowA}`);
        },
      ),
      FC_OPTS,
    );
  });

  it("7bb1037a99 splitInboxForm drops out-of-range fan moves and omits no-op edits", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 9999 }),
        fc.integer({ min: 2, max: 5 }),
        fc.integer({ min: 1, max: 4 }),
        (fanId, n, extra) => {
          const cfg = { group_count: n, assignments: {} as Record<string, number>, chatter_groups: {} };
          const sOut = splitInboxFormReducer(initialForm, {
            type: "moveFan",
            fanId: String(fanId),
            group: n + extra,
          });
          expect(fanGroupOf(sOut, cfg, fanId)).toBeLessThanOrEqual(n);
          expect(buildEdits(sOut, ["acc1"], "model", cfg)).toBeNull();
        },
      ),
      FC_OPTS,
    );
  });

  it("24fc49a0eb massMessageReducer preserves picks on null to A and resets on A to B", () => {
    const listIdArb = fc.constantFrom("l1", "l2", "l3", "l4");
    fc.assert(
      fc.property(
        idArb,
        idArb,
        fc.uniqueArray(listIdArb, { minLength: 1, maxLength: 4 }),
        (accA, accB, listIds) => {
          fc.pre(accA !== accB);
          let s = initMassForm(null);
          for (const id of listIds) {
            s = massMessageReducer(s, { type: "toggleInclude", id });
          }
          for (const id of listIds) {
            expect(s.includes.has(id)).toBe(true);
          }

          const afterFirst = massMessageReducer(s, { type: "setAccount", id: accA });
          expect(afterFirst.accountId).toBe(accA);
          for (const id of listIds) {
            expect(afterFirst.includes.has(id)).toBe(true);
          }

          const afterSwitch = massMessageReducer(afterFirst, { type: "setAccount", id: accB });
          expect(afterSwitch.accountId).toBe(accB);
          for (const id of listIds) {
            expect(afterSwitch.includes.has(id)).toBe(false);
          }
        },
      ),
      FC_OPTS,
    );
  });
});
