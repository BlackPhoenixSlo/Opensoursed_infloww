import { flushLoadedChatDrafts as flushChatDrafts } from "@/lib/chatDraftFlush";
import { dispatchDeployNotice, liveBuild, type LiveBuild } from "@/lib/deployNotice";
import { onUserInput } from "@/lib/idle";
import { reloadFor } from "@/lib/reloadCause";
import { relayWriteIdleMs } from "@/lib/relay";
import { sendStash } from "@/lib/sendStash";

export type { LiveBuild };

export const STALE_CHECK_MS = 10 * 60_000;
export const STALE_RELOAD_GAP_MS = 60 * 60_000;
export const STALE_FETCH_GAP_MS = 60_000;
export const STALE_WRITE_IDLE_MS = 60_000;
export const STALE_INPUT_IDLE_MS = 5 * 60_000;
const RELOADED_KEY = "chatterly:stale-reloaded";
const LIVE_KEY = "chatterly:live-build";
const AUTO_RELOAD_ROUTE = /^\/(messages-pro(\/.*)?|group)?$/;
const MIN_BUILD_MS = Date.UTC(2020, 0, 1);
const MAX_BUILD_AHEAD_MS = 7 * 86_400_000;
const MAX_IDS = 20;

export interface StaleReloads { ids: readonly string[]; at: number | null }

export interface StaleInput {
  mine: string | undefined;
  live: string | null;
  enabled: boolean;
  hidden: boolean;
  held: boolean;
  dialog: boolean;
  reloaded: StaleReloads;
  now: number;
  route: boolean;
  writeIdleMs: number;
  stash: boolean;
  draftExtras: boolean;
  inputIdleMs: number;
}

export type StaleVerdict = "none" | "banner" | "reload";

function nextConfigBuildIdTime(id: string, now: number): number | null {
  if (!/^[0-9a-z]+$/.test(id)) return null;
  const t = parseInt(id, 36);
  return t >= MIN_BUILD_MS && t <= now + MAX_BUILD_AHEAD_MS ? t : null;
}

export function staleVerdict(s: StaleInput): StaleVerdict {
  if (!s.mine || !s.live) return "none";
  const mineAt = nextConfigBuildIdTime(s.mine, s.now);
  const liveAt = nextConfigBuildIdTime(s.live, s.now);
  if (mineAt === null || liveAt === null || liveAt <= mineAt) return "none";
  const idle = s.route && s.writeIdleMs >= STALE_WRITE_IDLE_MS && !s.stash && !s.draftExtras &&
    s.inputIdleMs >= STALE_INPUT_IDLE_MS && s.hidden && !s.held && !s.dialog;
  if (!s.enabled || !idle || s.reloaded.ids.includes(s.live)) return "banner";
  if (s.reloaded.at !== null && s.now - s.reloaded.at < STALE_RELOAD_GAP_MS) return "banner";
  return "reload";
}

function guardCounter() {
  let n = 0;
  return {
    hold(): () => void {
      n += 1;
      let done = false;
      return () => {
        if (done) return;
        done = true;
        n -= 1;
      };
    },
    active: () => n > 0,
  };
}

const sends = guardCounter();
const drafts = guardCounter();
export const holdStaleReload = sends.hold;
export const holdDraftExtras = drafts.hold;
export const reloadHeld = () => sends.active() || drafts.active() || sendStash.size() > 0;
if (typeof window !== "undefined") {
  const w = window as Window & { __oiReloadHeld?: () => boolean; __oiFlushDrafts?: () => void };
  w.__oiReloadHeld = reloadHeld;
  w.__oiFlushDrafts = flushChatDrafts;
}

export function staleGuards(now = Date.now(), checkDialog = true) {
  return {
    route: AUTO_RELOAD_ROUTE.test(location.pathname),
    writeIdleMs: relayWriteIdleMs(now),
    stash: sendStash.size() > 0,
    draftExtras: drafts.active(),
    held: sends.active(),
    dialog: checkDialog ? openDialog() : false,
  };
}

