"use client";

import { currentCellMap } from "@/lib/cellMap";
import { type PerfEvent, type PerfTabContext } from "@/lib/perfLog";
import { byteLen, eventId, packChunks } from "@/lib/perfPack";
import {
  CHUNK_BYTES, CHUNK_EVENTS, type ChunkEnv, createPerfOutbox, eventBytes, idbStore, jitterMs,
  type SendResult,
} from "@/lib/perfOutbox";

const STATS_EVERY_MS = 60_000;
const APP_VERSION = /^[0-9a-z]{8}$/;
const CELL = /^[a-z0-9-]{1,32}$/;

export interface PerfV2Deps {
  docId: string;
  tabCtx: PerfTabContext;
  ingestUrl: () => string | null;
  onHeldForUrl: () => void;
  onCaptureChange: (on: boolean) => void;
  onGoV2: () => void;
  emitStats: (meta: Record<string, unknown>) => PerfEvent | null;
  observerStats: () => object;
  getDocSeq: () => number;
  getLost: () => number;
  isCapturing: () => boolean;
  getPrincipal: () => string | null;
  keepaliveFree: () => number;
  reserveKeepalive: (bytes: number) => (() => void) | null;
  earlyEvents: PerfEvent[];
  earlyAcked: string[];
  initialPrincipal: string | null;
}

export interface PerfV2Handle {
  v2Active: () => boolean;
  add: (evt: PerfEvent) => void;
  ack: (ids: string[]) => void;
  setPrincipal: (p: string) => void;
  captureOn: () => void;
  captureOff: () => void;
  online: () => void;
  flush: () => void;
  hidden: () => void;
  unloadSend: (lead: [number, number] | null, persistOnFail?: boolean) => boolean;
  retry: (herd: boolean) => void;
  captureStats: (now: number) => void;
  pendingCount: () => number;
}

function placedCell(accountId: string | undefined): string | undefined {
  if (accountId == null) return undefined;
  const cell = currentCellMap()?.accounts.find((a) => a.account_id === accountId)?.cell;
  return cell && CELL.test(cell) ? cell : undefined;
}

function v2Event(e: PerfEvent): Record<string, unknown> {
  const meta = { ...e.meta };
  const seq = meta.seq;
  const rid = meta.rid;
  delete meta.docId;
  delete meta.seq;
  delete meta.rid;
  return {
    v: 2, kind: e.kind, opId: e.opId, phase: e.phase, ts: e.ts, seq, ...(typeof rid === "string" ? { rid } : {}),
    fgMs: e.fgMs, startMs: e.startMs, accountId: e.accountId, cell: e.cell ?? placedCell(e.accountId), trigger: e.trigger,
    ...(e.meta ? { meta } : {}),
  };
}

function postV2(url: string, body: string, keepalive = false): Promise<SendResult> {
  return fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body,
    keepalive,
    credentials: "same-origin",
    referrerPolicy: "no-referrer",
  }).then(async (r) => {
    const reply: SendResult = { status: r.status, body: await r.json().catch(() => undefined) };
    const after = Number(r.headers.get("Retry-After"));
    if (r.headers.has("Retry-After") && Number.isFinite(after) && after >= 0) reply.retryAfterMs = after * 1000;
    return reply;
  });
}

