import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  OP_LINK,
  resolveQuestion,
  type OpRow,
} from "@/components/automations/unconfirmedSendsReducer";
import { ppvLevel } from "@/components/chat/ppvLevel";
import {
  lifecycleRefusal,
  lockedOn,
} from "@/components/growth/lifecycleForm";
import {
  initialBellState,
  notificationBellReducer,
} from "@/components/notificationBellReducer";
import {
  autoUnsendReducer,
  initialAutoUnsendForm,
  saveBody,
} from "@/components/settings/autoUnsendForm";
import { makeSlotGate } from "@/components/vault/slotGate";
import { setQueuedRow, settleSentRow, type ChatPages } from "@/lib/chatsCache";
import type { FilterId } from "@/lib/notifSettings";
import { PLATFORM_NAME, type Platform } from "@/lib/platformTable";

const FC_OPTS = { seed: 20261216, numRuns: Number(process.env.FC_RUNS) || 80 };

const idArb = fc.stringMatching(/^[a-z0-9]{1,10}$/);

function makeChatPages(accountId: string, fanId: number, tempId: number, queued = false): ChatPages {
  return {
    pages: [
      {
        hasMore: false,
        rows: [
          {
            __accountId: accountId,
            withUser: { id: fanId, name: "Fan" },
            lastMessage: {
              id: tempId,
              text: "hello",
              _tempId: tempId,
              _sendState: "pending",
              ...(queued ? { _queued: true } : {}),
            },
          } as never,
        ],
      },
    ],
    pageParams: [0],
  };
}

