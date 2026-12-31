import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  buildSendArgs,
  canSend,
  composerDraft,
  EMPTY_DRAFT,
  type ComposerDraft,
  type DraftAction,
  type SendCtx,
} from "./composerDraft";
import {
  fanDrawerFormReducer,
  INITIAL_FORM,
  nickPatch,
  notesPatch,
  tagsPatch,
  type Action as FanAction,
  type FormField,
} from "./fanDrawerForm";
import {
  THREAD_WINDOW_INIT,
  THREAD_ROWS_MAX,
  threadWindowReducer,
  windowStart,
  type ThreadWindow,
} from "./threadWindow";
import { compareCellChats } from "@/lib/cellInbox";
import {
  evictMessage,
  insertByCreatedAt,
  toUtcIso,
  trimThread,
} from "@/lib/threadCache";
import type { OFChatItem, OFMessage, VaultMedia } from "@/lib/relay";

const FC_OPTS = { seed: 42, numRuns: Number(process.env.FC_RUNS) || 100 };

const mediaArb = fc
  .tuple(fc.integer({ min: 1, max: 50 }), fc.constantFrom<"photo" | "video">("photo", "video"))
  .map(([id, type]): VaultMedia => ({ id, type } as unknown as VaultMedia));

describe("chat reducers invariants (fast-check)", () => {
  it("composerDraft: canSend implies buildSendArgs never throws and produces valid args", () => {
    const actionArb: fc.Arbitrary<DraftAction> = fc.oneof(
      fc.constantFrom("", "0", "2", "3", "5", "19.99", "200", "-5", "abc").map((raw) => ({
        type: "setPrice" as const,
        raw,
      })),
      fc.boolean().map((on) => ({ type: "setLockText" as const, on })),
      fc.array(mediaArb, { maxLength: 4 }).map((picked) => ({
        type: "pickVault" as const,
        picked,
        text: "",
      })),
      fc.constantFrom<1 | -1>(1, -1).map((by) => ({ type: "stepPreviews" as const, by })),
      fc.constant({ type: "clearPpv" as const, text: "" }),
      fc.constant({ type: "sent" as const }),
    );
    const ctxArb = fc.record({
      text: fc.constantFrom("", "   ", "hello babe", "check this out"),
      disabled: fc.boolean(),
      chatCanSend: fc.boolean(),
      uploading: fc.boolean(),
      uploadFailed: fc.boolean(),
      now: fc.constant(Date.parse("2026-10-01T12:00:00Z")),
    });

    fc.assert(
      fc.property(fc.array(actionArb, { maxLength: 15 }), ctxArb, (actions, rawCtx) => {
        const draft: ComposerDraft = actions.reduce(composerDraft, EMPTY_DRAFT);
        const ctx: SendCtx = {
          text: rawCtx.text,
          disabled: rawCtx.disabled,
          chatCanSend: rawCtx.chatCanSend,
          uploading: rawCtx.uploading,
          uploadFailed: rawCtx.uploadFailed,
          now: rawCtx.now,
        };
        if (canSend(draft, ctx)) {
          const args = buildSendArgs(draft, {
            text: rawCtx.text,
            now: rawCtx.now,
            caps: { lockedText: true, taggedUsers: true },
          });
          if (args.price !== undefined) {
            expect(args.price).toBeGreaterThanOrEqual(3);
            expect(Number.isFinite(args.price)).toBe(true);
          }
          if (args.previews) {
            const attachedIds = new Set<number | string>((args.attached ?? []).map((m) => m.id));
            for (const pid of args.previews) expect(attachedIds.has(pid)).toBe(true);
          }
        }
        const cleared = composerDraft(draft, { type: "sent" });
        expect(cleared.price).toBe("");
        expect(cleared.lockedText).toBe(false);
        expect(cleared.attached).toEqual([]);
        expect(cleared.script).toBeNull();
      }),
      FC_OPTS,
    );
  });

  it("fanDrawerForm: adopt never clobbers dirty fields and untouched fields follow adopt", () => {
    const fieldArb = fc.constantFrom<FormField>("nick", "notes", "tags", "bot");
    const valArb = fc.constantFrom("", "alice", "vip", "a, b", "b, a");
    const stepArb: fc.Arbitrary<FanAction> = fc.oneof(
      fc.record({
        type: fc.constant("adopt" as const),
        nick: valArb,
        notes: valArb,
        tags: valArb,
        bot: valArb,
      }),
      fc.record({
        type: fc.constant("edit" as const),
        field: fieldArb,
        value: valArb,
      }),
      fc.constant({ type: "clearError" as const }),
    );

    fc.assert(
      fc.property(fc.array(stepArb, { maxLength: 20 }), (steps) => {
        let state = INITIAL_FORM;
        for (const act of steps) {
          const prev = state;
          state = fanDrawerFormReducer(state, act);
          if (act.type === "adopt") {
            const fields: FormField[] = ["nick", "notes", "tags", "bot"];
            for (const f of fields) {
              const wasDirty = prev[f] !== prev.applied[f];
              if (wasDirty) {
                expect(state[f]).toBe(prev[f]);
              } else {
                expect(state[f]).toBe(act[f] ?? "");
              }
            }
          }
        }
        expect(nickPatch(state.nick, state.nick)).toBeNull();
        expect(notesPatch(state.notes, state.notes)).toBeNull();
        const tagList = state.tags.split(",").map((s) => s.trim()).filter(Boolean);
        expect(tagsPatch(tagList.slice().reverse().join(", "), tagList)).toBeNull();
      }),
      FC_OPTS,
    );
  });

  it("threadWindow: windowStart stays within bounds and grow never shrinks visible slice", () => {
    const msgListArb = fc
      .integer({ min: 0, max: 120 })
      .map((n): OFMessage[] => Array.from({ length: n }, (_, i) => ({ id: i + 1 } as OFMessage)));

    fc.assert(
      fc.property(
        msgListArb,
        fc.array(
          fc.oneof(
            fc.record({
              op: fc.constant("settle" as const),
              settled: fc.boolean(),
              hi: fc.option(fc.integer({ min: 1, max: 60 }), { nil: null }),
            }),
            fc.constant({ op: "grow" as const }),
            fc.constant({ op: "shrink" as const }),
            fc.constant({ op: "landed" as const }),
            fc.record({ op: fc.constant("jump" as const), id: fc.integer({ min: 1, max: 60 }) }),
          ),
          { maxLength: 15 },
        ),
        (messages, ops) => {
          let st: ThreadWindow = THREAD_WINDOW_INIT;
          for (const op of ops) {
            const before = windowStart(messages, st.anchor);
            if (op.op === "settle") {
              st = threadWindowReducer(st, {
                type: "settle",
                messages,
                headSettled: op.settled,
                highlightId: op.hi,
              });
            } else if (op.op === "grow") {
              st = threadWindowReducer(st, { type: "grow", messages });
              expect(windowStart(messages, st.anchor)).toBeLessThanOrEqual(before);
            } else if (op.op === "shrink") {
              st = threadWindowReducer(st, { type: "shrink", messages });
              expect(windowStart(messages, st.anchor)).toBeGreaterThanOrEqual(before);
              if (!st.jump) expect(messages.length - windowStart(messages, st.anchor)).toBeLessThanOrEqual(THREAD_ROWS_MAX);
            } else if (op.op === "landed") {
              st = threadWindowReducer(st, { type: "landed" });
              expect(windowStart(messages, st.anchor)).toBe(before);
            } else {
              st = threadWindowReducer(st, { type: "jump", id: String(op.id) });
            }
            const start = windowStart(messages, st.anchor);
            expect(start).toBeGreaterThanOrEqual(0);
            expect(start).toBeLessThanOrEqual(messages.length);
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("threadCache: insertByCreatedAt maintains monotonic timestamps, evictMessage removes id, trimThread bounds real count", () => {
    const rowArb = fc
      .tuple(fc.integer({ min: 1, max: 500 }), fc.integer({ min: 0, max: 10000 }))
      .map(
        ([id, sec]): OFMessage =>
          ({
            id,
            createdAt: new Date(Date.parse("2026-10-01T00:00:00Z") + sec * 1000).toISOString(),
          }) as OFMessage,
      );

    fc.assert(
      fc.property(
        fc.array(rowArb, { maxLength: 25 }),
        fc.integer({ min: 1, max: 20 }),
        (rows, keep) => {
          let list: OFMessage[] = [];
          for (const r of rows) list = insertByCreatedAt(list, r);
          for (let i = 1; i < list.length; i++) {
            const t0 = Date.parse(toUtcIso(list[i - 1].createdAt));
            const t1 = Date.parse(toUtcIso(list[i].createdAt));
            expect(t0).toBeLessThanOrEqual(t1);
          }
          const trimmed = trimThread(list, keep);
          const realCount = trimmed.filter((m) => Number(m.id) > 0).length;
          expect(realCount).toBeLessThanOrEqual(keep);
          if (list.length > 0) {
            const target = list[0].id;
            const evicted = evictMessage(list, target);
            expect(evicted.some((m) => String(m.id) === String(target))).toBe(false);
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("cellInbox.compareCellChats is a strict weak order over arbitrary chat triples", () => {
    const tsArb = fc.constantFrom(
      undefined,
      "2026-10-01T09:00:00Z",
      "2026-10-01T10:00:00Z",
      "2026-10-02T00:00:00Z",
    );
    const chatArb = fc
      .tuple(fc.constantFrom("1", "2", "10"), fc.constantFrom("5", "9", "100"), tsArb)
      .map(
        ([acc, fan, at]): OFChatItem =>
          ({
            __accountId: acc,
            withUser: { id: fan },
            lastMessage: at ? { id: 1, createdAt: at } : undefined,
          }) as unknown as OFChatItem,
      );

    fc.assert(
      fc.property(chatArb, chatArb, chatArb, (a, b, c) => {
        expect(compareCellChats(a, a)).toBe(0);
        expect(Math.sign(compareCellChats(a, b)) + Math.sign(compareCellChats(b, a))).toBe(0);
        if (compareCellChats(a, b) < 0 && compareCellChats(b, c) < 0) {
          expect(compareCellChats(a, c)).toBeLessThan(0);
        }
      }),
      FC_OPTS,
    );
  });
});
