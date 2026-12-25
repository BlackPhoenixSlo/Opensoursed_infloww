/**
 * composerDraft — the chat Composer's draft beyond its text: the PPV price
 * and lock, attached media and their free previews, the schedule, @-tagged
 * creators and GIFs. A pure reducer, so a send clears it and a refused
 * schedule restores it in one step each, and `canSend` / `buildSendArgs`
 * read one value instead of ten.
 *
 *   • The text is not here: it is the chat's sessionStorage draft
 *     (`useChatDraft`), which the Fan List reads too.
 *   • `sent` empties the draft, `lockedText` included (it used to ride on to
 *     the next PPV). `restore` puts a snapshot back: a refused schedule's
 *     (`afterRefusedSchedule` decides whether it may overwrite what the
 *     chatter has done since, or is offered beside it).
 *   • A template is a snapshot (`pickTemplate`, lib/composeDraft
 *     `applyTemplate`): media, preview count, price and GIF replace what was
 *     there; a free one clears the price and the lock. Its tags join the
 *     picked ones. A paid one opens the PPV row. (The Composer sets the text.)
 *     A Script step's template is `script`, so its send advances the Script;
 *     `sent` and the FM bubble's AI draft (`dropScript`) forget it, `clearPpv`
 *     keeps it (the text it rode on stays).
 *   • A Vault pick (`pickVault`) replaces the picked media wholesale but keeps
 *     an upload still transcoding (`_claim`) and an uploaded item's own files
 *     and blob preview; media with a suggested price set the price to the
 *     highest of them and open the PPV row.
 *   • OF's rich text (bold, italic, colour, size): the text's markup lives in
 *     `rich` beside its plain text (the Composer's `text`, what the Fan List,
 *     "/" search, translation and sensitive words read); the send carries the
 *     markup while the text is still that plain text (`richText`), so text
 *     replaced from outside (Use translation) goes plain with no flag to keep.
 *     The rich editor's edits set it (`setRich`); a formatted template sets
 *     it only where the account takes OF markup (`pickTemplate`'s `rich`: an
 *     OnlyFans account, never Fansly). "Aa" (`aa`) and the box it puts the
 *     text in are `mode`, lib/ofRichMode's state machine.
 *   • Blob previews are a side effect and stay out of it (useBlobPreviews).
 */

import { sameUserId, type FanId } from "@/lib/fanId";
import { applyTemplate, canBeFreePreview } from "@/lib/composeDraft";
import { isSourceScript } from "@/lib/chatSlots";
import { hasOfFormatting, isOfHtml } from "@/lib/ofRichText";
import { PLAIN_MODE, richMode, type RichMode } from "@/lib/ofRichMode";
import type { VaultMedia } from "@/lib/relay";
import { parsePrice, sanitizePriceInput } from "@/lib/priceInput";
import { priceNote } from "@/lib/sendGuards";
import type { PendingUpload } from "@/hooks/useComposerUploads";

import { gifPlan } from "./composerSubmit";
import type { PickedGif } from "./GifPicker";
import type { PickedTemplate } from "./TemplatePicker";
import type { TaggedCreatorChoice } from "./TagCreatorsPicker";
import { richMatches } from "./composerSignal";

export const PLACEHOLDER_REASON = "Fill in the script placeholders";

export function quickScriptInsertReason({ vaultMedia, historyLoaded, sensitive, placeholder }: {
  vaultMedia: boolean;
  historyLoaded: boolean;
  sensitive: boolean;
  placeholder: boolean;
}): string | null {
  if (placeholder) return PLACEHOLDER_REASON;
  if (sensitive) return "Sensitive words";
  if (vaultMedia && !historyLoaded) return "Purchase history not loaded";
  return null;
}

export interface SendArgs {
  text: string;
  price?: number;
  lockedText?: boolean;
  attached?: VaultMedia[];
  // Vault media ids sent UNLOCKED when price > 0; the locked/unlocked split is per media id, not by position
  previews?: FanId[];
  scheduledAt?: string;
  // Picker guarantees taggable creators: OF 400s otherwise
  taggedUsers?: number[];
  // OF accepts a single GIF per send; the parent splits multiple
  giphyId?: string;
  uploads?: PendingUpload[];
  savedReplyId?: number;
  clickedAt?: number;
}

export type ScriptRecipient = Readonly<{ accountId: string | null; fanId: FanId }>;

