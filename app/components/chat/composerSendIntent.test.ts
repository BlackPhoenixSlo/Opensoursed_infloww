import { describe, expect, it } from "vitest";

import { EMPTY_DRAFT, isExpired, sameIntent, sendIntent, type ComposerDraft } from "./composerDraft";

const ctx = {
  text: "hello", allowRich: true, accountId: "creator", fanId: 42, quoteId: 1,
  language: "de", target: "de", sendTranslated: true, uploadIds: ["upload"],
};
const draft = { ...EMPTY_DRAFT, attached: [{ id: 5, type: "photo" as const, files: null }] };

describe("sameIntent", () => {
  it.each<[string, ComposerDraft, Parameters<typeof sendIntent>[1], boolean]>([
    ["fresh references and toolbar state", { ...draft, priceOpen: true, attached: draft.attached.map((m) => ({ ...m })) }, { ...ctx, uploadIds: ["upload"] }, true],
    ["text", draft, { ...ctx, text: "goodbye" }, false],
    ["markup", { ...draft, rich: { plain: "hello", html: "<p><strong>hello</strong></p>" } }, ctx, false],
    ["quote", draft, { ...ctx, quoteId: 2 }, false],
    ["recipient", draft, { ...ctx, fanId: 43 }, false],
    ["language", draft, { ...ctx, language: "es" }, false],
    ["preference", draft, { ...ctx, sendTranslated: false }, false],
    ["price", { ...draft, price: "5" }, ctx, false],
    ["schedule", { ...draft, scheduleOpen: true, scheduleAt: "2026-12-01T03:00" }, ctx, false],
    ["media", { ...draft, attached: [] }, ctx, false],
    ["upload", draft, { ...ctx, uploadIds: [] }, false],
    ["another Option with the same text and send fields", { ...draft, replyId: 9 }, ctx, false],
  ])("%s", (_label, next, nextCtx, expected) => {
    expect(sameIntent(sendIntent(draft, ctx), sendIntent(next, nextCtx))).toBe(expected);
  });

  it("ignores detected language changes when outbound translation is off", () => {
    const off = { ...ctx, language: null, target: null, sendTranslated: false };
    expect(sameIntent(sendIntent(draft, off), sendIntent(draft, { ...off, language: "de" }))).toBe(true);
  });

  const at = "2026-12-01T03:00";
  it.each<[string, ComposerDraft, ComposerDraft, boolean]>([
    ["scheduled Options with different ids", { ...draft, replyId: 8, scheduleOpen: true, scheduleAt: at },
      { ...draft, replyId: 9, scheduleOpen: true, scheduleAt: at }, true],
    ["immediate Options with different ids", { ...draft, replyId: 8 }, { ...draft, replyId: 9 }, false],
    ["immediate, same id", { ...draft, replyId: 8 }, { ...draft, replyId: 8 }, true],
  ])("%s", (_label, a, b, expected) => {
    expect(sameIntent(sendIntent(a, ctx), sendIntent(b, ctx))).toBe(expected);
  });
});

describe("isExpired", () => {
  const scheduledAt = "2026-12-01T03:00:00Z";
  const sendAt = Date.parse(scheduledAt);
  it.each([
    [undefined, sendAt, false],
    [scheduledAt, sendAt - 1, false],
    [scheduledAt, sendAt, true],
    [scheduledAt, sendAt + 1, true],
    ["garbage", sendAt, true],
  ])("%s at %s → %s", (timestamp, now, expected) => {
    expect(isExpired({ scheduledAt: timestamp }, now)).toBe(expected);
  });
});
