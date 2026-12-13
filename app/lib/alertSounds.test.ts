import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { SALE_SOUND_FRESH_MS } from "./alertFresh";
import { ALERT_LOCK_MAX_HOLD_MS, ALERT_SOUNDS, ALERT_SOUND_IDS, closeAlertChannel, isAlertSoundId, playAlertOnce, playAlertSound } from "./alertSounds";

const started: { type: string; freq: number; at: number }[] = [];

class FakeParam {
  value = 0;
  setValueAtTime(v: number) { this.value = v; }
  exponentialRampToValueAtTime() {}
}
class FakeAudioContext {
  static last: FakeAudioContext | null = null;
  static blocked = false;
  state = "running";
  currentTime = 0;
  destination = {};
  onResume: () => Promise<void> = () => { this.state = "running"; return Promise.resolve(); };
  constructor() {
    FakeAudioContext.last = this;
    if (FakeAudioContext.blocked) {
      this.state = "suspended";
      this.onResume = () => new Promise<void>(() => {});
    }
  }
  resume() { return this.onResume(); }
  createGain() { return { gain: new FakeParam(), connect() {} }; }
  createOscillator() {
    const osc = {
      type: "sine",
      frequency: new FakeParam(),
      connect() {},
      start() { started.push({ type: osc.type, freq: osc.frequency.value, at: Date.now() }); },
      stop() {},
    };
    return osc;
  }
}

beforeAll(() => {
  vi.stubGlobal("AudioContext", FakeAudioContext);
});

describe("alert sounds", () => {
  it("has 12 presets with unique ids, each with at least one note", () => {
    expect(ALERT_SOUNDS).toHaveLength(12);
    expect(ALERT_SOUNDS.map((s) => s.id)).toEqual([...ALERT_SOUND_IDS]);
    for (const s of ALERT_SOUNDS) expect(s.notes.length).toBeGreaterThan(0);
  });

  it("validates ids", () => {
    expect(isAlertSoundId("s12")).toBe(true);
    expect(isAlertSoundId("s13")).toBe(false);
    expect(isAlertSoundId(3)).toBe(false);
  });

  it("plays a preset as one oscillator per note", () => {
    started.length = 0;
    expect(playAlertSound("s4")).toBe(true);
    expect(started.map((o) => o.freq)).toEqual([660, 1320, 1980]);
  });

  it("a suspended context plays after resume, but drops a sound whose resume settles late", async () => {
    playAlertSound("s2");
    const ac = FakeAudioContext.last!;
    started.length = 0;

    ac.state = "suspended";
    playAlertSound("s2");
    expect(started).toHaveLength(0);
    await Promise.resolve();
    expect(started).toHaveLength(1);

    vi.useFakeTimers();
    try {
      started.length = 0;
      ac.state = "suspended";
      let release!: () => void;
      ac.onResume = () => new Promise<void>((r) => { release = () => { ac.state = "running"; r(); }; });
      playAlertSound("s2");
      vi.advanceTimersByTime(5_000);
      release();
      await Promise.resolve();
      await Promise.resolve();
      expect(started).toHaveLength(0);
    } finally {
      vi.useRealTimers();
      ac.state = "running";
    }
  });

  it("playAlertOnce: one window per key holds the lock, the others stay quiet", async () => {
    const held = new Set<string>();
    const locks = {
      request: async (name: string, _opts: unknown, cb: (lock: unknown) => Promise<void>) => {
        if (held.has(name)) return cb(null);
        held.add(name);
        void cb({ name });
      },
    };
    Object.defineProperty(navigator, "locks", { value: locks, configurable: true });
    try {
      started.length = 0;
      playAlertOnce("m1", "s2");
      playAlertOnce("m1", "s2");
      await Promise.resolve();
      expect(started).toHaveLength(1);
    } finally {
      closeAlertChannel();
      delete (navigator as { locks?: unknown }).locks;
    }
  });
});

