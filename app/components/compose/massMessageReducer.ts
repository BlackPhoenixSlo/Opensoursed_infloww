import { sendKey } from "@/lib/opId";
import { SENSITIVE_BLOCK_MESSAGE } from "@/lib/sensitiveWords";
import { previewIdsFor, textBoxReducer, wireMedia, type TextBoxAction } from "@/lib/composeDraft";
import { isOfHtml, OF_TEXT_MAX, ofPlainText, TEXT_TOO_LONG } from "@/lib/ofRichText";
import { plainLength } from "@/lib/ofRichTextEditor";
import { PLAIN_MODE, type RichMode } from "@/lib/ofRichMode";
import { localDatetimeToIso } from "@/lib/scheduleHistory";
import { can, DEFAULT_PLATFORM, type AccountPlatform, type Platform } from "@/lib/platformTable";
import { priceNote } from "@/lib/sendGuards";
import type { PickedGif } from "@/components/chat/GifPicker";
import type { TaggedCreatorChoice, VaultMedia } from "@/lib/relay";
import {
  applySavedAudience, audienceReducer, initAudience, isAccountSwitch, resetAudience, toggled, without,
  type AudienceAction, type AudienceState,
} from "@/components/audience/audienceReducer";
import { LISTS_FAILED, LISTS_LOADING, SYSTEM_AUDIENCES } from "@/components/audience/fanLists";

import { fanOutLocked, fanOutReducer, initFanOut, noTargetsReason, type FanOutAction, type FanOutState } from "./fanOut";
import { addsFans, disabledReason, filterNum, massFiltersApply, recentSentHours } from "./massSendGate";
import { SETTINGS_FAILED, SETTINGS_LOADING, type StandardMassSettings } from "./useMassComposerSettings";

export type MassLaunch = AccountPlatform | null;

export const DEFAULT_FILTER_SETTINGS = {
  onlineOnly: false,
  unreadLimit: "",
  recentChatHours: "",
  recentChatLimit: "",
  excludeRepliedHours: "",
  recentSentDays: "",
  recentSentOn: false,
  excludeInboundHours: "",
  excludeViewedMedia: false,
  excludeUnread: false,
  excludeCreators: false,
  unsendAfterHours: "",
  minTotalSpent: "",
  minTipped: "",
  subscribedOverMonths: "",
  expiredOverDays: "",
  funnelId: null as number | null,
};

export type StandardFilterSettings = typeof DEFAULT_FILTER_SETTINGS;

export interface SavedSettingsValid {
  listIds?: ReadonlySet<string>;
  smartListIds?: ReadonlySet<number>;
  funnelIds?: ReadonlySet<number>;
}

export interface MassForm extends AudienceState, FanOutState, StandardFilterSettings {
  platform: Platform;
  launch: MassLaunch;
  allModels: boolean;
  text: string;
  mode: RichMode;
  attached: VaultMedia[];
  price: string;
  previewCount: number;
  lockedText: boolean;
  smartInclude: Set<number>;
  smartExclude: Set<number>;
  schedule: string;
  taggedCreators: TaggedCreatorChoice[];
  pickedGifs: PickedGif[];
  gifPickerOpen: boolean;
  gifFailures: GifFailure[] | null;
  opId: string | null;
}

export interface GifFailure {
  id: string;
  title?: string;
  error: string;
}

export type MassField =
  | "text" | "attached" | "price" | "previewCount" | "lockedText" | "schedule" | "funnelId"
  | "taggedCreators" | "gifPickerOpen"
  | "onlineOnly" | "unreadLimit" | "recentChatHours" | "recentChatLimit" | "excludeRepliedHours" | "recentSentDays" | "recentSentOn"
  | "excludeInboundHours" | "excludeViewedMedia" | "excludeUnread" | "excludeCreators" | "unsendAfterHours" | "minTotalSpent" | "minTipped"
  | "subscribedOverMonths" | "expiredOverDays";

export type MassAction =
  | { [K in MassField]: { type: "field"; k: K; v: MassForm[K] } }[MassField]
  | { type: "appendText"; v: string }
  | Exclude<AudienceAction, { type: "setAccount" }>
  | { type: "setAccount"; id: string | null; platform?: Platform }
  | { type: "launchPlatform"; platform: MassLaunch }
  | { type: "toggleSmartInclude"; id: number }
  | { type: "toggleSmartExclude"; id: number }
  | { type: "setAllModels"; on: boolean }
  | TextBoxAction
  | { type: "addGif"; gif: PickedGif }
  | { type: "removeGif"; id: string }
  | { type: "gifSendsFailed"; failed: GifFailure[] }
  | { type: "opMinted"; id: string }
  | {
    type: "applySavedSettings";
    accountId: string;
    settings: Partial<StandardMassSettings>;
    preserveOnlineOnly?: boolean;
    valid?: SavedSettingsValid;
  }
  | FanOutAction;

