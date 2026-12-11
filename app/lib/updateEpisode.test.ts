import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_DRAFT, sendBlocked, sendBlockedReason, type SendCtx } from "../components/chat/composerDraft";
import { perfMeta } from "./perfKinds";
import { memoryStore, type OutboxStore } from "./perfOutbox";
import {
  type Carry, carryOf, episodeInit, episodeReduce, type EpisodeAction, type EpisodeCtx, type EpisodeRow, type EpisodeState,
  nextSettleIn, SETTLE_MS, type Snap, snapOf,
} from "./updateEpisode";

const SENTINEL = "zq-sentinel-draft-7781";
const ids = [11, 12];
const CHAT = "mp:draft:a1:42";
const OTHER_CHAT = "mp:draft:a1:43";
const step2 = { scriptId: "s1", scriptStep: 2 };
const typed = snapOf({ text: SENTINEL, ids, price: 9.99, script: step2 }, CHAT, null);
const cleared = snapOf({ text: "" }, CHAT, null);
const other = snapOf({ text: "something else", ids, price: 9.99, script: step2 }, CHAT, null);

type Step = [EpisodeAction, number, Snap];
const noSaved = (chat: string) => snapOf({ text: "" }, chat, null);
const run = (steps: Step[], from: EpisodeState = episodeInit(), saved: EpisodeCtx["saved"] = noSaved) => {
  const rows: EpisodeRow[] = [];
  const state = steps.reduce((s, [a, fg, snap]) => {
    const next = episodeReduce(s, a, { fg, snap, saved });
    rows.push(...next.out);
    return next;
  }, from);
  return { state, rows };
};
const on = (fg: number, snap: Snap = typed): Step => [{ type: "updating", on: true, accountId: "a1" }, fg, snap];
const off = (fg: number, snap: Snap = typed): Step => [{ type: "updating", on: false, accountId: "a1" }, fg, snap];
const settle = (fg: number, snap: Snap = typed): Step => [{ type: "settle" }, fg, snap];
const sent = carryOf({ text: SENTINEL, ids, price: 9.99, script: step2 });
const refused = (fg: number, extra: Partial<Extract<EpisodeAction, { type: "refused" }>> = {}, snap: Snap = cleared): Step =>
  [{ type: "refused", what: "send", reason: "updating", accountId: "a1", chat: CHAT, held: sent, ...extra }, fg, snap];
const accepted = (fg: number, carry?: Carry, snap: Snap = cleared, chat = CHAT): Step =>
  [{ type: "accepted", chat, sent: carry }, fg, snap];
const recovery = (rows: EpisodeRow[]) => rows.filter((r) => r.kind === "update.recovery").map((r) => r.meta);
const kept = (rows: EpisodeRow[]) => recovery(rows).map((m) => "draftKept" in m && [m.draftKept, m.attachKept, m.scriptPlaceKept]);

describe("episodeReduce: kept booleans", () => {
  it.each<[string, Step[], unknown[]]>([
    ["draft unchanged across episode → kept", [on(0), off(5_000), settle(5_000 + SETTLE_MS)], [[true, true, true]]],
    ["draft lost across episode → not kept", [on(0), off(5_000), settle(5_000 + SETTLE_MS, cleared)], [[false, false, false]]],
    ["draft edited across episode → draft not kept, attach + script kept",
      [on(0), off(5_000), settle(5_000 + SETTLE_MS, other)], [[false, true, true]]],
    ["refused send retried and confirmed → kept", [on(0), refused(1_000), accepted(9_000, sent), off(9_001, cleared),
      settle(9_001 + SETTLE_MS, cleared)], [[true, true, true]]],
    ["refused send never confirmed but the same draft + PPV are back in the composer → kept",
      [on(0), refused(1_000), off(5_000, typed), settle(5_000 + SETTLE_MS, typed)], [[true, true, true]]],
    ["price refusal, then a confirmed send of the same text at a new price → draft + step kept, attach not",
      [on(0), refused(1_000, { reason: "price", held: undefined }, typed),
        accepted(3_000, carryOf({ text: SENTINEL, ids, price: 5, script: step2 })), off(3_500, cleared),
        settle(3_500 + SETTLE_MS, cleared)], [[true, false, true]]],
    ["free previews changed → attach not kept",
      [on(0, snapOf({ text: SENTINEL, ids, price: 9.99, previews: [11] }, CHAT, null)), off(1_000),
        settle(1_000 + SETTLE_MS, snapOf({ text: SENTINEL, ids, price: 9.99, previews: [12] }, CHAT, null))],
      [[true, false, true]]],
    ["script ended with no step loaded (cursor cleared) → script place not kept",
      [on(0, snapOf({ text: SENTINEL }, CHAT, { scriptId: "s1", step: 2 })), off(1_000),
        settle(1_000 + SETTLE_MS, snapOf({ text: SENTINEL }, CHAT, null))], [[true, true, false]]],
    ["refused send never confirmed → lost", [on(0), refused(1_000), off(9_000, cleared), settle(9_000 + SETTLE_MS, cleared)],
      [[false, false, false]]],
    ["refused script step not confirmed, cursor moved onto it → script place kept",
      [on(0), refused(1_000), off(9_000, cleared),
        settle(9_000 + SETTLE_MS, snapOf({ text: "" }, CHAT, { scriptId: "s1", step: 2 }))], [[false, false, true]]],
    ["another send confirmed, refused one not → lost",
      [on(0), refused(1_000), off(8_000, cleared), accepted(9_000, carryOf({ text: "x" }))],
      [[false, false, false]]],
  ])("%s", (_name, actions, want) => {
    expect(kept(run(actions).rows)).toEqual(want);
  });
});

