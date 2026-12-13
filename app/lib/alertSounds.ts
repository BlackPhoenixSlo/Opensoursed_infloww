"use client";

import { registerIdentityReset } from "./identityReset";


export const ALERT_SOUND_IDS = [
  "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12",
] as const;
export type AlertSoundId = (typeof ALERT_SOUND_IDS)[number];

interface Note {
  f: number;
  t: number;
  d: number;
  wave?: OscillatorType;
  to?: number;
  g?: number;
}

export interface AlertSound {
  id: AlertSoundId;
  label: string;
  notes: Note[];
}

export const ALERT_SOUNDS: AlertSound[] = [
  { id: "s1", label: "Chime", notes: [{ f: 880, t: 0, d: 0.3 }, { f: 1318.5, t: 0.12, d: 0.45 }] },
  { id: "s2", label: "Ding", notes: [{ f: 1568, t: 0, d: 0.6 }] },
  { id: "s3", label: "Pop", notes: [{ f: 600, to: 1200, t: 0, d: 0.08, wave: "triangle" }] },
  {
    id: "s4", label: "Bell",
    notes: [{ f: 660, t: 0, d: 0.9, g: 0.6 }, { f: 1320, t: 0, d: 0.6, g: 0.25 }, { f: 1980, t: 0, d: 0.3, g: 0.12 }],
  },
  {
    id: "s5", label: "Marimba",
    notes: [
      { f: 523.25, t: 0, d: 0.25, wave: "triangle" },
      { f: 659.25, t: 0.1, d: 0.25, wave: "triangle" },
      { f: 783.99, t: 0.2, d: 0.35, wave: "triangle" },
    ],
  },
  { id: "s6", label: "Glass", notes: [{ f: 2093, t: 0, d: 0.5, g: 0.5 }, { f: 2637, t: 0.08, d: 0.5, g: 0.5 }] },
  { id: "s7", label: "Bubble", notes: [{ f: 400, to: 900, t: 0, d: 0.12 }, { f: 500, to: 1100, t: 0.14, d: 0.12 }] },
  {
    id: "s8", label: "Alert",
    notes: [{ f: 880, t: 0, d: 0.12, wave: "square", g: 0.3 }, { f: 880, t: 0.18, d: 0.12, wave: "square", g: 0.3 }],
  },
  { id: "s9", label: "Pluck", notes: [{ f: 392, t: 0, d: 0.25, wave: "sawtooth", g: 0.3 }] },
  {
    id: "s10", label: "Rise",
    notes: [
      { f: 523.25, t: 0, d: 0.12, wave: "triangle" },
      { f: 659.25, t: 0.1, d: 0.12, wave: "triangle" },
      { f: 783.99, t: 0.2, d: 0.12, wave: "triangle" },
      { f: 1046.5, t: 0.3, d: 0.3, wave: "triangle" },
    ],
  },
  {
    id: "s11", label: "Triple",
    notes: [{ f: 1046.5, t: 0, d: 0.1 }, { f: 1046.5, t: 0.15, d: 0.1 }, { f: 1046.5, t: 0.3, d: 0.1 }],
  },
  { id: "s12", label: "Soft", notes: [{ f: 440, t: 0, d: 0.8, g: 0.5 }, { f: 554.37, t: 0.2, d: 0.8, g: 0.4 }] },
];

export function isAlertSoundId(v: unknown): v is AlertSoundId {
  return typeof v === "string" && (ALERT_SOUND_IDS as readonly string[]).includes(v);
}

const VOLUME = 0.3;
let ctx: AudioContext | null = null;

function audioContext(): AudioContext | null {
  if (ctx) return ctx;
  if (typeof window === "undefined") return null;
  const AC = window.AudioContext
    ?? (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AC) return null;
  try {
    ctx = new AC();
  } catch {
    return null;
  }
  return ctx;
}

// A resume() settling later than this is stale: dropped so sounds queued while suspended don't all fire on the next gesture.
const RESUME_STALE_MS = 1_000;

export function playAlertSound(id: AlertSoundId): boolean {
  const ac = audioContext();
  if (!ac) return false;
  const sound = ALERT_SOUNDS.find((s) => s.id === id) ?? ALERT_SOUNDS[0];
  if (ac.state === "running") return schedule(ac, sound);
  const askedAt = Date.now();
  ac.resume().then(
    () => {
      if (ac.state === "running" && Date.now() - askedAt < RESUME_STALE_MS) schedule(ac, sound);
    },
    () => {},
  );
  return true;
}

function schedule(ac: AudioContext, sound: AlertSound): boolean {
  try {
    const t0 = ac.currentTime + 0.02;
    for (const n of sound.notes) {
      const start = t0 + n.t;
      const end = start + n.d;
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = n.wave ?? "sine";
      osc.frequency.setValueAtTime(n.f, start);
      if (n.to) osc.frequency.exponentialRampToValueAtTime(n.to, end);
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(VOLUME * (n.g ?? 1), start + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, end);
      osc.connect(gain);
      gain.connect(ac.destination);
      osc.start(start);
      osc.stop(end + 0.05);
    }
    return true;
  } catch {
    return false;
  }
}

function running(ac: AudioContext): boolean {
  return ac.state === "running";
}