export function fieldAction<K extends MassField>(
  k: K, v: MassForm[K],
): Extract<MassAction, { type: "field"; k: K }> {
  return { type: "field", k, v } as Extract<MassAction, { type: "field"; k: K }>;
}

export type MassPreset = {
  allModels?: boolean;
  onlineOnly?: boolean;
  text?: string;
  attached?: VaultMedia[];
  previewCount?: number;
};

export function initMassForm(
  accountId: string | null = null, platform: Platform = DEFAULT_PLATFORM, launch: MassLaunch = null,
  preset: MassPreset = {},
): MassForm {
  const form: MassForm = {
    ...initAudience(accountId),
    ...initFanOut(),
    ...DEFAULT_FILTER_SETTINGS,
    platform,
    launch,
    allModels: false,
    text: preset.text ?? "",
    mode: PLAIN_MODE,
    attached: preset.attached ?? [],
    price: "",
    previewCount: preset.previewCount ?? 0,
    lockedText: false,
    smartInclude: new Set(),
    smartExclude: new Set(),
    schedule: "",
    taggedCreators: [],
    pickedGifs: [],
    gifPickerOpen: false,
    gifFailures: null,
    onlineOnly: !!preset.onlineOnly,
    opId: null,
  };
  const next = preset.allModels ? massMessageReducer(form, { type: "setAllModels", on: true }) : form;
  return preset.onlineOnly && !next.onlineOnly ? { ...next, onlineOnly: true } : next;
}

function strOr(v: unknown, fallback: string): string {
  return typeof v === "string" ? v : fallback;
}

function boolOr(v: unknown, fallback: boolean): boolean {
  return typeof v === "boolean" ? v : fallback;
}

export function extractMassSettings(f: MassForm): StandardMassSettings {
  return {
    includes: Array.from(f.includes),
    excludes: Array.from(f.excludes),
    smartInclude: Array.from(f.smartInclude),
    smartExclude: Array.from(f.smartExclude),
    onlineOnly: f.onlineOnly,
    unreadLimit: f.unreadLimit,
    recentChatHours: f.recentChatHours,
    recentChatLimit: f.recentChatLimit,
    recentSentOn: f.recentSentOn,
    recentSentDays: f.recentSentDays,
    excludeRepliedHours: f.excludeRepliedHours,
    excludeInboundHours: f.excludeInboundHours,
    excludeViewedMedia: f.excludeViewedMedia,
    excludeUnread: f.excludeUnread,
    excludeCreators: f.excludeCreators,
    unsendAfterHours: f.unsendAfterHours,
    minTotalSpent: f.minTotalSpent,
    minTipped: f.minTipped,
    subscribedOverMonths: f.subscribedOverMonths,
    expiredOverDays: f.expiredOverDays,
    funnelId: f.funnelId,
  };
}

function audienceReset(s: MassForm): MassForm {
  return { ...resetAudience(s), smartInclude: new Set(), smartExclude: new Set() };
}

function dropAccountScoped(s: MassForm): MassForm {
  return { ...s, attached: [], previewCount: 0, taggedCreators: [] };
}

function onPlatform(s: MassForm, platform?: Platform): MassForm {
  if (!platform || platform === s.platform) return s;
  const excludes = can(platform, "mass_message")
    ? s.excludes : SYSTEM_AUDIENCES.reduce((set, a) => without(set, a.id), s.excludes);
  return { ...s, platform, excludes, text: isOfHtml(s.text) ? ofPlainText(s.text) : s.text, mode: PLAIN_MODE };
}

export function massMessageReducer(s: MassForm, a: MassAction): MassForm {
  switch (a.type) {
    case "progress":
    case "results":
      return fanOutReducer(s, a);
    case "discardResults": {
      const next = fanOutReducer(s, a);
      return next === s ? s : { ...next, opId: null };
    }
    case "opMinted":
      return { ...s, opId: a.id };
    case "launchPlatform": {
      const next = !fanOutLocked(s) && a.platform !== "unknown" && a.platform !== null
        ? onPlatform(s, a.platform) : s;
      return next.launch === a.platform ? next : { ...next, launch: a.platform };
    }
    case "gifSendsFailed":
      return { ...s, gifFailures: a.failed, progress: null };
  }
  // A round in flight, or a model that sent: content is locked so a paid broadcast can't be re-sent altered
  if (fanOutLocked(s)) return s;
  const next = editReducer(s, a);
  if (next === s || next.opId === null || massSendKey(next) === massSendKey(s)) return next;
  return { ...next, opId: null };
}