export function createPerfV2(deps: PerfV2Deps): PerfV2Handle {
  const { docId, tabCtx, ingestUrl, onHeldForUrl, onCaptureChange, onGoV2, emitStats, observerStats } = deps;
  let v2FromSeq: number | null = null;
  let probeFailed = false;
  let lastStatsAt = -Infinity;
  const counts = { rejected: 0, droppedPrincipal: 0 };

  function pageEnv(): ChunkEnv {
    const app = process.env.NEXT_PUBLIC_BUILD_ID;
    return { parentTabId: tabCtx.parentTabId, ...(app && APP_VERSION.test(app) ? { appVersion: app } : {}) };
  }

  function v2Body(principal: string, events: readonly PerfEvent[], env: ChunkEnv = pageEnv()): string {
    const first = events[0];
    return JSON.stringify({
      tabId: first?.tabId ?? tabCtx.tabId,
      docId: typeof first?.meta?.docId === "string" ? first.meta.docId : docId,
      parentTabId: env.parentTabId ?? null,
      ...(env.appVersion && APP_VERSION.test(env.appVersion) ? { appVersion: env.appVersion } : {}),
      principal,
      sentAt: Date.now(),
      events: events.map(v2Event),
    });
  }

  function noteReply(body: unknown): boolean {
    if (typeof body !== "object" || body === null || (body as { v?: unknown }).v !== 2) return false;
    const b = body as { rejected?: unknown; droppedPrincipal?: unknown; capture?: unknown };
    if (Number.isSafeInteger(b.rejected)) counts.rejected += b.rejected as number;
    if (Number.isSafeInteger(b.droppedPrincipal)) counts.droppedPrincipal += b.droppedPrincipal as number;
    onCaptureChange(b.capture !== false);
    return true;
  }

  function sendV2(principal: string, events: PerfEvent[], env?: ChunkEnv): Promise<SendResult> {
    const url = ingestUrl();
    if (!url) onHeldForUrl();
    if (v2FromSeq === null || !url || typeof fetch !== "function") return Promise.resolve({ status: 0 });
    return postV2(url, v2Body(principal, events, env)).then((r) => {
      if (r.status === 200) noteReply(r.body);
      return r;
    });
  }

  const store = idbStore();
  const storage: "idb" | "memory" = store ? "idb" : "memory";
  const outbox = createPerfOutbox({ docId, send: sendV2, store, env: pageEnv() });

  if (deps.earlyEvents.length > 0) outbox.add(deps.earlyEvents);
  if (deps.earlyAcked.length > 0) outbox.ack(deps.earlyAcked);
  if (deps.initialPrincipal) void outbox.setPrincipal(deps.initialPrincipal);

  function goV2(): void {
    if (v2FromSeq !== null) return;
    v2FromSeq = deps.getDocSeq();
    onGoV2();
    void outbox.online();
  }

  function statsMeta(): Record<string, unknown> {
    const d = outbox.state().drops;
    return {
      seqHigh: deps.getDocSeq(),
      drops: deps.getLost() + d.full + d.expired + d.principal,
      rejected: counts.rejected,
      droppedPrincipal: counts.droppedPrincipal,
      ...(v2FromSeq != null ? { v2FromSeq } : {}),
      storage,
      ...observerStats(),
    };
  }

  function captureStats(now: number): void {
    if (probeFailed && v2FromSeq === null) void outbox.hidden();
    if (now - lastStatsAt < STATS_EVERY_MS) return;
    const probe = v2FromSeq === null || !deps.isCapturing();
    const principal = deps.getPrincipal();
    const url = ingestUrl();
    if (probe && (!principal || !url || typeof fetch !== "function")) return;
    lastStatsAt = now;
    const evt = emitStats(statsMeta());
    if (!probe || !evt || !principal || !url) return;
    const failProbe = () => { probeFailed = true; void outbox.hidden(); };
    postV2(url, v2Body(principal, [evt])).then((r) => {
      if (r.status !== 200) return failProbe();
      probeFailed = false;
      if (noteReply(r.body)) goV2();
    }, failProbe);
  }

  const seqOf = (e: PerfEvent) => e.meta?.seq as number;
  let unloadSentSeq = -1;

  function sendOnUnload(url: string, principal: string, events: PerfEvent[], persistOnFail: boolean): boolean {
    if (events.length === 0) return true;
    const body = v2Body(principal, events);
    const bytes = byteLen(body);
    const release = deps.reserveKeepalive(bytes);
    if (!release) return false;
    try {
      const ids = events.map(eventId);
      postV2(url, body, true).then((r) => {
        release();
        if (r.status === 200 && noteReply(r.body)) outbox.ack(ids);
        else if (persistOnFail) void outbox.hidden();
      }, () => {
        release();
        if (persistOnFail) void outbox.hidden();
      });
      unloadSentSeq = Math.max(unloadSentSeq, ...events.map(seqOf));
      return true;
    } catch {
      release();
      return false;
    }
  }

  function unloadSend(lead: [number, number] | null, persistOnFail = false): boolean {
    const s = outbox.state();
    const url = ingestUrl();
    if (!url || s.principal === null || s.off || Date.now() < s.heldUntil) return false;
    if (typeof fetch !== "function") return false;
    const fresh = [...Object.values(s.chunks).flatMap((c) => c.events), ...s.pending]
      .filter((e) => e.meta?.docId === docId && seqOf(e) > unloadSentSeq)
      .sort((a, b) => seqOf(a) - seqOf(b));
    if (fresh.length === 0) return true;
    const first = (e: PerfEvent) => lead !== null && seqOf(e) >= lead[0] && seqOf(e) < lead[1];
    const leadEvts = fresh.filter(first);
    const rest = fresh.filter((e) => !first(e));
    let allSent = sendOnUnload(url, s.principal, leadEvts, persistOnFail);
    const room = Math.min(CHUNK_BYTES, deps.keepaliveFree()) - 1024;
    const packs = packChunks(rest.reverse(), eventBytes, CHUNK_EVENTS, room);
    const [newest] = packs;
    if (newest) {
      if (!sendOnUnload(url, s.principal, newest.reverse(), persistOnFail)) allSent = false;
      if (packs.length > 1) allSent = false;
    } else if (rest.length > 0) {
      allSent = false;
    }
    return allSent;
  }

  function retry(herd: boolean): void {
    if (v2FromSeq === null) return;
    const wait = Math.max(0, outbox.state().retryAt - Date.now());
    if (!herd && wait === 0) void outbox.visible();
    else setTimeout(() => void outbox.online(), jitterMs(Math.random(), wait));
  }

  return {
    v2Active: () => v2FromSeq !== null,
    add: (evt) => outbox.add([evt]),
    ack: (ids) => outbox.ack(ids),
    setPrincipal: (p) => { void outbox.setPrincipal(p); },
    captureOn: () => outbox.captureOn(),
    captureOff: () => { void outbox.captureOff(); },
    online: () => { void outbox.online(); },
    flush: () => { void outbox.flush(); },
    hidden: () => { void outbox.hidden(); },
    unloadSend,
    retry,
    captureStats,
    pendingCount: () => outbox.state().pending.length,
  };
}