describe("episodeReduce: chat switched during the episode", () => {
  const elsewhere = snapOf({ text: "" }, OTHER_CHAT, null);
  it.each<[string, (chat: string) => Snap, unknown[]]>([
    ["start chat's saved draft still there → draft kept; unsaved attach + script place gone",
      (chat) => snapOf({ text: chat === CHAT ? SENTINEL : "" }, chat, null), [[true, false, false]]],
    ["start chat's saved draft gone → not kept", noSaved, [[false, false, false]]],
  ])("%s", (_name, saved, want) => {
    const { rows } = run([on(0), off(5_000, elsewhere), settle(5_000 + SETTLE_MS, elsewhere)], episodeInit(), saved);
    expect(kept(rows)).toEqual(want);
  });

  it("same chat at the end → live composer compared, saved draft ignored", () => {
    const { rows } = run([on(0), off(5_000), settle(5_000 + SETTLE_MS)], episodeInit(), noSaved);
    expect(kept(rows)).toEqual([[true, true, true]]);
  });

  it("accepted send in another chat neither confirms nor ends the blocked episode", () => {
    const { rows } = run([on(0), refused(1_000), off(2_000, cleared), accepted(3_000, sent, elsewhere, OTHER_CHAT),
      settle(2_000 + SETTLE_MS, cleared)]);
    expect(rows.map((r) => [r.kind, r.meta])).toEqual([
      ["wait.send.blocked", { accountId: "a1", fgMs: 1_000, reason: "updating" }],
      ["update.recovery", { accountId: "a1", blockedMs: 1_000, sendsRefused: 1, draftKept: false, attachKept: false,
        scriptPlaceKept: false }],
    ]);
  });

  it("refusal while another chat's composer is mounted snapshots the originating chat", () => {
    const b = snapOf({ text: "b text", ids, price: 9.99 }, OTHER_CHAT, { scriptId: "s9", step: 1 });
    const { rows } = run([on(0, b), refused(1_000, { held: carryOf({ text: SENTINEL }) }, b), off(2_000, cleared),
      settle(2_000 + SETTLE_MS, cleared)]);
    expect(kept(rows)).toEqual([[false, true, true]]);
  });

  it("chat key stays in memory: never in a row", () => {
    const { rows } = run([on(0), refused(1_000), off(2_000, elsewhere), settle(2_000 + SETTLE_MS, elsewhere)]);
    expect(JSON.stringify(rows)).not.toContain("mp:draft");
  });
});