describe("playAlertOnce across windows", () => {
  type Tab = typeof import("./alertSounds");
  const held = new Set<string>();
  const waiting = new Map<string, (() => void)[]>();
  let beforeGrant: (() => void) | null = null;
  const locks = {
    request: async (name: string, opts: { ifAvailable?: boolean }, cb: (lock: unknown) => Promise<void>) => {
      while (held.has(name)) {
        if (opts.ifAvailable) return cb(null);
        await new Promise<void>((r) => waiting.set(name, [...(waiting.get(name) ?? []), r]));
      }
      held.add(name);
      beforeGrant?.();
      beforeGrant = null;
      try {
        await cb({ name });
      } finally {
        held.delete(name);
        const next = waiting.get(name)?.shift();
        next?.();
      }
    },
  };

  const openedTabs: Tab[] = [];
  async function openTab(blocked: boolean): Promise<Tab> {
    vi.resetModules();
    const tab = await import("./alertSounds");
    openedTabs.push(tab);
    FakeAudioContext.blocked = blocked;
    tab.playAlertSound("s2");
    FakeAudioContext.blocked = false;
    return tab;
  }

  beforeEach(() => {
    held.clear();
    waiting.clear();
    beforeGrant = null;
    Object.defineProperty(navigator, "locks", { value: locks, configurable: true });
    vi.useFakeTimers();
    started.length = 0;
  });
  afterEach(() => {
    while (openedTabs.length) openedTabs.pop()!.closeAlertChannel();
    vi.useRealTimers();
    delete (navigator as { locks?: unknown }).locks;
  });

  it("a window that cannot play leaves the turn to one that can", async () => {
    const a = await openTab(true);
    const b = await openTab(false);
    started.length = 0;
    a.playAlertOnce("m1", "s2");
    await vi.advanceTimersByTimeAsync(0);
    b.playAlertOnce("m1", "s2");
    await vi.advanceTimersByTimeAsync(20_000);
    expect(started).toHaveLength(1);
  });

  it("no window can play: nothing plays and no window holds the lock", async () => {
    const a = await openTab(true);
    const b = await openTab(true);
    a.playAlertOnce("m1", "s2");
    b.playAlertOnce("m1", "s2");
    await vi.advanceTimersByTimeAsync(1_500);
    expect(started).toHaveLength(0);
    expect(held.size).toBe(0);
  });

  it("two sales 500 ms apart both sound, the second after the gap", async () => {
    const a = await openTab(false);
    started.length = 0;
    a.playAlertOnce("m1", "s2");
    await vi.advanceTimersByTimeAsync(500);
    a.playAlertOnce("m2", "s2");
    await vi.advanceTimersByTimeAsync(0);
    expect(started).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(499);
    expect(started).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(started).toHaveLength(2);
  });

  it("a burst is capped at 4 sounds, each at least 1 s after the one before", async () => {
    const a = await openTab(false);
    started.length = 0;
    const t0 = Date.now();
    for (let i = 0; i < 8; i++) a.playAlertOnce(`m${i}`, "s2");
    await vi.advanceTimersByTimeAsync(20_000);
    expect(started.map((s) => s.at - t0)).toEqual([0, 1_000, 2_000, 3_000]);
  });

  it("a resume() that settles late in a throttled window never earns the turn", async () => {
    const a = await openTab(true);
    const ac = FakeAudioContext.last!;
    let settle!: () => void;
    ac.onResume = () => new Promise<void>((r) => { settle = () => { ac.state = "running"; r(); }; });
    a.playAlertOnce("m1", "s2");
    vi.setSystemTime(Date.now() + 30_000);
    settle();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(held.size).toBe(0);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(started).toHaveLength(0);
  });

  it("a sale's turn lasts as long as the sale can ring: a window 30 s late stays quiet", async () => {
    const a = await openTab(false);
    const b = await openTab(false);
    started.length = 0;
    a.playAlertOnce("m1", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(30_000);
    b.playAlertOnce("m1", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(SALE_SOUND_FRESH_MS);
    expect(started).toHaveLength(1);
  });

  it("the same reminder key 11 s later plays again", async () => {
    const a = await openTab(false);
    started.length = 0;
    a.playAlertOnce("r1", "s2");
    await vi.advanceTimersByTimeAsync(11_000);
    a.playAlertOnce("r1", "s2");
    await vi.advanceTimersByTimeAsync(0);
    expect(started).toHaveLength(2);
  });

  it("a winner whose audio suspends before its turn lets go at once and an able window plays", async () => {
    const a = await openTab(false);
    const ac = FakeAudioContext.last!;
    const b = await openTab(false);
    started.length = 0;
    beforeGrant = () => { ac.state = "suspended"; };
    a.playAlertOnce("m1", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(0);
    expect(held.size).toBe(0);
    b.playAlertOnce("m1", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(0);
    expect(started).toHaveLength(1);
  });

  it("one sale, two windows that can play: one sound", async () => {
    const a = await openTab(false);
    const b = await openTab(false);
    started.length = 0;
    a.playAlertOnce("m1", "s2");
    b.playAlertOnce("m1", "s2");
    await vi.advanceTimersByTimeAsync(20_000);
    expect(started).toHaveLength(1);
  });

  it("releases the Web Lock within ALERT_LOCK_MAX_HOLD_MS while keeping BroadcastChannel dedupe for full SALE_SOUND_FRESH_MS", async () => {
    const a = await openTab(false);
    const b = await openTab(false);
    started.length = 0;
    a.playAlertOnce("sale-lock-bound", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(0);
    expect(started).toHaveLength(1);
    expect(held.size).toBe(1);

    await vi.advanceTimersByTimeAsync(ALERT_LOCK_MAX_HOLD_MS + 50);
    expect(held.size).toBe(0);

    b.playAlertOnce("sale-lock-bound", "s2", SALE_SOUND_FRESH_MS);
    await vi.advanceTimersByTimeAsync(0);
    expect(started).toHaveLength(1);
  });
});