export type PendingScriptSend = Readonly<{ to: ScriptRecipient; inputTs?: number }>;

export interface ComposerDraft {
  pendingScriptSend: PendingScriptSend | null;
  price: string;
  priceFromPick: boolean;
  priceOpen: boolean;
  lockedText: boolean;
  attached: VaultMedia[];
  previewCount: number;
  scheduleOpen: boolean;
  scheduleAt: string;
  taggedCreators: TaggedCreatorChoice[];
  pickedGifs: PickedGif[];
  script: { scriptId: string; scriptStep: number } | null;
  rich: { html: string; plain: string } | null;
  mode: RichMode;
  replyId: number | null;
  stepDraft: boolean;
}

export const EMPTY_DRAFT: ComposerDraft = {
  pendingScriptSend: null,
  price: "", priceFromPick: false, priceOpen: false, lockedText: false, attached: [], previewCount: 0,
  scheduleOpen: false, scheduleAt: "", taggedCreators: [], pickedGifs: [], script: null, rich: null, replyId: null,
  mode: PLAIN_MODE, stepDraft: false,
};

const PPV_EMPTY: Pick<
  ComposerDraft, "price" | "priceFromPick" | "priceOpen" | "lockedText" | "attached" | "previewCount" | "scheduleOpen" | "scheduleAt" | "pickedGifs"
> = {
  price: "", priceFromPick: false, priceOpen: false, lockedText: false, attached: [], previewCount: 0, scheduleOpen: false,
  scheduleAt: "", pickedGifs: [],
};

export function sentReplyId(d: ComposerDraft): number | null {
  return d.replyId != null && !isSourceScript(d.script?.scriptId) ? d.replyId : null;
}

function unlinked(left: Pick<ComposerDraft, "attached" | "pickedGifs">, text: string): boolean {
  return text.trim() === "" && left.attached.length === 0 && left.pickedGifs.length === 0;
}

export type DraftAction =
  | { type: "pickTemplate"; t: PickedTemplate; allowRich: boolean; sendTo?: ScriptRecipient; inputTs?: number }
  | { type: "editText"; to: string }
  | { type: "consumeScriptSend" }
  | { type: "aa" }
  | { type: "setRich"; rich: { html: string; plain: string } | null }
  | { type: "pickVault"; picked: VaultMedia[]; text: string }
  | { type: "uploaded"; media: VaultMedia[] }
  | { type: "reorder"; attached: VaultMedia[] }
  | { type: "removeAttachment"; id: FanId; text: string }
  | { type: "setPrice"; raw: string }
  | { type: "setPriceOpen"; open: boolean }
  | { type: "setLockText"; on: boolean }
  | { type: "stepPreviews"; by: 1 | -1 }
  | { type: "schedule"; open?: boolean; at?: string }
  | { type: "addGif"; gif: PickedGif }
  | { type: "removeGif"; id: string; text: string }
  | { type: "setTags"; tags: TaggedCreatorChoice[] }
  | { type: "clearPpv"; text: string }
  | { type: "dropScript" }
  | { type: "endScript"; scriptId: string }
  | { type: "sent" }
  | { type: "clear" }
  | { type: "restore"; snapshot: ComposerDraft };

function suggestedTopCents(items: readonly VaultMedia[]): number {
  return items.reduce((max, m) => {
    const c = m._ai?.suggested_price_cents;
    return typeof c === "number" && c > max ? c : max;
  }, 0);
}