function openDialog(): boolean {
  return [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')]
    .some((el) => !el.closest("[data-idle-overlay]"));
}

function readReloads(): StaleReloads {
  try {
    const v = JSON.parse(sessionStorage.getItem(RELOADED_KEY) ?? "null") as Partial<StaleReloads> | null;
    const ids = Array.isArray(v?.ids) ? v.ids.filter((x): x is string => typeof x === "string") : [];
    return { ids, at: typeof v?.at === "number" ? v.at : null };
  } catch {
    return { ids: [], at: null };
  }
}

function noteReload(prev: StaleReloads, ids: string[], at: number): boolean {
  const value = JSON.stringify({ ids: [...prev.ids.filter((x) => !ids.includes(x)), ...ids].slice(-MAX_IDS), at });
  try {
    sessionStorage.setItem(RELOADED_KEY, value);
    return sessionStorage.getItem(RELOADED_KEY) === value;
  } catch {
    return false;
  }
}

function readStamp(now: number): { build: LiveBuild; at: number } | null {
  try {
    const v = JSON.parse(localStorage.getItem(LIVE_KEY) ?? "null") as { id?: unknown; staleReload?: unknown; at?: unknown } | null;
    if (typeof v?.id !== "string" || typeof v.staleReload !== "boolean" || typeof v.at !== "number") return null;
    return v.at <= now && now - v.at < STALE_FETCH_GAP_MS ? { build: { id: v.id, staleReload: v.staleReload }, at: v.at } : null;
  } catch {
    return null;
  }
}

function writeStamp(build: LiveBuild, at: number) {
  try {
    localStorage.setItem(LIVE_KEY, JSON.stringify({ ...build, at }));
  } catch {
    return;
  }
}

export interface StaleWatchDeps {
  live?: () => Promise<LiveBuild | null>;
  reload?: () => void;
  random?: () => number;
  mine?: string;
}

export function watchStaleBuild(deps: StaleWatchDeps = {}): () => void {
  const live = deps.live ?? (() => liveBuild());
  const mine = deps.mine ?? process.env.NEXT_PUBLIC_BUILD_ID;
  const random = deps.random ?? Math.random;
  let stopped = false;
  let busy = false;
  let shownFor: string | null = null;
  let flagged: LiveBuild | null = null;
  let askedAt = -Infinity;
  let lastAnswer: LiveBuild | null = null;
  let lastInput = Date.now();
  let timer: ReturnType<typeof setTimeout> | undefined;

  const ask = async (now: number): Promise<LiveBuild | null> => {
    askedAt = now;
    lastAnswer = await live();
    if (lastAnswer) writeStamp(lastAnswer, now);
    return lastAnswer;
  };

  const latest = async (now: number): Promise<{ build: LiveBuild | null; fresh: boolean }> => {
    if (flagged) return { build: flagged, fresh: false };
    if (now - askedAt >= STALE_FETCH_GAP_MS || !lastAnswer) {
      const shared = readStamp(now);
      if (shared) {
        askedAt = shared.at;
        lastAnswer = shared.build;
      }
    }
    if (now - askedAt < STALE_FETCH_GAP_MS) return { build: lastAnswer, fresh: false };
    return { build: await ask(now), fresh: true };
  };

  const judge = (build: LiveBuild, reloaded: StaleReloads, now: number) => {
    if (!mine || build.id === mine) return "none";
    const hidden = document.visibilityState === "hidden";
    return staleVerdict({
      mine, live: build.id, enabled: build.staleReload, hidden,
      reloaded, now, inputIdleMs: now - lastInput, ...staleGuards(now, hidden),
    });
  };

  const check = async () => {
    if (busy) return;
    busy = true;
    try {
      const first = await latest(Date.now());
      let build = first.build;
      if (stopped || !build || build.id === mine) return;
      let now = Date.now();
      const reloaded = readReloads();
      let verdict = judge(build, reloaded, now);
      if (verdict === "reload" && !first.fresh) {
        build = await ask(now);
        if (stopped || !build) return;
        now = Date.now();
        verdict = judge(build, reloaded, now);
      }
      flagged = verdict === "none" ? null : build;
      if (verdict === "reload" && noteReload(reloaded, mine ? [mine, build.id] : [build.id], now)) {
        flushChatDrafts();
        reloadFor("stale_build", deps.reload);
      } else if (verdict !== "none" && build.id !== shownFor) {
        shownFor = build.id;
        dispatchDeployNotice({ type: "stale", now });
      }
    } finally {
      busy = false;
    }
  };
  const schedule = (ms: number) => {
    timer = setTimeout(() => { void check().finally(() => { if (!stopped) schedule(STALE_CHECK_MS * (0.8 + 0.4 * random())); }); }, ms);
  };
  const onVisible = () => { if (document.visibilityState === "visible") void check(); };
  document.addEventListener("visibilitychange", onVisible);
  const stopInput = onUserInput(() => { lastInput = Date.now(); });
  schedule(STALE_CHECK_MS * random());
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", onVisible);
    stopInput();
  };
}
