import { describe, expect, it } from "vitest";

import { capForRefusal } from "@/lib/capabilityPresentation";
import { platformRefusalText, refusesMedia } from "@/lib/refusalDetail";
import { RelayError, type VaultMedia } from "@/lib/relay";
import { parseSendFailure, plainReason } from "@/lib/sendFailure";

import {
  EMPTY_DRAFT, FAILED_UPLOAD_NOTE, canSend, composerView, sendBlocked, type ComposerDraft, type SendCtx,
} from "./composerDraft";

const OFF = "privacy.com.br has no photo, video or PPV messages";
const NOW = new Date("2026-10-29T12:00:00").getTime();
const LATER = { scheduleOpen: true, scheduleAt: "2026-10-29T13:00" };
const photo: VaultMedia = { id: 1, type: "photo" };
const draft = (over: Partial<ComposerDraft> = {}): ComposerDraft => ({ ...EMPTY_DRAFT, ...over });
const ctx = (over: Partial<SendCtx> = {}): SendCtx => ({
  text: "hey", chatCanSend: true, uploading: false, uploadFailed: false, now: NOW, ...over,
});

describe("sendBlocked where the Platform has no media or PPV", () => {
  it.each<[string, Partial<ComposerDraft>, Partial<SendCtx>, string | null, string | null]>([
    ["text only", {}, {}, null, null],
    ["text schedule", LATER, {}, null, null],
    ["price 0", { price: "0", priceOpen: true }, {}, null, null],
    ["attached media", { attached: [photo] }, {}, OFF, null],
    ["attached media, scheduled", { ...LATER, attached: [photo] }, {}, OFF, null],
    ["running upload", {}, { uploading: true }, OFF, null],
    ["failed upload", {}, { uploadFailed: true }, OFF, FAILED_UPLOAD_NOTE],
    ["price on locked text", { price: "9", lockedText: true }, {}, OFF, null],
    ["price with media", { price: "9", attached: [photo] }, {}, OFF, null],
  ])("%s", (_name, over, c, off, on) => {
    const d = draft(over);
    expect(sendBlocked(d, ctx({ ...c, mediaOff: OFF }))?.note ?? null).toBe(off);
    expect(canSend(d, ctx({ ...c, mediaOff: OFF }))).toBe(off === null);
    expect(sendBlocked(d, ctx(c))?.note ?? null).toBe(on);
    expect(canSend(d, ctx(c))).toBe(on === null);
  });

  it("the timed send names the same reason", () => {
    const view = (d: ComposerDraft) => composerView(d, { ...ctx({ mediaOff: OFF }), uploadChips: 0 }).timedBlockedReason;
    expect(view(draft({ attached: [photo] }))).toBe(OFF);
    expect(view(draft())).toBeNull();
  });
});

describe("a media or price refusal that still reaches the Relay", () => {
  it.each(["price", "previews", "media_files"])("platform_lacks:%s names the reason", (field) => {
    const code = `platform_lacks:${field}`;
    expect(capForRefusal(code)).toBe("media_files");
    expect(platformRefusalText(code, "privacy")).toBe(OFF);
    expect(plainReason(code, 501, "privacy.com.br")).toBe(OFF);
    expect(parseSendFailure({ detail: code })).toEqual({ reason: "This platform has no photo, video or PPV messages" });
  });

  it.each<[string, boolean]>([
    ["platform_lacks:price", true],
    ["platform_lacks:previews", true],
    ["platform_lacks:media_files", true],
    ["platform_lacks:tagged_users", false],
    ["not_built:media_files", true],
  ])("%s is a known media refusal: %s", (detail, want) => {
    expect(refusesMedia(new RelayError(501, { detail }))).toBe(want);
  });
});