describe("automations, settings, lifecycle, bell, cache, and slotGate bug properties", () => {
  it("21e172a6ab resolveQuestion appends manual auto-delete note only for post/story was_sent", () => {
    fc.assert(
      fc.property(
        idArb,
        fc.constantFrom("chat" as const, "queue" as const, "post" as const, "story" as const),
        fc.constantFrom("was_sent" as const, "not_sent" as const),
        (fanId, link, outcome) => {
          const row: OpRow = {
            kind: link,
            op_id: "op1",
            updated_at: "2026-12-01T00:00:00Z",
            fan_id: fanId,
            since: "2026-12-01T00:00:00Z",
            state: "UNCONFIRMED",
            retry_allowed: false,
            link,
          };
          const q = resolveQuestion(row, outcome);
          const hasNote = q.includes("auto-delete time");
          expect(hasNote).toBe(outcome === "was_sent" && (link === "post" || link === "story"));
        },
      ),
      FC_OPTS,
    );
  });

  it("4d465164b6 OP_LINK story points to auto-story and names story in resolveQuestion", () => {
    fc.assert(
      fc.property(idArb, fc.constantFrom("was_sent" as const, "not_sent" as const), (fanId, outcome) => {
        expect(OP_LINK.story.href()).toBe("/growth/auto-story");
        const row: OpRow = {
          kind: "story",
          op_id: "op2",
          updated_at: "2026-12-01T00:00:00Z",
          fan_id: fanId,
          since: "2026-12-01T00:00:00Z",
          state: "UNCONFIRMED",
          retry_allowed: false,
          link: "story",
        };
        const q = resolveQuestion(row, outcome);
        expect(q).toContain("this story");
      }),
      FC_OPTS,
    );
  });

  it("0fd2325fa8 autoUnsendForm saveBody emits typed create or update and never sends an empty policy", () => {
    fc.assert(
      fc.property(
        fc.boolean(),
        fc.boolean(),
        fc.boolean(),
        fc.boolean(),
        fc.option(fc.integer({ min: 1, max: 9999 }), { nil: null }),
        (enabled, textOn, imgOn, priceOn, ruleId) => {
          let s = autoUnsendReducer(initialAutoUnsendForm, { type: "enabled", on: enabled });
          s = autoUnsendReducer(s, { type: "classOn", cls: "text", on: textOn });
          s = autoUnsendReducer(s, { type: "classOn", cls: "img", on: imgOn });
          s = autoUnsendReducer(s, { type: "classOn", cls: "price", on: priceOn });

          const body = saveBody(s, ruleId);
          const anyOn = textOn || imgOn || priceOn;
          if (anyOn) {
            expect(body).not.toBeNull();
            expect(body!.kind).toBe(ruleId === null ? "create" : "update");
            expect(Object.keys(body!.payload!.policy).length).toBeGreaterThan(0);
          } else if (ruleId !== null && !enabled) {
            expect(body).toEqual({ kind: "update", id: ruleId, is_enabled: false });
          } else {
            expect(body).toBeNull();
          }
        },
      ),
      FC_OPTS,
    );
  });

  it("45c455fc71 lockedOn locks switch only when refused and currently off", () => {
    fc.assert(
      fc.property(
        fc.option(fc.string({ minLength: 1, maxLength: 24 }), { nil: null }),
        fc.boolean(),
        (refusal, on) => {
          expect(lockedOn(refusal, on)).toBe(Boolean(refusal) && !on);
        },
      ),
      FC_OPTS,
    );
  });

  it("775196e1e0 lifecycleRefusal names the Creator platform on platform refusal", () => {
    fc.assert(
      fc.property(
        fc.stringMatching(/^[A-Z][a-z]{2,14}$/),
        fc.constantFrom("fansly" as Platform, "fanvue" as Platform),
        (title, platform) => {
          const text = lifecycleRefusal(title, "unsupported", null, platform);
          expect(text).toBe(`${title}: not on ${PLATFORM_NAME[platform]}`);
          expect(lifecycleRefusal(title, null, "free only", platform)).toBe("free only");
        },
      ),
      FC_OPTS,
    );
  });

  it("65c8c3bb1d notificationBellReducer ignores arrivals on visible filter and clears tabArrivals on scopeChanged", () => {
    const filters: FilterId[] = ["all", "subscribed", "tip", "purchases", "commented"];
    fc.assert(
      fc.property(
        fc.constantFrom(...filters),
        fc.constantFrom(...filters),
        fc.integer({ min: 0, max: 200 }),
        fc.integer({ min: 1, max: 5 }),
        (activeFilter, otherFilter, _agencyUnread, hits) => {
          fc.pre(activeFilter !== otherFilter);
          let s = notificationBellReducer(initialBellState, { type: "open", agencyUnread: 0 });
          s = notificationBellReducer(s, { type: "filter", id: activeFilter });

          const sSame = notificationBellReducer(s, { type: "arrived", tabs: [activeFilter] });
          expect(sSame.tabArrivals[activeFilter]).toBeUndefined();
          expect(sSame.arrivals).toBe(0);

          let sOther = s;
          for (let i = 0; i < hits; i++) {
            sOther = notificationBellReducer(sOther, { type: "arrived", tabs: [otherFilter] });
          }
          expect(sOther.tabArrivals[otherFilter]).toBe(hits);

          const sScoped = notificationBellReducer(sOther, { type: "scopeChanged" });
          expect(sScoped.tabArrivals).toEqual({});
        },
      ),
      FC_OPTS,
    );
  });

  it("85e6f83328 settleSentRow marks uncertain sends uncertain and never failed", () => {
    fc.assert(
      fc.property(
        idArb,
        fc.integer({ min: 1, max: 99_999 }),
        fc.integer({ min: -99_999, max: -1 }),
        (aid, fanId, tempId) => {
          const data = makeChatPages(aid, fanId, tempId, true);
          const settled = settleSentRow(data, aid, fanId, tempId, "uncertain");
          const lm = settled.pages[0].rows[0].lastMessage!;
          expect(lm._sendState).toBe("uncertain");
          expect(lm._tempId).toBeUndefined();
          expect(lm._queued).toBeUndefined();
        },
      ),
      FC_OPTS,
    );
  });

  it("351825309b setQueuedRow toggles _queued only on matching tempId and returns same ref on no-op", () => {
    fc.assert(
      fc.property(
        idArb,
        fc.integer({ min: 1, max: 99_999 }),
        fc.integer({ min: -99_999, max: -1 }),
        fc.boolean(),
        (aid, fanId, tempId, queued) => {
          const data = makeChatPages(aid, fanId, tempId, queued);
          const same = setQueuedRow(data, aid, fanId, tempId, queued);
          expect(same).toBe(data);

          const flipped = setQueuedRow(data, aid, fanId, tempId, !queued);
          expect(flipped).not.toBe(data);
          expect(Boolean(flipped.pages[0].rows[0].lastMessage?._queued)).toBe(!queued);
        },
      ),
      FC_OPTS,
    );
  });

  it("0ced013d8e ppvLevel returns null under 5 sent, 0 at 0 of 20 or more, and is monotonic in bought", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 0, max: 4 }),
        fc.integer({ min: 5, max: 100 }),
        fc.integer({ min: 0, max: 100 }),
        fc.integer({ min: 0, max: 100 }),
        (smallSent, sent, b1Raw, b2Raw) => {
          expect(ppvLevel(smallSent, 0)).toBeNull();
          const b1 = Math.min(b1Raw, b2Raw) % (sent + 1);
          const b2 = Math.max(b1Raw, b2Raw) % (sent + 1);
          const lo = Math.min(b1, b2);
          const hi = Math.max(b1, b2);
          const lvLo = ppvLevel(sent, lo)!;
          const lvHi = ppvLevel(sent, hi)!;
          expect(lvLo).not.toBeNull();
          expect(lvHi).not.toBeNull();
          expect(lvLo).toBeLessThanOrEqual(lvHi);
          if (sent >= 20) expect(ppvLevel(sent, 0)).toBe(0);
        },
      ),
      FC_OPTS,
    );
  });

  it("b4b3b3a944 makeSlotGate never grows concurrency cap on repeated release of same grant", () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 5 }),
        fc.integer({ min: 2, max: 10 }),
        fc.integer({ min: 1, max: 5 }),
        (limit, extraWaiters, dupReleases) => {
          const gate = makeSlotGate(limit);
          let active = 0;
          let maxActive = 0;
          const grants: (() => void)[] = [];
          const total = limit + extraWaiters;
          for (let i = 0; i < total; i++) {
            const g = () => {
              active += 1;
              if (active > maxActive) maxActive = active;
            };
            grants.push(g);
            gate.acquire(g);
          }
          expect(active).toBe(limit);
          for (let r = 0; r < dupReleases; r++) {
            gate.release(grants[0]);
            if (r === 0) active -= 1;
          }
          expect(active).toBeLessThanOrEqual(limit);
          expect(maxActive).toBeLessThanOrEqual(limit + 1);
          expect(active).toBe(limit);
        },
      ),
      FC_OPTS,
    );
  });
});