function massSendKey(f: MassForm): string {
  return sendKey(f.accountId, f.allModels, [...f.smartInclude], [...f.smartExclude],
    f.pickedGifs.slice(1).map((gif) => gif.id), buildMassBody(f));
}

function editReducer(s: MassForm, a: MassAction): MassForm {
  switch (a.type) {
    case "field":
      return s[a.k] === a.v ? s : { ...s, [a.k]: a.v };
    case "appendText":
      return { ...s, text: s.text + a.v };
    case "toggleInclude":
    case "toggleExclude":
    case "seedExclude":
      return audienceReducer(s, a);
    case "applySavedSettings": {
      if (s.accountId !== a.accountId || s.seededFor === a.accountId) return s;
      const cfg = a.settings;
      const { includes, excludes } = applySavedAudience(s, cfg, a.valid?.listIds);
      const validSmart = a.valid?.smartListIds;
      const smartOk = (id: number) => Number.isFinite(id) && (!validSmart || validSmart.has(id));
      const smartInclude = Array.isArray(cfg.smartInclude)
        ? new Set(cfg.smartInclude.map(Number).filter(smartOk))
        : s.smartInclude;
      const smartExclude = Array.isArray(cfg.smartExclude)
        ? new Set(cfg.smartExclude.map(Number).filter((id) => smartOk(id) && !smartInclude.has(id)))
        : s.smartExclude;
      const rawFunnel = typeof cfg.funnelId === "number" && Number.isFinite(cfg.funnelId) ? cfg.funnelId : null;
      const validFunnels = a.valid?.funnelIds;
      const funnelId = rawFunnel !== null && (!validFunnels || validFunnels.has(rawFunnel)) ? rawFunnel : null;
      return {
        ...s,
        seededFor: a.accountId,
        includes,
        excludes,
        smartInclude,
        smartExclude,
        onlineOnly: a.preserveOnlineOnly ? true : boolOr(cfg.onlineOnly, DEFAULT_FILTER_SETTINGS.onlineOnly),
        unreadLimit: strOr(cfg.unreadLimit, DEFAULT_FILTER_SETTINGS.unreadLimit),
        recentChatHours: strOr(cfg.recentChatHours, DEFAULT_FILTER_SETTINGS.recentChatHours),
        recentChatLimit: strOr(cfg.recentChatLimit, DEFAULT_FILTER_SETTINGS.recentChatLimit),
        recentSentOn: boolOr(cfg.recentSentOn, DEFAULT_FILTER_SETTINGS.recentSentOn),
        recentSentDays: strOr(cfg.recentSentDays, DEFAULT_FILTER_SETTINGS.recentSentDays),
        excludeRepliedHours: strOr(cfg.excludeRepliedHours, DEFAULT_FILTER_SETTINGS.excludeRepliedHours),
        excludeInboundHours: strOr(cfg.excludeInboundHours, DEFAULT_FILTER_SETTINGS.excludeInboundHours),
        excludeViewedMedia: boolOr(cfg.excludeViewedMedia, DEFAULT_FILTER_SETTINGS.excludeViewedMedia),
        excludeUnread: boolOr(cfg.excludeUnread, DEFAULT_FILTER_SETTINGS.excludeUnread),
        excludeCreators: boolOr(cfg.excludeCreators, DEFAULT_FILTER_SETTINGS.excludeCreators),
        unsendAfterHours: strOr(cfg.unsendAfterHours, DEFAULT_FILTER_SETTINGS.unsendAfterHours),
        minTotalSpent: strOr(cfg.minTotalSpent, DEFAULT_FILTER_SETTINGS.minTotalSpent),
        minTipped: strOr(cfg.minTipped, DEFAULT_FILTER_SETTINGS.minTipped),
        subscribedOverMonths: strOr(cfg.subscribedOverMonths, DEFAULT_FILTER_SETTINGS.subscribedOverMonths),
        expiredOverDays: strOr(cfg.expiredOverDays, DEFAULT_FILTER_SETTINGS.expiredOverDays),
        funnelId,
      };
    }
    case "toggleSmartInclude":
      return { ...s, smartInclude: toggled(s.smartInclude, a.id), smartExclude: without(s.smartExclude, a.id) };
    case "toggleSmartExclude":
      return { ...s, smartExclude: toggled(s.smartExclude, a.id), smartInclude: without(s.smartInclude, a.id) };
    case "setAccount": {
      const next = onPlatform(audienceReducer(s, a), a.platform);
      return isAccountSwitch(s.accountId, a.id)
        ? { ...audienceReset(dropAccountScoped(next)), ...DEFAULT_FILTER_SETTINGS }
        : next;
    }
    case "setAllModels":
      if (a.on === s.allModels) return s;
      return audienceReset(a.on
        ? { ...dropAccountScoped(s), ...DEFAULT_FILTER_SETTINGS, ...initFanOut(), allModels: true, accountId: null, price: "", lockedText: false }
        : { ...s, ...DEFAULT_FILTER_SETTINGS, ...initFanOut(), allModels: false });
    case "pickTemplate":
    case "aa":
      return textBoxReducer(s, a);
    case "addGif":
      return s.pickedGifs.some((g) => g.id === a.gif.id)
        ? { ...s, gifPickerOpen: false }
        : { ...s, pickedGifs: [...s.pickedGifs, a.gif], gifPickerOpen: false };
    case "removeGif":
      return { ...s, pickedGifs: s.pickedGifs.filter((g) => g.id !== a.id) };
  }
  return s;
}