export function composerDraft(s: ComposerDraft, a: DraftAction): ComposerDraft {
  switch (a.type) {
    case "pickTemplate": {
      const { scriptId, scriptStep } = a.t;
      const script = scriptId && typeof scriptStep === "number" ? { scriptId, scriptStep } : null;
      const rich = a.allowRich && hasOfFormatting(a.t.displayText) ? { html: a.t.displayText.trim(), plain: a.t.text } : null;
      const mode = richMode(s.mode, { type: "loaded", formatted: !!rich, allowed: a.allowRich });
      return {
        ...applyTemplate(s, a.t), priceFromPick: false, priceOpen: a.t.price > 0, script, rich, mode, replyId: a.t.replyId ?? null,
        pendingScriptSend: a.sendTo ? { to: a.sendTo, inputTs: a.inputTs } : null, stepDraft: false,
      };
    }
    case "consumeScriptSend":
      return { ...s, pendingScriptSend: null };
    case "editText": {
      const next = s.stepDraft && a.to.trim() === "" ? { ...s, stepDraft: false } : s;
      return next.replyId != null && unlinked(next, a.to) ? { ...next, replyId: null } : next;
    }
    case "aa":
      return { ...s, mode: richMode(s.mode, { type: "aa", formatted: s.rich != null }) };
    case "setRich": {
      const mode = richMode(s.mode, { type: "edited", formatted: a.rich != null });
      return a.rich?.html === s.rich?.html && mode === s.mode ? s : { ...s, rich: a.rich, mode };
    }
    case "pickVault": {
      const byId = new Map(s.attached.map((m) => [m.id, m]));
      const attached = [
        ...a.picked.map((p) => {
          const had = byId.get(p.id);
          return had ? { ...p, ...had, _ai: p._ai ?? had._ai, files: had.files ?? p.files } : p;
        }),
        ...s.attached.filter((m) => m._claim),
      ];
      // A bundle is worth the HIGHEST suggested price in it; a typed price
      // stays.
      const top = suggestedTopCents(attached);
      const next = { ...s, attached };
      if (unlinked(next, a.text)) next.replyId = null;
      if (!s.price || s.priceFromPick) {
        if (top > 0) return { ...next, price: (top / 100).toFixed(2), priceFromPick: true, priceOpen: true };
        if (s.priceFromPick) return { ...next, price: "", priceFromPick: false };
      }
      return next;
    }
    case "uploaded": {
      const have = new Set(s.attached.map((m) => m.id));
      return { ...s, attached: [...s.attached, ...a.media.filter((m) => !have.has(m.id))] };
    }
    case "reorder":
      return { ...s, attached: a.attached };
    case "removeAttachment": {
      const attached = s.attached.filter((m) => !sameUserId(m.id, a.id));
      const next = { ...s, attached, replyId: unlinked({ ...s, attached }, a.text) ? null : s.replyId };
      if (!s.priceFromPick) return next;
      const top = suggestedTopCents(attached);
      return top > 0
        ? { ...next, price: (top / 100).toFixed(2), priceFromPick: true }
        : { ...next, price: "", priceFromPick: false };
    }
    case "setPrice":
      return { ...s, price: sanitizePriceInput(a.raw), priceFromPick: false };
    case "setPriceOpen":
      return { ...s, priceOpen: a.open };
    case "setLockText":
      return { ...s, lockedText: a.on };
    case "stepPreviews":
      return {
        ...s,
        previewCount: Math.max(0, Math.min(s.attached.length, effectivePreviewCount(s) + a.by)),
      };
    case "schedule":
      return { ...s, scheduleOpen: a.open ?? s.scheduleOpen, scheduleAt: a.at ?? s.scheduleAt };
    case "addGif":
      return {
        ...s,
        pickedGifs: s.pickedGifs.some((p) => p.id === a.gif.id) ? s.pickedGifs : [...s.pickedGifs, a.gif],
      };
    case "removeGif": {
      const pickedGifs = s.pickedGifs.filter((p) => p.id !== a.id);
      return { ...s, pickedGifs, replyId: unlinked({ ...s, pickedGifs }, a.text) ? null : s.replyId };
    }
    case "setTags":
      return { ...s, taggedCreators: a.tags };
    case "clearPpv":
      return { ...s, ...PPV_EMPTY, replyId: unlinked(PPV_EMPTY, a.text) ? null : s.replyId };
    case "endScript":
      return s.script?.scriptId === a.scriptId ? { ...s, script: null } : s;
    case "dropScript":
      return { ...s, script: null, replyId: null, stepDraft: true };
    case "sent":
    case "clear":
      return { ...EMPTY_DRAFT, mode: richMode(s.mode, { type: "sent" }) };
    case "restore":
      return { ...a.snapshot, pendingScriptSend: null };
  }
}

export function isEmptyDraft(d: ComposerDraft): boolean {
  return (
    d.price === "" && !d.priceOpen && !d.lockedText && d.attached.length === 0 && d.previewCount === 0 &&
    !d.scheduleOpen && d.scheduleAt === "" && d.taggedCreators.length === 0 && d.pickedGifs.length === 0 &&
    d.script == null && d.rich == null && d.replyId == null
  );
}

export function draftRestorable(d: ComposerDraft): boolean {
  return d.pendingScriptSend == null && isEmptyDraft({ ...d, rich: null });
}

