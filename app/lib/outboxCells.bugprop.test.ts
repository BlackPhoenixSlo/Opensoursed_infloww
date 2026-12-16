import fc from "fast-check";
import { describe, expect, it, vi } from "vitest";

import { hasCsvAccountParam, mergeCsvTexts } from "./cellCsvExport";
import {
  DRAFT_RAM_MAX,
  chatRichCount,
  clearChatDrafts,
  readChatDraft,
  writeChatDraft,
  writeChatRich,
} from "./chatDrafts";
import { alertShows, gateWhy, isCardAlert, type AlertCtx } from "./moneyAlertGate";
import { INITIAL_HOLD, STREAM_HOLD_MS, holdReducer, heldAccounts } from "./streamHold";
import { TIP_PAIR_MS, lookTip, seeTip, type TipEntry } from "./tipIdentity";
import { describeDeadSession, fmtRelTime } from "./utils";

const FC_OPTS = { seed: 20261216, numRuns: Number(process.env.FC_RUNS) || 80 };

const idArb = fc.stringMatching(/^[a-z0-9]{1,8}$/);

describe("outbox, cells, drafts, alerts, and time utils bug properties", () => {
  it("5032e3e4f0 mergeCsvTexts deduplicates matching headers, unions differing headers, and detects account params", () => {
    fc.assert(
      fc.property(
        fc.array(fc.stringMatching(/^[A-Za-z0-9]{1,10}$/), { minLength: 1, maxLength: 4 }),
        fc.array(fc.stringMatching(/^[A-Za-z0-9]{1,10}$/), { minLength: 1, maxLength: 4 }),
        idArb,
        (rowsA, rowsB, aid) => {
          const csvA = ["id,name", ...rowsA.map((r, i) => `${i},${r}`)].join("\n");
          const csvB = ["id,name", ...rowsB.map((r, i) => `${i + 100},${r}`)].join("\n");
          const merged = mergeCsvTexts([`\uFEFF${csvA}`, `\uFEFF${csvB}`]);
          expect(merged.startsWith("\uFEFF")).toBe(true);
          expect(merged.slice(1).includes("\uFEFF")).toBe(false);
          const lines = merged.slice(1).trim().split("\n");
          expect(lines[0]).toBe("id,name");
          expect(lines.length).toBe(1 + rowsA.length + rowsB.length);

          const diffA = `a,b\n1,${rowsA[0]}`;
          const diffB = `b,c\n${rowsB[0]},2`;
          const mergedDiff = mergeCsvTexts([diffA, diffB]);
          const diffLines = mergedDiff.trim().split("\n");
          expect(diffLines[0]).toBe("a,b,c");
          expect(diffLines.length).toBe(3);

          expect(hasCsvAccountParam(`?account_id=${aid}`)).toBe(true);
          expect(hasCsvAccountParam(`account=${aid}`)).toBe(true);
          expect(hasCsvAccountParam("from=2026-01-01")).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("778cbcd0f9 holdReducer holds accounts only while last read succeeded and inside STREAM_HOLD_MS", () => {
    fc.assert(
      fc.property(
        idArb,
        fc.integer({ min: 100_000, max: 1_000_000 }),
        fc.integer({ min: 0, max: STREAM_HOLD_MS - 1 }),
        (aid, t0, inside) => {
          let s = holdReducer(INITIAL_HOLD, { type: "read", ok: [aid], failed: [] });
          s = holdReducer(s, { type: "stream", down: new Set([aid]), now: t0 });
          expect(heldAccounts(s, t0 + inside).has(aid)).toBe(true);
          expect(heldAccounts(s, t0 + STREAM_HOLD_MS).has(aid)).toBe(false);

          const sFailed = holdReducer(s, { type: "read", ok: [], failed: [aid] });
          expect(heldAccounts(sFailed, t0 + inside).has(aid)).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("00810bf848 STREAM_HOLD_MS covers the full 180s follow-up span", () => {
    fc.assert(
      fc.property(
        idArb,
        fc.integer({ min: 10_000, max: 1_000_000 }),
        fc.integer({ min: 60_000, max: 179_999 }),
        (aid, t0, elapsed) => {
          expect(STREAM_HOLD_MS).toBeGreaterThanOrEqual(180_000);
          let s = holdReducer(INITIAL_HOLD, { type: "read", ok: [aid], failed: [] });
          s = holdReducer(s, { type: "stream", down: new Set([aid]), now: t0 });
          expect(heldAccounts(s, t0 + elapsed).has(aid)).toBe(true);
        },
      ),
      FC_OPTS,
    );
  });

  it("d46915d0b8 chatDrafts preserves all unsent text drafts past DRAFT_RAM_MAX while bounding orphan riches", () => {
    fc.assert(
      fc.property(fc.integer({ min: 1, max: 15 }), (extra) => {
        clearChatDrafts();
        try {
          const total = DRAFT_RAM_MAX + extra;
          for (let i = 0; i < total; i++) {
            writeChatDraft("acc1", i + 1, `draft-${i}`);
          }
          expect(readChatDraft("acc1", 1)).toBe("draft-0");
          expect(readChatDraft("acc1", total)).toBe(`draft-${total - 1}`);

          clearChatDrafts();
          for (let i = 0; i < total; i++) {
            writeChatRich("acc2", i + 1, { html: `<p>${i}</p>`, plain: `${i}` });
          }
          expect(chatRichCount()).toBeLessThanOrEqual(DRAFT_RAM_MAX);
        } finally {
          clearChatDrafts();
        }
      }),
      { ...FC_OPTS, numRuns: 10 },
    );
  });

  it("30bf8469f2 gateWhy distinguishes scope vs inbox denial and alertShows checks inGroup", () => {
    fc.assert(
      fc.property(idArb, idArb, fc.boolean(), (aid, other, inGrp) => {
        fc.pre(aid !== other);
        const ctx: AlertCtx = {
          activeIds: new Set([aid]),
          targets: [aid],
          inGroup: () => inGrp,
          displayed: () => true,
          inSplit: () => true,
        };
        expect(gateWhy(ctx, { aid: other, money: true, fanId: 1 })).toBe("scope");
        expect(gateWhy(ctx, { aid, money: true, fanId: 1 })).toBe("inbox");
        expect(alertShows(ctx, { aid, money: true, fanId: 1 })).toBe(inGrp);
        expect(alertShows(ctx, { aid: other, money: true, fanId: 1 })).toBe(false);
      }),
      FC_OPTS,
    );
  });

  it("1ae6808826 isCardAlert requires fanId for newSubscriber alerts while money alerts always qualify", () => {
    fc.assert(
      fc.property(
        fc.boolean(),
        fc.option(fc.integer({ min: 1, max: 10_000 }), { nil: null }),
        (newSub, fanId) => {
          expect(isCardAlert(true, newSub, fanId)).toBe(true);
          expect(isCardAlert(false, true, fanId)).toBe(fanId !== null);
          expect(isCardAlert(false, false, fanId)).toBe(false);
        },
      ),
      FC_OPTS,
    );
  });

  it("75e9bbc1d3 seeTip pairs chat-link toast and chat tip in either order and never pairs post tips", () => {
    fc.assert(
      fc.property(
        idArb,
        idArb,
        fc.integer({ min: 100, max: 50_000 }),
        fc.integer({ min: 100_000, max: 1_000_000 }),
        fc.integer({ min: 0, max: TIP_PAIR_MS - 1000 }),
        fc.integer({ min: 1, max: 99999 }),
        fc.integer({ min: 1, max: 99999 }),
        (aid, fan, cents, t0, dt, mid, tid) => {
          const chatId = `m${mid}`;
          const toastId = `t${tid}`;
          const now = t0 + dt;

          const r1 = seeTip([], { aid, fan, cents, at: t0, ids: [toastId], chatLink: true }, now);
          const r2 = seeTip(r1.entries, { aid, fan, cents, at: t0 + dt, ids: [chatId] }, now);
          expect(r2.ids).toContain(toastId);
          expect(r2.ids).toContain(chatId);

          const p1 = seeTip([], { aid, fan, cents, at: t0, ids: [toastId], chatLink: false }, now);
          const p2 = seeTip(p1.entries, { aid, fan, cents, at: t0 + dt, ids: [chatId] }, now);
          expect(p2.entries.length).toBe(2);
          expect(p2.ids).toEqual([chatId]);
        },
      ),
      FC_OPTS,
    );
  });

  it("52e72ac1d5 seeTip and lookTip never guess-pair tips when cents is unknown null", () => {
    fc.assert(
      fc.property(
        idArb,
        idArb,
        fc.integer({ min: 100_000, max: 1_000_000 }),
        fc.integer({ min: 1, max: 99999 }),
        fc.integer({ min: 1, max: 99999 }),
        (aid, fan, t0, mid, tid) => {
          const chatId = `m${mid}`;
          const toastId = `t${tid}`;
          const first = seeTip([], { aid, fan, cents: null, at: t0, ids: [chatId] }, t0);
          const looked = lookTip(first.entries as TipEntry[], { aid, fan, cents: null, at: t0, ids: [toastId], chatLink: true }, t0);
          expect(looked).toEqual([toastId]);
          const second = seeTip(first.entries, { aid, fan, cents: null, at: t0, ids: [toastId], chatLink: true }, t0);
          expect(second.entries.length).toBe(2);
          expect(second.ids).toEqual([toastId]);
        },
      ),
      FC_OPTS,
    );
  });

  it("5edefb0b89 fmtRelTime reads zone-less relay timestamps as UTC matching Z suffix", () => {
    const fixedNow = Date.UTC(2026, 11, 16, 12, 0, 0);
    vi.useFakeTimers();
    vi.setSystemTime(fixedNow);
    try {
      fc.assert(
        fc.property(fc.integer({ min: 2, max: 55 }), (minsAgo) => {
          const d = new Date(fixedNow - minsAgo * 60_000);
          const isoZ = d.toISOString();
          const naiveT = isoZ.slice(0, 19);
          const naiveSpace = naiveT.replace("T", " ");
          expect(fmtRelTime(naiveT)).toBe(`${minsAgo}m ago`);
          expect(fmtRelTime(naiveSpace)).toBe(`${minsAgo}m ago`);
          expect(fmtRelTime(naiveT)).toBe(fmtRelTime(isoZ));
        }),
        FC_OPTS,
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("75a695eb5b describeDeadSession gives specific 2FA copy for otp_required and names platform otherwise", () => {
    fc.assert(
      fc.property(
        fc.constantFrom("OnlyFans", "Fansly", "Fanvue"),
        fc.stringMatching(/^[a-z_]{3,12}$/),
        (platform, otherReason) => {
          fc.pre(!["wrong_user", "otp_required", "no_session"].includes(otherReason));
          const otp = describeDeadSession("otp_required", platform);
          expect(otp).toContain("2FA");
          expect(otp).toContain("Browserbase");
          expect(describeDeadSession(otherReason, platform)).toContain(platform);
        },
      ),
      FC_OPTS,
    );
  });
});