export function effectivePrice(f: Pick<MassForm, "allModels" | "price">): number {
  return f.allModels ? 0 : f.price ? Number(f.price) : 0;
}

export function liveMedia(f: Pick<MassForm, "allModels" | "attached">): VaultMedia[] {
  return f.allModels ? [] : f.attached;
}

export interface MassCtx {
  broadcastCount: number;
  sensitive: boolean;
  sendNow: boolean;
  schedule: boolean;
  lists: "ready" | "loading" | "failed";
  settings?: "ready" | "loading" | "failed";
}

export const MASS_ALREADY_SENT = "The broadcast was sent. Close this and start a new one to send again.";

export const MASS_SAVE_ONE_CREATOR = "Save works for one Creator at a time: turn off All models";

export const MASS_ONE_GIF_ALL_MODELS = "All-models broadcasts carry one GIF: remove the extra ones";

const tooManyGifs = (f: Pick<MassForm, "allModels" | "pickedGifs">) => f.allModels && f.pickedGifs.length > 1;

export function gifNote(f: Pick<MassForm, "allModels" | "pickedGifs">): string {
  const n = f.pickedGifs.length;
  if (tooManyGifs(f)) return MASS_ONE_GIF_ALL_MODELS;
  return n > 1 ? `${n} GIFs — first rides this broadcast; rest fan out as standalone sends` : "1 GIF attached";
}

export function canSaveMassSettings(
  f: Pick<MassForm, "allModels" | "accountId" | "gifFailures" | "progress" | "results">,
  ctx: Pick<MassCtx, "lists" | "settings">,
): string | null {
  if (ctx.settings === "failed") return SETTINGS_FAILED;
  if (ctx.lists === "failed") return LISTS_FAILED;
  if (ctx.lists === "loading") return LISTS_LOADING;
  if (ctx.settings === "loading") return SETTINGS_LOADING;
  if (f.gifFailures || fanOutLocked(f)) return MASS_ALREADY_SENT;
  if (f.allModels) return MASS_SAVE_ONE_CREATOR;
  if (!f.accountId) return "Pick an account";
  return null;
}