export function richFromEditor(value: string, plainOf: (html: string) => string): { text: string; rich: ComposerDraft["rich"] } {
  if (!isOfHtml(value)) return { text: value, rich: null };
  const plain = plainOf(value);
  return { text: plain, rich: { html: value, plain } };
}

export function richText(d: ComposerDraft, text: string): string | null {
  return d.rich && richMatches(d.rich.plain, text) ? d.rich.html : null;
}

export interface FullDraft {
  text: string;
  draft: ComposerDraft;
}

export interface LiveDraft extends FullDraft {
  uploadChips: number;
}

export function isEmptyLiveDraft({ text, draft, uploadChips }: LiveDraft): boolean {
  return text === "" && uploadChips === 0 && isEmptyDraft(draft);
}

export function afterRefusedSchedule(now: LiveDraft | null): "restore" | "offer" {
  return now != null && isEmptyLiveDraft(now) ? "restore" : "offer";
}

export function paidPrice(d: ComposerDraft): number | null {
  const price = parsePrice(d.price);
  return price != null && price > 0 ? price : null;
}

export function effectivePreviewCount(d: ComposerDraft): number {
  return Math.max(0, Math.min(d.previewCount, d.attached.length));
}

export function isScheduling(d: ComposerDraft, now: number): boolean {
  return d.scheduleOpen && !!d.scheduleAt && new Date(d.scheduleAt).getTime() > now;
}

export interface SendCtx {
  text: string;
  disabled?: boolean;
  chatCanSend: boolean;
  uploading: boolean;
  uploadFailed: boolean;
  now: number;
  mediaOff?: string;
}

export const FAILED_UPLOAD_NOTE = "Retry or remove the failed upload first";
export const PAID_EMPTY_NOTE = "Add media or lock the text to set a price";

export function scheduleWaitReason(ctx: Pick<SendCtx, "uploading" | "uploadFailed">): string | null {
  if (ctx.uploadFailed) return FAILED_UPLOAD_NOTE;
  return ctx.uploading ? "Wait for the upload to finish before scheduling" : null;
}

export interface SendBlock { kind: "media_off" | "upload" | "price" | "paid_empty"; note: string }

export function sendBlocked(d: ComposerDraft, ctx: SendCtx, { scheduling = isScheduling(d, ctx.now) } = {}): SendBlock | null {
  if (ctx.mediaOff && (d.attached.length > 0 || ctx.uploading || ctx.uploadFailed || paidPrice(d) != null)) {
    return { kind: "media_off", note: ctx.mediaOff };
  }
  const upload = scheduling ? scheduleWaitReason(ctx) : ctx.uploadFailed ? FAILED_UPLOAD_NOTE : null;
  if (upload) return { kind: "upload", note: upload };
  const price = priceNote(parsePrice(d.price));
  if (price) return { kind: "price", note: price };
  const paidEmpty = paidEmptyNote(d, ctx);
  return paidEmpty ? { kind: "paid_empty", note: paidEmpty } : null;
}

export function sendBlockedReason(d: ComposerDraft, ctx: SendCtx, opts: { scheduling?: boolean } = {}): string | null {
  return sendBlocked(d, ctx, opts)?.note ?? null;
}

function freePreviewIds(d: ComposerDraft): FanId[] {
  return d.attached.slice(0, effectivePreviewCount(d)).filter(canBeFreePreview).map((m) => m.id);
}

function paidEmptyNote(d: ComposerDraft, ctx: SendCtx): string | null {
  if (paidPrice(d) == null || (d.lockedText && ctx.text.trim()) || ctx.uploading) return null;
  const previews = freePreviewIds(d);
  return d.attached.every((m) => previews.includes(m.id)) ? PAID_EMPTY_NOTE : null;
}

export function canSend(d: ComposerDraft, ctx: SendCtx): boolean {
  return (
    !ctx.disabled &&
    ctx.chatCanSend &&
    sendBlockedReason(d, ctx) == null &&
    (ctx.text.trim().length > 0 || d.attached.length > 0 || d.pickedGifs.length > 0 || ctx.uploading)
  );
}

export interface ViewCtx extends SendCtx {
  uploadChips: number;
}