describe("episodeReduce: blocked rows and blockedMs", () => {
  it("refused send during updating → wait.send.blocked reason=updating, blockedMs = first refused → first accepted", () => {
    const { rows, state } = run([on(0), refused(1_000), refused(2_500, { held: carryOf({ text: "x" }) }),
      accepted(7_000, sent), off(7_001, cleared), settle(7_001 + SETTLE_MS, cleared)]);
    expect(rows.map((r) => [r.kind, perfMeta(r.kind, r.meta)])).toEqual([
      ["wait.send.blocked", { accountId: "a1", fgMs: 6_000, reason: "updating" }],
      ["wait.send.blocked", { accountId: "a1", fgMs: 4_500, reason: "updating" }],
      ["update.recovery", { accountId: "a1", blockedMs: 6_000, sendsRefused: 2, draftKept: true, attachKept: true, scriptPlaceKept: true }],
    ]);
    expect(state.ep).toBeNull();
  });

  it("refusal with no episode open starts one; ends on first accepted once the relay is back", () => {
    const { rows } = run([refused(1_000), accepted(4_000, sent)]);
    expect(recovery(rows)).toEqual([
      { accountId: "a1", blockedMs: 3_000, sendsRefused: 1, draftKept: true, attachKept: true, scriptPlaceKept: true },
    ]);
  });

  it("composer refusal (upload/price/paid_empty) outside an update stores nothing", () => {
    expect(run([refused(0, { reason: "price", held: undefined }, typed)]).rows).toEqual([]);
  });

  it("composer refusal during an update → reason kept, counted, draft still in composer → kept", () => {
    const { rows } = run([on(0), refused(1_000, { reason: "paid_empty", held: undefined }, typed), off(3_000),
      accepted(3_500, undefined, typed)]);
    expect(rows.map((r) => [r.kind, r.meta])).toEqual([
      ["wait.send.blocked", { accountId: "a1", fgMs: 2_500, reason: "paid_empty" }],
      ["update.recovery", { accountId: "a1", blockedMs: 2_500, sendsRefused: 1, draftKept: true, attachKept: true, scriptPlaceKept: true }],
    ]);
  });

  it("no refusal → blockedMs 0, sendsRefused 0", () => {
    expect(recovery(run([on(0), off(2_000), settle(2_000 + SETTLE_MS)]).rows)).toEqual([
      { accountId: "a1", blockedMs: 0, sendsRefused: 0, draftKept: true, attachKept: true, scriptPlaceKept: true },
    ]);
  });

  it("an unanswered block runs until the relay is back, not to the settle deadline", () => {
    expect(recovery(run([on(0), refused(1_000), off(4_000), settle(4_000 + SETTLE_MS)]).rows)[0]).toMatchObject(
      { blockedMs: 3_000, sendsRefused: 1 },
    );
  });

  it("composer refusal after updating cleared → not counted, no blocked time", () => {
    const { rows } = run([on(0), off(10_000), refused(11_000, { reason: "price", held: undefined }, typed),
      settle(10_000 + SETTLE_MS)]);
    expect(rows.map((r) => [r.kind, r.meta])).toEqual([
      ["update.recovery", { accountId: "a1", blockedMs: 0, sendsRefused: 0, draftKept: true, attachKept: true, scriptPlaceKept: true }],
    ]);
  });

  it("flush (Reload) mid-update stores the pending blocked rows; recovery across the reload stays unknown", () => {
    const { rows, state } = run([on(0), refused(1_000), [{ type: "flush" }, 4_000, cleared]]);
    expect(rows.map((r) => [r.kind, r.meta])).toEqual([["wait.send.blocked", { accountId: "a1", fgMs: 3_000, reason: "updating" }]]);
    expect(state.ep).toBeNull();
  });

  it("flush (Reload) after the update ended → blocked rows + recovery, measured to the relay coming back", () => {
    const { rows, state } = run([on(0), refused(1_000), off(4_000, cleared), [{ type: "flush" }, 9_000, cleared]]);
    expect(rows.map((r) => [r.kind, r.meta])).toEqual([
      ["wait.send.blocked", { accountId: "a1", fgMs: 3_000, reason: "updating" }],
      ["update.recovery", { accountId: "a1", blockedMs: 3_000, sendsRefused: 1, draftKept: false, attachKept: false,
        scriptPlaceKept: false }],
    ]);
    expect(state.ep).toBeNull();
  });

  it("relay flapping back to updating inside the settle window stays one episode", () => {
    const { rows } = run([on(0), off(1_000), on(2_000), settle(1_000 + SETTLE_MS), off(5_000), settle(5_000 + SETTLE_MS)]);
    expect(recovery(rows)).toHaveLength(1);
  });
});