export function validateMass(f: MassForm, ctx: MassCtx): string | null {
  if (ctx.settings === "failed") return SETTINGS_FAILED;
  if (ctx.lists === "failed") return LISTS_FAILED;
  if (ctx.lists === "loading") return LISTS_LOADING;
  if (ctx.settings === "loading") return SETTINGS_LOADING;
  if (f.gifFailures) return MASS_ALREADY_SENT;
  if (ctx.sensitive) return SENSITIVE_BLOCK_MESSAGE;
  if (ctx.broadcastCount === 0) return f.allModels ? noTargetsReason(f.results) : "Pick an account";
  if (!f.text.trim() && liveMedia(f).length === 0 && f.pickedGifs.length === 0) {
    return f.allModels ? "Add text or a GIF" : "Add text, media, or a GIF";
  }
  if (plainLength(f.text) > OF_TEXT_MAX) return TEXT_TOO_LONG;
  if (tooManyGifs(f)) return MASS_ONE_GIF_ALL_MODELS;
  if (f.includes.size === 0 && (f.allModels || f.smartInclude.size === 0)) {
    return f.allModels
      ? "Pick at least one audience list to include"
      : "Pick at least one audience list or Smart List to include";
  }
  const price = effectivePrice(f);
  if (!Number.isFinite(price) || price < 0) return "Invalid price";
  const note = priceNote(price);
  if (note) return note;
  return disabledReason(f, ctx);
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

export function confirmPrompt(
  f: Pick<MassForm, "allModels" | "schedule" | "includes" | "smartInclude">,
  broadcastCount: number,
): string {
  const action = f.schedule ? "Schedule" : "Broadcast";
  const target = f.allModels
    ? plural(broadcastCount, "model")
    : f.smartInclude.size > 0
      ? `${plural(f.smartInclude.size, "Smart List")} only`
      : plural(f.includes.size, "audience group");
  return `${action} from ${target}?`;
}

export const OF_FEE = 0.2;

export interface MassResolved {
  userIds?: number[];
  excludeUserIds?: number[];
}

export function buildMassBody(f: MassForm, r: MassResolved = {}): Record<string, unknown> {
  const price = effectivePrice(f);
  const media = liveMedia(f);
  const userIds = r.userIds ?? [];
  // OF unions userLists and userIds: an include segment must be the WHOLE audience, else it could only add recipients
  const segmentIsAudience = userIds.length > 0;
  const body: Record<string, unknown> = {
    text: f.text.trim(),
    scheduled_date: f.schedule ? localDatetimeToIso(f.schedule) : null,
    user_lists: segmentIsAudience ? [] : Array.from(f.includes),
    user_ids: userIds,
    excluded_users: r.excludeUserIds ?? [],
    excluded_user_lists: Array.from(f.excludes),
    price,
    locked_text: !f.allModels && f.lockedText && price > 0,
    media_files: media.map(wireMedia),
  };
  if (segmentIsAudience) body.require_recipients = true;
  const previews = previewIdsFor(media, f.previewCount, price);
  if (previews.length > 0) body.previews = previews;
  if (!f.allModels && f.taggedCreators.length > 0) body.tagged_users = f.taggedCreators.map((c) => c.id);
  if (f.funnelId) body.funnel_id = f.funnelId;
  // OF accepts ONE GIF per send: the first rides this one, gifOnlyForm sends the rest
  const gif = f.pickedGifs[0]?.id;
  if (gif) body.giphy_id = gif;
  if (!massFiltersApply(f)) return body;
  if (addsFans(f)) {
    const ul = filterNum(f.unreadLimit);
    if (ul) body.unread_limit = Math.floor(ul);
    const rch = filterNum(f.recentChatHours);
    if (rch) body.recent_chat_hours = rch;
    const rcl = rch && filterNum(f.recentChatLimit);
    if (rcl) body.recent_chat_limit = Math.floor(rcl);
  }
  const erh = f.recentSentOn && recentSentHours(f);
  if (erh) body.exclude_replied_hours = erh;
  const eih = filterNum(f.excludeInboundHours);
  if (eih) body.exclude_inbound_hours = eih;
  if (f.excludeViewedMedia) body.exclude_viewed_media = true;
  if (f.excludeUnread) body.exclude_unread = true;
  if (f.excludeCreators) body.exclude_creators = true;
  const uah = filterNum(f.unsendAfterHours);
  if (uah && !f.schedule) body.unsend_after_hours = uah;
  if (f.onlineOnly) body.online_only = true;
  const mts = filterNum(f.minTotalSpent);
  if (mts) body.min_total_spent = Math.round(mts / (1 - OF_FEE) * 100) / 100;
  const mt = filterNum(f.minTipped);
  if (mt) body.min_tipped = mt;
  const som = filterNum(f.subscribedOverMonths);
  if (som) body.subscribed_over_days = som * 30;
  const eod = filterNum(f.expiredOverDays);
  if (eod) body.expired_over_days = eod;
  return body;
}

// A second price would charge the fan again
export function gifOnlyForm(f: MassForm, gif: PickedGif): MassForm {
  return {
    ...f, text: "", attached: [], price: "", lockedText: false, previewCount: 0, taggedCreators: [],
    funnelId: null, pickedGifs: [gif],
  };
}
