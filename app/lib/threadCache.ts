import { relayNow } from "@/lib/ageClock";
import type { FanId } from "@/lib/fanId";
import { ofPreviewText } from "@/lib/ofRichText";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import type { SendFailure } from "@/lib/sendFailure";

export function toUtcIso(raw: string | undefined): string {
  if (!raw) return new Date().toISOString();
  const s = raw.trim();
  // Relay live rows carry zone-less UTC; new Date() would read it as the viewer's local time.
  const hasZone = /[zZ]$/.test(s) || /[+-]\d{2}:?\d{2}$/.test(s);
  const candidate = hasZone
    ? s
    : `${s.replace(" ", "T").replace(/(\.\d{3})\d+$/, "$1")}Z`;
  const d = new Date(candidate);
  return Number.isNaN(d.getTime()) ? s : d.toISOString();
}

export function insertByCreatedAt(list: OFMessage[], row: OFMessage): OFMessage[] {
  const t = Date.parse(toUtcIso(row.createdAt));
  if (Number.isNaN(t)) return [...list, row];
  let i = list.length;
  while (i > 0) {
    const prevT = Date.parse(toUtcIso(list[i - 1].createdAt));
    if (Number.isNaN(prevT) || prevT <= t) break;
    i--;
  }
  return i >= list.length
    ? [...list, row]
    : [...list.slice(0, i), row, ...list.slice(i)];
}

export function appendMsg(prev: OFMessage[], msg: OFMessage): OFMessage[] {
  return hasId(prev, msg) ? prev : [...prev, msg];
}

export function insertMsg(prev: OFMessage[], msg: OFMessage): OFMessage[] {
  return hasId(prev, msg) ? prev : insertByCreatedAt(prev, msg);
}

function hasId(prev: OFMessage[], msg: OFMessage): boolean {
  const incoming = String(msg.id);
  return prev.some((m) => String(m.id) === incoming);
}

const mediaCountOf = (m: OFMessage) => Math.max(m.mediaCount ?? 0, m.media?.length ?? 0);
const priceOf = (m: OFMessage) => Number(m.price ?? 0) || 0;
const realMediaIds = (m: OFMessage): string[] =>
  (m.media ?? [])
    .map((x) => x.id)
    .filter((id): id is number | string =>
      typeof id === "number" ? id > 0 : typeof id === "string" && id.length > 0 && !id.startsWith("-"))
    .map(String)
    .sort();
const sameMediaIds = (a: OFMessage, b: OFMessage): boolean => {
  const aIds = realMediaIds(a);
  const bIds = realMediaIds(b);
  return !aIds.length || !bIds.length || aIds.length !== bIds.length || aIds.every((id, i) => id === bIds[i]);
};

export const awaitingEcho = (m: OFMessage) =>
  m._tempId != null && String(m.id) === String(m._tempId) && !m._queued && !m._uploading && (m._failed ? !!m._failedUncertain : !!m._pending);

const sameSend = (a: OFMessage, b: OFMessage) =>
  ofPreviewText(a.text ?? "") === ofPreviewText(b.text ?? "")
  && mediaCountOf(a) === mediaCountOf(b)
  && priceOf(a) === priceOf(b)
  && (a.giphyId ?? "") === (b.giphyId ?? "")
  && sameMediaIds(a, b);

const ECHO_EARLY_MS = 60_000;
const ECHO_LATE_MS = 2 * 60_000;

const inEchoWindow = (bubble: OFMessage, row: OFMessage): boolean => {
  const at = Date.parse(toUtcIso(row.createdAt));
  const tooEarly = at < Date.parse(toUtcIso(bubble.createdAt)) - ECHO_EARLY_MS;
  const tooLate = at > (bubble._uncertainAt ?? Infinity) + ECHO_LATE_MS;
  return !tooEarly && !tooLate;
};

export function claimEcho(waiting: readonly OFMessage[], row: OFMessage): OFMessage | undefined {
  const matches = waiting.filter((m) => awaitingEcho(m) && sameSend(m, row) && inEchoWindow(m, row));
  return matches.find((m) => !m._failed) ?? matches[0];
}

export function absorbRow(from: OFMessage, row: OFMessage): OFMessage {
  const merged = mergeMedia(from, row);
  const was = awaitingEcho(from) ? from : from._was;
  return withReply({
    ...merged, media: merged.media?.length ? merged.media : from.media, ...(was && { _echo: row, _was: was }),
  }, from);
}

export function insertOutboundEcho(prev: OFMessage[], echo: OFMessage): OFMessage[] {
  if (hasId(prev, echo)) return prev;
  const bubble = claimEcho(prev, echo);
  if (!bubble) return insertByCreatedAt(prev, echo);
  return prev.map((m) => (m === bubble ? absorbRow(m, echo) : m));
}

function withReply(row: OFMessage, ...from: (OFMessage | undefined)[]): OFMessage {
  const quote = row.replyToMessage ?? from.find((m) => m?.replyToMessage)?.replyToMessage;
  const quoteId = row.replyToMessageId ?? from.find((m) => m?.replyToMessageId != null)?.replyToMessageId;
  if ((quote ?? null) === (row.replyToMessage ?? null) && quoteId === row.replyToMessageId) return row;
  return { ...row, replyToMessage: quote, replyToMessageId: quoteId };
}

const settled = (m: OFMessage, tempId: number) => m._tempId === tempId && String(m.id) !== String(tempId);