describe("episodeReduce: script steps", () => {
  it("local script step (place changes in composer, nothing refused) → no wait.script.blocked", () => {
    const step3 = snapOf({ text: SENTINEL, ids, price: 9.99, script: { scriptId: "s1", scriptStep: 3 } }, CHAT, null);
    const { rows } = run([on(0), settle(1_000, step3), off(2_000, step3), settle(2_000 + SETTLE_MS, step3)]);
    expect(rows.map((r) => r.kind)).toEqual(["update.recovery"]);
    expect(kept(rows)).toEqual([[true, true, false]]);
  });

  it("relay script step refused → one wait.script.blocked row", () => {
    const { rows } = run([on(0), refused(1_000, { what: "step" }), accepted(3_000, sent)]);
    expect(rows.filter((r) => r.kind === "wait.script.blocked").map((r) => perfMeta(r.kind, r.meta))).toEqual([
      { accountId: "a1", fgMs: 2_000 },
    ]);
  });
});

describe("settle timer", () => {
  it("counts down only while the relay is back", () => {
    expect(nextSettleIn(run([on(0)]).state, 100)).toBeNull();
    expect(nextSettleIn(run([on(0), off(1_000)]).state, 11_000)).toBe(SETTLE_MS - 10_000);
    expect(nextSettleIn(episodeInit(), 0)).toBeNull();
  });
});

describe("no draft text leaves the reducer", () => {
  it("sentinel draft text is in no snapshot, state or row", () => {
    const { rows, state } = run([on(0), refused(1_000), accepted(2_000, sent), off(3_000)]);
    const all = JSON.stringify({ rows, state, typed, sent });
    expect(all).not.toContain(SENTINEL);
    expect(all).not.toContain("9.99");
    for (const r of rows) for (const v of Object.values(r.meta)) expect(["string", "number", "boolean"]).toContain(typeof v);
  });
});

describe("sendBlocked", () => {
  const ctx: SendCtx = { text: "hi", chatCanSend: true, uploading: false, uploadFailed: false, now: 0 };
  const later = new Date(60_000).toISOString();
  it.each<[string, Partial<typeof EMPTY_DRAFT>, Partial<SendCtx>, string | null]>([
    ["failed upload", {}, { uploadFailed: true }, "upload"],
    ["scheduling while uploading", { scheduleOpen: true, scheduleAt: later }, { uploading: true }, "upload"],
    ["price under the minimum", { price: "0.5" }, {}, "price"],
    ["paid with nothing locked", { price: "10" }, {}, "paid_empty"],
    ["sendable", {}, {}, null],
  ])("%s → %s, note matches sendBlockedReason", (_name, d, c, want) => {
    const draft = { ...EMPTY_DRAFT, ...d };
    const block = sendBlocked(draft, { ...ctx, ...c });
    expect(block?.kind ?? null).toBe(want);
    expect(block?.note ?? null).toBe(sendBlockedReason(draft, { ...ctx, ...c }));
  });
});