export function composerView(d: ComposerDraft, ctx: ViewCtx) {
  const price = parsePrice(d.price);
  const paid = paidPrice(d);
  const previews = effectivePreviewCount(d);
  // OF refuses a paid price under $3
  const priceError = priceNote(price);
  const holds = d.attached.length > 0 || d.pickedGifs.length > 0 || ctx.uploadChips > 0 || paid != null;
  const ppvHeld = holds || d.scheduleOpen;
  return {
    paid,
    priceLabel: paid == null ? "" : `$${paid % 1 === 0 ? paid : paid.toFixed(2)}`,
    priceError,
    previews,
    showDivider: paid != null && previews > 0 && previews < d.attached.length,
    ppvHeld,
    ppvRowOpen: d.priceOpen || ppvHeld,
    held: holds,
    scheduling: isScheduling(d, ctx.now),
    canSend: canSend(d, ctx),
    sendBlockedReason: sendBlockedReason(d, ctx),
    timedBlockedReason: sendBlockedReason(d, ctx, { scheduling: true }),
  };
}

export type SendCaps = { lockedText: boolean; taggedUsers: boolean };

interface SendIntentContext {
  text: string;
  allowRich: boolean;
  accountId: string | null;
  fanId: FanId;
  quoteId: string | number | undefined;
  language: string | null;
  target: string | null;
  sendTranslated: boolean;
  uploadIds: readonly string[];
  caps?: SendCaps;
}

export function sendIntent(draft: ComposerDraft, ctx: SendIntentContext) {
  const text = ctx.text.trim();
  const args = buildSendArgs(draft, {
    text, now: 0, plainOnly: !ctx.allowRich, caps: ctx.caps ?? { lockedText: true, taggedUsers: true },
  });
  return {
    text,
    markup: args.text,
    accountId: ctx.accountId,
    fanId: String(ctx.fanId),
    quoteId: ctx.quoteId === undefined ? undefined : String(ctx.quoteId),
    language: ctx.sendTranslated || ctx.target != null ? ctx.language : null,
    target: ctx.target,
    sendTranslated: ctx.sendTranslated,
    schedule: draft.scheduleOpen ? draft.scheduleAt : "",
    price: args.price,
    lockedText: args.lockedText,
    mediaIds: draft.attached.map((media) => media.id),
    previews: args.previews,
    taggedUsers: args.taggedUsers,
    gifIds: draft.pickedGifs.map((gif) => gif.id),
    uploadIds: [...ctx.uploadIds],
    savedReplyId: args.savedReplyId,
  };
}

export type SendIntent = ReturnType<typeof sendIntent>;

export function sameIntent(a: SendIntent, b: SendIntent): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function isExpired(args: Pick<SendArgs, "scheduledAt">, now: number): boolean {
  return args.scheduledAt !== undefined && !(Date.parse(args.scheduledAt) > now);
}

export function buildSendArgs(
  d: ComposerDraft,
  opts: { text: string; delayMinutes?: number; now: number; plainOnly?: boolean; caps: SendCaps },
): SendArgs {
  // plainOnly: a Fansly account, or a translation sent in the draft's place, never sends OF markup
  const args: SendArgs = { text: (!opts.plainOnly && richText(d, opts.text)) || opts.text };
  const price = paidPrice(d);
  if (price != null) {
    args.price = price;
    if (opts.caps.lockedText) args.lockedText = d.lockedText;
    const free = effectivePreviewCount(d);
    if (free > 0) args.previews = freePreviewIds(d);
  }
  if (d.attached.length > 0) args.attached = d.attached;
  if (opts.caps.taggedUsers && d.taggedCreators.length > 0) args.taggedUsers = d.taggedCreators.map((c) => c.id);
  const { first: gif } = gifPlan(d.pickedGifs);
  if (gif) args.giphyId = gif.id;
  if (opts.delayMinutes && opts.delayMinutes > 0) {
    args.scheduledAt = new Date(opts.now + opts.delayMinutes * 60_000).toISOString();
  } else if (d.scheduleOpen && d.scheduleAt) {
    // datetime-local has no tz suffix: the Date constructor reads it as local
    const at = new Date(d.scheduleAt);
    args.scheduledAt = Number.isNaN(at.getTime()) ? d.scheduleAt : at.toISOString();
  }
  const replyId = sentReplyId(d);
  if (replyId != null && !args.scheduledAt) args.savedReplyId = replyId;
  return args;
}

// The FREE-badge render shares lib/composeDraft's rule so the UI never promises a free teaser the wire layer drops
export { canBeFreePreview };