function canPlay(): Promise<boolean> {
  const ac = audioContext();
  if (!ac) return Promise.resolve(false);
  if (running(ac)) return Promise.resolve(true);
  const askedAt = Date.now();
  return new Promise((done) => {
    const timer = setTimeout(() => done(false), RESUME_STALE_MS);
    ac.resume().then(
      () => { clearTimeout(timer); done(running(ac) && Date.now() - askedAt < RESUME_STALE_MS); },
      () => { clearTimeout(timer); done(false); },
    );
  });
}

const HOLD_MS = 10_000;
export const ALERT_LOCK_MAX_HOLD_MS = 2_000;
const PLAYED_CAP = 200;
const ALERT_CHANNEL = "chatterly-alert-sound";
const GAP_MS = 1_000;
const MAX_QUEUED = 3;
let nextAt = 0;

const playedUntil = new Map<string, number>();
let alertChannel: BroadcastChannel | null = null;
let pageHideOff: (() => void) | null = null;

function prunePlayed(now: number): void {
  for (const [k, until] of playedUntil) {
    if (until <= now) playedUntil.delete(k);
  }
  while (playedUntil.size > PLAYED_CAP) {
    const old = playedUntil.keys().next().value;
    if (old === undefined) break;
    playedUntil.delete(old);
  }
}

function notePlayed(key: string, until: number, now: number): void {
  const prev = playedUntil.get(key) ?? 0;
  if (until <= prev || until <= now) return;
  playedUntil.delete(key);
  playedUntil.set(key, until);
  if (playedUntil.size > PLAYED_CAP) prunePlayed(now);
}

function alreadyPlayed(key: string, now: number): boolean {
  const until = playedUntil.get(key);
  if (until === undefined) return false;
  if (until > now) return true;
  playedUntil.delete(key);
  return false;
}

function ensureAlertChannel(): BroadcastChannel | null {
  if (alertChannel) return alertChannel;
  if (typeof BroadcastChannel !== "function") return null;
  try {
    const ch = new BroadcastChannel(ALERT_CHANNEL);
    ch.onmessage = (ev: MessageEvent) => {
      const msg = ev.data as { type?: string; key?: string; until?: number; entries?: [string, number][] } | null;
      if (!msg || typeof msg !== "object") return;
      const now = Date.now();
      if (msg.type === "played" && typeof msg.key === "string" && typeof msg.until === "number") {
        notePlayed(msg.key, msg.until, now);
      } else if (msg.type === "hello" && playedUntil.size > 0) {
        prunePlayed(now);
        if (playedUntil.size > 0) {
          try { ch.postMessage({ type: "sync", entries: [...playedUntil.entries()] }); } catch { }
        }
      } else if (msg.type === "sync" && Array.isArray(msg.entries)) {
        for (const item of msg.entries) {
          if (Array.isArray(item) && typeof item[0] === "string" && typeof item[1] === "number") {
            notePlayed(item[0], item[1], now);
          }
        }
      }
    };
    alertChannel = ch;
    try { ch.postMessage({ type: "hello" }); } catch { }
    if (typeof window !== "undefined" && !pageHideOff) {
      const onHide = () => closeAlertChannel();
      window.addEventListener("pagehide", onHide);
      pageHideOff = () => {
        window.removeEventListener("pagehide", onHide);
        pageHideOff = null;
      };
    }
  } catch {
    alertChannel = null;
  }
  return alertChannel;
}

export function closeAlertChannel(): void {
  try { alertChannel?.close(); } catch { }
  alertChannel = null;
  pageHideOff?.();
  playedUntil.clear();
}

registerIdentityReset(closeAlertChannel);
if (typeof window !== "undefined") ensureAlertChannel();

function playGapped(id: AlertSoundId): void {
  const now = Date.now();
  const at = Math.max(now, nextAt);
  if (at - now > MAX_QUEUED * GAP_MS) return;
  nextAt = at + GAP_MS;
  if (at === now) playAlertSound(id);
  else setTimeout(() => playAlertSound(id), at - now);
}

// The lock hold must outlast delivery skew between windows (a sale passes holdMs = its freshness window), or a late window rings it again.
export function playAlertOnce(key: string, id: AlertSoundId, holdMs = HOLD_MS): void {
  const now = Date.now();
  const ch = ensureAlertChannel();
  if (ch && alreadyPlayed(key, now)) return;
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (!locks?.request) {
    if (ch) {
      const until = now + holdMs;
      notePlayed(key, until, now);
      try { ch.postMessage({ type: "played", key, until }); } catch { }
    }
    playGapped(id);
    return;
  }
  const lockHoldMs = ch ? Math.min(holdMs, ALERT_LOCK_MAX_HOLD_MS) : holdMs;
  void canPlay().then((ok) => {
    if (!ok) return;
    if (ch && alreadyPlayed(key, Date.now())) return;
    return locks.request(`chatterly-alert-sound:${key}`, { ifAvailable: true }, async (lock) => {
      const ac = audioContext();
      const grantedAt = Date.now();
      if (!lock || !ac || !running(ac)) return;
      if (ch && alreadyPlayed(key, grantedAt)) return;
      if (ch) {
        const until = grantedAt + holdMs;
        notePlayed(key, until, grantedAt);
        try { ch.postMessage({ type: "played", key, until }); } catch { }
      }
      playGapped(id);
      await new Promise((r) => setTimeout(r, lockHoldMs));
    });
  }).catch(() => {});
}