describe("reload mid-episode reaches the unload send", () => {
  type Ev = { kind: string; seq: number };
  type Body = { docId: string; events: Ev[] };
  const T0 = 1_767_225_600_000;
  const ROWS = ["update.recovery", "wait.send.blocked"];
  let store: OutboxStore;
  let down: boolean;
  let quota: number;
  let visibility: DocumentVisibilityState;
  let stored: Body[];
  let unload: { body: Body; referrerPolicy?: ReferrerPolicy }[];

  const reply = (status: number, body: unknown) => Promise.resolve({ ok: status === 200, status, headers: new Headers(), json: async () => body });
  function fakeFetch(url: string, init?: RequestInit) {
    if (url.startsWith("/livez")) return down ? Promise.reject(new TypeError("Failed to fetch")) : reply(200, {});
    const raw = String(init?.body);
    const body = JSON.parse(raw) as Body;
    if (init?.keepalive) {
      if (new TextEncoder().encode(raw).length > quota) return Promise.reject(new TypeError("keepalive quota"));
      unload.push({ body, referrerPolicy: init.referrerPolicy });
    }
    if (down) return reply(502, undefined);
    stored.push(body);
    return reply(200, { ok: true, v: 2, accepted: body.events.length, dup: 0, rejected: 0, unscoped: 0, capture: true });
  }

  beforeEach(() => {
    vi.useFakeTimers({ now: T0 });
    vi.stubGlobal("fetch", vi.fn(fakeFetch));
    store = memoryStore();
    down = false;
    quota = 65_536;
    visibility = "visible";
    stored = [];
    unload = [];
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
    sessionStorage.clear();
    vi.spyOn(Math, "random").mockReturnValue(0.99);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.doUnmock("./perfOutbox");
    Reflect.deleteProperty(document, "visibilityState");
  });

  const run = (ms: number) => vi.advanceTimersByTimeAsync(ms);

  async function boot() {
    vi.resetModules();
    vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => store }));
    const perf = await import("./perfLog");
    const { setPerfIdentity } = await import("./perfIdentity");
    const relay = await import("./relayUpdating");
    const hook = await import("../hooks/useUpdateEpisode");
    const { renderHook } = await import("@testing-library/react");
    const docId = perf.perfSnapshot()[0].meta?.docId as string;
    setPerfIdentity("chatter", "7");
    await run(2_000);
    await vi.dynamicImportSettled();
    await run(8_000);
    const view = renderHook(() => hook.useUpdateEpisode("a1", 42, () => ({ text: "" })));
    const outage = async (events: number, s: number) => {
      down = true;
      relay.relayUnreachable();
      await run(1_000);
      hook.episodeComposerRefused("updating", "a1", 42);
      for (let i = 0; i < s; i++) {
        const n = Math.floor(events / s) + (i < events % s ? 1 : 0);
        for (let j = 0; j < n; j++) perf.perfLog(perf.perfOpId("chat.list"), "chat.list", "requested");
        await run(1_000);
      }
    };
    const back = async () => {
      down = false;
      await run(5_000);
      expect(relay.relayUpdating()).toBe(false);
    };
    const done = () => {
      view.unmount();
      relay.resetRelayUpdating();
      const t = Date.now();
      vi.clearAllTimers();
      vi.setSystemTime(t);
    };
    return { docId, outage, back, done };
  }

  function reload(wasVisible: boolean) {
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: false }));
    if (!wasVisible) return;
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
  }

  const bySeq = (bodies: Body[], docId: string) => {
    const out = new Map<number, string>();
    for (const b of bodies) if (b.docId === docId) for (const e of b.events) out.set(e.seq, e.kind);
    return out;
  };
  const rows = (bodies: Body[], docId: string) => [...bySeq(bodies, docId).values()].filter((k) => ROWS.includes(k)).sort();
  const unloaded = () => unload.map((u) => u.body);

  async function adopt() {
    await boot();
    await run(70_000);
  }

  it("relay back after an outage that backed ingest off, reload before settle → recovery + open wait once, no referrer", async () => {
    const a = await boot();
    await a.outage(400, 20);
    await a.back();
    expect(rows(stored, a.docId)).toEqual([]);
    reload(true);
    expect(rows(unloaded(), a.docId)).toEqual(ROWS);
    expect(unload.every((u) => u.referrerPolicy === "no-referrer")).toBe(true);
    a.done();
    await adopt();
    expect(rows(stored, a.docId)).toEqual(ROWS);
  });

  it("199 queued events → both episode rows reach the unload send first, in their own payload", async () => {
    const a = await boot();
    await a.outage(199, 4);
    await a.back();
    reload(true);
    expect(unload[0]?.body.events.map((e) => e.kind).sort()).toEqual(ROWS);
    expect(rows(unloaded(), a.docId)).toEqual(ROWS);
    a.done();
  });

  it.each([["backlog over quota", 4_096, ROWS], ["every unload send refused", 0, []]])(
    "%s → refused events stay in the outbox and are stored once after adoption",
    async (_name, q, sentAtUnload) => {
      const a = await boot();
      await a.outage(199, 4);
      await a.back();
      quota = q;
      reload(true);
      expect(rows(unloaded(), a.docId)).toEqual(sentAtUnload);
      a.done();
      await adopt();
      const all = bySeq(stored, a.docId);
      expect(rows(stored, a.docId)).toEqual(ROWS);
      expect([...all.values()].filter((k) => k === "chat.list")).toHaveLength(199);
    },
  );

  it("still updating when a hidden tab closes (pagehide only) → the open wait, no recovery", async () => {
    const a = await boot();
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await a.outage(60, 3);
    reload(false);
    expect(rows(unloaded(), a.docId)).toEqual(["wait.send.blocked"]);
    a.done();
  });
});