export function reconcileMsg(prev: OFMessage[], tempId: number, serverMsg: OFMessage): OFMessage[] {
  const opt = prev.find((m) => m._tempId === tempId);
  if (!opt) return prev;
  const serverId = String(serverMsg.id);
  const existingReal = prev.find((m) => m !== opt && String(m.id) === serverId);
  const twin = existingReal?._was;
  const foreign = opt._echo && String(opt._echo.id) !== serverId ? opt._echo : undefined;
  const out = existingReal && !twin
    ? prev
      .filter((m) => m !== opt)
      .map((m) => (m === existingReal ? withReply(mergeMedia(opt, m), serverMsg, opt) : m))
    : prev.map((m) => (m === opt ? withReply(mergeMedia(m, serverMsg), m) : twin && m === existingReal ? twin : m));
  return foreign ? insertOutboundEcho(out, foreign) : out;
}

export function echoSettled(list: OFMessage[] | undefined, tempId: number): boolean {
  return !!list?.some((m) => settled(m, tempId));
}

const failed = (m: OFMessage, failure?: SendFailure): OFMessage => ({
  ...m,
  _failed: true,
  _pending: false,
  _failedReason: failure?.reason,
  _failedMediaIds: failure?.refusedMediaIds,
  _failedUncertain: failure?.uncertain,
  _uncertainAt: failure?.uncertain && (m._uncertainAt ?? relayNow()),
  _failedPaused: failure?.paused,
  _failedUpdating: failure?.updating,
  _failedConsent: failure?.consent,
});

export function failMsg(prev: OFMessage[], tempId: number, failure?: SendFailure): OFMessage[] {
  const taken = prev.find((m) => m._was && settled(m, tempId));
  if (!taken?._was || !taken._echo) {
    return prev.map((m) => (m._tempId === tempId && !settled(m, tempId) ? failed(m, failure) : m));
  }
  const ours = failed(taken._was, failure);
  if (failure?.uncertain) return prev.map((m) => (m === taken ? { ...m, _was: ours } : m));
  return insertOutboundEcho(prev.map((m) => (m === taken ? ours : m)), taken._echo);
}

export function setMsgQueued(prev: OFMessage[], tempId: number, queued: boolean): OFMessage[] {
  let changed = false;
  const next = prev.map((m) => {
    if (m._tempId !== tempId || String(m.id) !== String(tempId) || !!m._queued === queued) return m;
    changed = true;
    return { ...m, _queued: queued || undefined };
  });
  return changed ? next : prev;
}

export function dropMsg(prev: OFMessage[], tempId: number): OFMessage[] {
  return prev.filter((m) => m._tempId !== tempId || settled(m, tempId));
}

export function evictMessage(list: OFMessage[], id: FanId): OFMessage[] {
  const gone = String(id);
  const out = list.filter((m) => String(m.id) !== gone);
  return out.length === list.length ? list : out;
}

export function previewAfterDelete(list: OFMessage[] | undefined, gone: FanId): OFChatItem["lastMessage"] {
  let best: OFMessage | undefined;
  let bestT = -Infinity;
  for (const m of list ?? []) {
    if (String(m.id) === String(gone) || (m._tempId != null && !settled(m, m._tempId)) || m._pending || m._failed || m._isFutureScheduled) continue;
    const t = Date.parse(toUtcIso(m.createdAt));
    if (t >= bestT) { best = m; bestT = t; }
  }
  if (!best) return undefined;
  const { id, text, fromUser, createdAt, mediaCount, media, isFree, price, isTip, isOpened, lockedText } = best;
  return {
    id: id as number, text, fromUser, createdAt, mediaCount: mediaCount ?? media?.length ?? 0,
    isFree, price, isTip, isOpened, lockedText,
  };
}

const TOMBSTONES_MAX = 500;
const tombstones = new Map<string, Set<string>>();

export function tombstoneMessage(accountId: string, id: FanId): void {
  let set = tombstones.get(accountId);
  if (!set) { set = new Set(); tombstones.set(accountId, set); }
  set.delete(String(id));
  set.add(String(id));
  if (set.size > TOMBSTONES_MAX) set.delete(set.values().next().value!);
}

export function dropTombstoned(accountId: string | null, list: OFMessage[]): OFMessage[] {
  const set = accountId == null ? undefined : tombstones.get(accountId);
  if (!set?.size) return list;
  const out = list.filter((m) => !set.has(String(m.id)));
  return out.length === list.length ? list : out;
}

// OF's CDN takes ~2-3s to populate file urls, so the server reply often has media with no playable urls.
function mergeMedia(opt: OFMessage, server: OFMessage): OFMessage {
  if (!opt?.media?.length || !server?.media?.length) return { ...server, _pending: false, _tempId: opt._tempId };
  const byId = new Map<number, OFMessage["media"][number]>();
  for (const om of opt.media) if (typeof om.id === "number") byId.set(om.id, om);
  const mergedMedia = server.media.map((sm, i) => {
    if (Object.values(sm.files ?? {}).some((f) => (f as { url?: string } | null)?.url)) return sm;
    const fallback =
      (typeof sm.id === "number" ? byId.get(sm.id) : undefined) || opt.media[i];
    return fallback?.files ? { ...sm, files: fallback.files } : sm;
  });
  return { ...server, media: mergedMedia, _pending: false, _tempId: opt._tempId };
}

export const THREAD_KEEP = 90;

// Kept rows are the contiguous newest tail so paging older from the cache minimum crosses no gap.
export function trimThread(list: OFMessage[], keep: number): OFMessage[] {
  const optimistic = (m: OFMessage) => !(Number(m.id) > 0);
  let real = 0;
  let cut = -1;
  for (let i = list.length - 1; i >= 0; i--) {
    if (optimistic(list[i])) continue;
    if (++real > keep) { cut = i; break; }
  }
  if (cut < 0) return list;
  return list.filter((m, i) => i > cut || optimistic(m));
}
