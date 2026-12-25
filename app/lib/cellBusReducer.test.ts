import { describe, expect, it } from "vitest";

import type { CellMap } from "./cellInbox";
import {
  accountLive, allLive, blocked, cellBusReducer, downAccounts, INITIAL_CELL_BUS, liveChanges, planStreams, protoOf,
  mapLoadReducer, resyncAction, streamDiff, type CellBusAction, type CellBusState,
} from "./cellBusReducer";

const MAP: CellMap = {
  actor: "admin:1", grant_gen: 1, placement_gen: 2, cells: ["s02", "s01"], control: "c0",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s01" },
    { platform: "onlyfans", account_id: "11", cell: "s01" },
    { platform: "onlyfans", account_id: "20", cell: "s02" },
  ],
};
const run = (actions: CellBusAction[], from: CellBusState = INITIAL_CELL_BUS) => actions.reduce(cellBusReducer, from);
const plan = (proto: "ok" | "h1" | "unknown" = "ok", scope: "all" | `model:${string}` = "all"): CellBusAction =>
  ({ type: "Plan", map: MAP, scope, proto });
const live = (cell: string, v = true): CellBusAction => ({ type: "Live", cell, link: v ? "up" : "down" });
const reopening = (cell: string): CellBusAction => ({ type: "Live", cell, link: "reopening" });

describe("protoOf", () => {
  it.each([["h2", "ok"], ["h3", "ok"], ["h3-29", "ok"], ["http/1.1", "h1"], ["http/1.0", "h1"], ["", "unknown"],
    [undefined, "unknown"]] as const)("%s → %s", (hop, want) => expect(protoOf(hop)).toBe(want));
});

describe("planStreams", () => {
  it("all: control first, then each data Cell with its Creators", () => {
    expect(planStreams(MAP, "all", "ok")).toEqual([
      { cell: "c0", scope: "all", accounts: [] },
      { cell: "s01", scope: "all", accounts: ["10", "11"] },
      { cell: "s02", scope: "all", accounts: ["20"] },
    ]);
  });
  it.each([
    ["model:20", [
      { cell: "c0", scope: "all", accounts: [] },
      { cell: "s01", scope: "badges", accounts: ["10", "11"] },
      { cell: "s02", scope: "model:20", accounts: ["20"] },
    ]],
    ["model:10", [
      { cell: "c0", scope: "all", accounts: [] },
      { cell: "s01", scope: "model:10", accounts: ["10"] },
      { cell: "s02", scope: "badges", accounts: ["20"] },
    ]],
    ["model:11", [
      { cell: "c0", scope: "all", accounts: [] },
      { cell: "s01", scope: "model:11", accounts: ["11"] },
      { cell: "s02", scope: "badges", accounts: ["20"] },
    ]],
    ["model:99", [
      { cell: "c0", scope: "all", accounts: [] },
      { cell: "s01", scope: "badges", accounts: ["10", "11"] },
      { cell: "s02", scope: "badges", accounts: ["20"] },
    ]],
  ] as const)("%s: the Creator's Cell streams it, every other data Cell streams its badges", (scope, want) => {
    expect(planStreams(MAP, scope, "ok")).toEqual(want);
  });
  it("model scope: a data Cell with no Creators gets no stream", () => {
    expect(planStreams({ ...MAP, cells: ["s01", "s02", "s03"] }, "model:20", "ok").map((p) => p.cell)).toEqual(["c0", "s01", "s02"]);
  });
  it("restricted chatter: only the Cells the map names", () => {
    expect(planStreams({ ...MAP, cells: ["s02"] }, "all", "ok").map((p) => p.cell)).toEqual(["c0", "s02"]);
  });
  it("no control in the map → data Cells only", () => {
    expect(planStreams({ ...MAP, control: null }, "all", "ok").map((p) => p.cell)).toEqual(["s01", "s02"]);
  });
});

describe("s02 stale, s01 + control live", () => {
  const s = run([plan(), live("c0"), live("s01"), live("s02"), live("s02", false)]);
  it.each([["10", true], ["11", true], ["20", false], ["99", false]] as const)("account %s live=%s", (id, want) =>
    expect(accountLive(s, id)).toBe(want));
  it("head-poll plan and grey set are s02's Creators only", () => expect([...downAccounts(s)]).toEqual(["20"]));
  it("not all live", () => expect(allLive(s)).toBe(false));
  it("reports only s02's flip", () => {
    const before = run([plan(), live("c0"), live("s01"), live("s02")]);
    expect(liveChanges(before, s)).toEqual([{ cell: "s02", live: false, accounts: ["20"] }]);
  });
});

describe("s02 reopening on purpose (rescope, idle, wake)", () => {
  const up = run([plan(), live("c0"), live("s01"), live("s02")]);
  const s = cellBusReducer(up, reopening("s02"));
  it("greys nothing", () => expect([...downAccounts(s)]).toEqual([]));
  it("is not live: polling and listeners see it off until its first frame", () => {
    expect(accountLive(s, "20")).toBe(false);
    expect(allLive(s)).toBe(false);
    expect(liveChanges(up, s)).toEqual([{ cell: "s02", live: false, accounts: ["20"] }]);
  });
  it("then down: greys, with no second off report", () => {
    const down = cellBusReducer(s, live("s02", false));
    expect([...downAccounts(down)]).toEqual(["20"]);
    expect(liveChanges(s, down)).toEqual([]);
  });
  it("then up: one on report", () => {
    expect(liveChanges(s, cellBusReducer(s, live("s02")))).toEqual([{ cell: "s02", live: true, accounts: ["20"] }]);
  });
});

describe("cellBusReducer", () => {
  it("never-connected stream is not down (no grey before first open)", () => {
    expect([...downAccounts(run([plan()]))]).toEqual([]);
  });
  it("all live once every planned stream opened", () => {
    expect(allLive(run([plan(), live("c0"), live("s01"), live("s02")]))).toBe(true);
  });
  it("h1 plans no streams and blocks", () => {
    const s = run([plan("h1")]);
    expect(s.planned).toEqual([]);
    expect(blocked(s)).toBe(true);
    expect(allLive(s)).toBe(false);
  });
  it("unknown protocol still opens streams", () => {
    const s = run([plan("unknown")]);
    expect(s.planned.length).toBe(3);
    expect(blocked(s)).toBe(false);
  });
  it.each([
    ["unknown", ["all", "badges", "model:20"]],
    ["ok", ["all", "badges", "model:20"]],
    ["h1", []],
  ] as const)("model scope with %s protocol plans %j", (proto, scopes) => {
    expect(run([plan(proto, "model:20")]).planned.map((p) => p.scope)).toEqual(scopes);
  });
  it("Live for an unplanned Cell is ignored", () => {
    const s = run([plan()]);
    expect(cellBusReducer(s, live("s99"))).toBe(s);
  });
  it("same Live twice returns the same state", () => {
    const s = run([plan(), live("s01")]);
    expect(cellBusReducer(s, live("s01"))).toBe(s);
  });
  it("re-plan keeps liveness of kept Cells, drops removed ones", () => {
    const s = run([plan(), live("s01"), live("s02"), { type: "Plan", map: { ...MAP, cells: ["s02"] }, scope: "model:20", proto: "ok" }]);
    expect(s.link).toEqual({ s02: "up" });
  });
});

it("disconnects removed Creators and connects Creators placed on live control", () => {
  const before = run([plan(), live("c0"), live("s01"), live("s02")]);
  const moved = { ...MAP, accounts: MAP.accounts.map((a) => a.account_id === "10" ? { ...a, cell: "c0" } : a) };
  const next = run([{ type: "Plan", map: moved, scope: "model:10", proto: "ok" }], before);
  expect(accountLive(next, "10")).toBe(true);
  expect(liveChanges(before, next)).toContainEqual({ cell: "s02", live: false, accounts: ["20"] });
});

describe("badges streams carry no DMs", () => {
  const s = run([plan("ok", "model:20"), live("c0"), live("s01"), live("s02")]);
  it.each([["10", false], ["11", false], ["20", true]] as const)("account %s live=%s", (id, want) =>
    expect(accountLive(s, id)).toBe(want));
  it("all live counts streamed Cells only: a down badges stream leaves it up", () => {
    expect(allLive(s)).toBe(true);
    expect(allLive(cellBusReducer(s, live("s01", false)))).toBe(true);
    expect(allLive(cellBusReducer(s, live("s02", false)))).toBe(false);
  });
  it("model scope on a Creator in no Cell: control alone decides", () => {
    const only = run([plan("ok", "model:99"), live("c0")]);
    expect(allLive(only)).toBe(true);
  });
  it("a down badges stream greys nothing and reports no Creator", () => {
    const down = cellBusReducer(s, live("s01", false));
    expect([...downAccounts(down)]).toEqual([]);
    expect(liveChanges(s, down)).toEqual([]);
  });
  it("switching to s01's Creator reports s02's Creator lost and s01's gained", () => {
    const next = run([plan("ok", "model:10")], s);
    expect(liveChanges(s, next)).toEqual([
      { cell: "s02", live: false, accounts: ["20"] },
      { cell: "s01", live: true, accounts: ["10"] },
    ]);
  });
  it("closing a live badges stream reports nothing", () => {
    const next = run([{ type: "Plan", map: { ...MAP, cells: ["s02"] }, scope: "model:20", proto: "ok" }], s);
    expect(liveChanges(s, next)).toEqual([]);
  });
});

describe("streamDiff", () => {
  const all = planStreams(MAP, "all", "ok");
  it("scope all → model:20 rescopes s01 to badges and s02 to the Creator", () => {
    const d = streamDiff(all, planStreams(MAP, "model:20", "ok"));
    expect(d.open).toEqual([]);
    expect(d.close).toEqual([]);
    expect(d.rescope).toEqual([
      { cell: "s01", scope: "badges", accounts: ["10", "11"] },
      { cell: "s02", scope: "model:20", accounts: ["20"] },
    ]);
  });
  it("model:20 → model:10 rescopes only the two Cells involved", () => {
    const d = streamDiff(planStreams(MAP, "model:20", "ok"), planStreams(MAP, "model:10", "ok"));
    expect(d).toEqual({ open: [], close: [], rescope: [
      { cell: "s01", scope: "model:10", accounts: ["10"] },
      { cell: "s02", scope: "badges", accounts: ["20"] },
    ] });
  });
  it("model:10 → model:11 rescopes only their shared Cell; the badges Cell is untouched", () => {
    const d = streamDiff(planStreams(MAP, "model:10", "ok"), planStreams(MAP, "model:11", "ok"));
    expect(d).toEqual({ open: [], close: [], rescope: [{ cell: "s01", scope: "model:11", accounts: ["11"] }] });
  });
  it("same plan → nothing", () => expect(streamDiff(all, all)).toEqual({ open: [], close: [], rescope: [] }));
  it("first plan opens all", () => expect(streamDiff([], all).open.length).toBe(3));
});

describe("resyncAction", () => {
  const placed = new Set(["10", "11", "20"]);
  it.each<[string, unknown[], string[], string]>([
    ["merged inbox names both Cells, s02 resynced → splice", ["chats", "list", "10,11,20", "@t"], ["20"], "splice"],
    ["merged inbox fully in resynced Cell → invalidate", ["chats", "list", "10,11", "@t"], ["10", "11"], "invalidate"],
    ["one Creator's thread in resynced Cell", ["chat-messages", "20", "5"], ["20"], "invalidate"],
    ["fan id equal to a Creator id does not select the thread", ["messages", "10", "20"], ["20"], "skip"],
    ["other Cell's thread survives", ["chat-messages", "10", "5"], ["20"], "skip"],
    ["object key part", ["mass-messages", { accountId: "20" }], ["20"], "invalidate"],
    ["agency key on a Cell resync is kept", ["roster-counts"], ["20"], "skip"],
    ["control resync refetches agency keys", ["roster-counts"], [], "invalidate"],
    ["control resync leaves Cell data", ["chat-messages", "10", "5"], [], "skip"],
    ["unknown family falls back to invalidation", ["unknown", "10", { accountId: "20" }], ["20"], "invalidate"],
    ["numeric account in key", ["vault", 20], ["20"], "invalidate"],
    ["one account of the merged inbox", ["chats", "all", "10,20"], ["20"], "splice"],
    ["a named account nothing places", ["messages", "30", "5"], ["30"], "skip"],
  ])("%s", (_n, key, accounts, want) => expect(resyncAction(key, new Set(accounts), placed)).toBe(want));
});

it.each<[
  Parameters<typeof mapLoadReducer>[0], Parameters<typeof mapLoadReducer>[1], ReturnType<typeof mapLoadReducer>,
]>([
  [{ phase: "ready", delay: 5_000 }, { type: "start", load: 1 }, { phase: "loading", delay: 5_000, load: 1 }],
  [{ phase: "loading", delay: 5_000, load: 1 }, { type: "denied", load: 1 }, { phase: "denied" }],
  [{ phase: "loading", delay: 5_000, load: 1 }, { type: "failed", load: 1 }, { phase: "waiting", delay: 5_000 }],
  [{ phase: "waiting", delay: 5_000 }, "retry", { phase: "ready", delay: 10_000 }],
  [{ phase: "waiting", delay: 40_000 }, "retry", { phase: "ready", delay: 60_000 }],
  [{ phase: "denied" }, { type: "start", load: 2 }, { phase: "denied" }],
  [{ phase: "denied" }, "reset", { phase: "ready", delay: 5_000 }],
  [{ phase: "waiting", delay: 40_000 }, "reset", { phase: "ready", delay: 5_000 }],
  [{ phase: "loading", delay: 5_000, load: 1 }, "woke", { phase: "loading", delay: 5_000, load: 1, woke: true }],
  [{ phase: "loading", delay: 5_000, load: 1, woke: true }, { type: "failed", load: 1 }, { phase: "ready", delay: 10_000 }],
  [{ phase: "loading", delay: 5_000, load: 1, woke: true }, { type: "denied", load: 1 }, { phase: "denied" }],
  [{ phase: "loading", delay: 5_000, load: 1, woke: true }, "reset", { phase: "ready", delay: 5_000 }],
  [{ phase: "waiting", delay: 5_000 }, "woke", { phase: "ready", delay: 10_000 }],
  [{ phase: "ready", delay: 5_000 }, "woke", { phase: "ready", delay: 5_000 }],
  [{ phase: "denied" }, "woke", { phase: "denied" }],
  [{ phase: "loading", delay: 5_000, load: 2 }, { type: "denied", load: 1 }, { phase: "loading", delay: 5_000, load: 2 }],
  [{ phase: "loading", delay: 5_000, load: 2 }, { type: "failed", load: 1 }, { phase: "loading", delay: 5_000, load: 2 }],
  [{ phase: "loading", delay: 5_000, load: 2, woke: true }, { type: "failed", load: 1 }, { phase: "loading", delay: 5_000, load: 2, woke: true }],
  [{ phase: "waiting", delay: 5_000 }, { type: "failed", load: 1 }, { phase: "waiting", delay: 5_000 }],
])("map load %j + %s becomes %j", (state, action, expected) => {
  expect(mapLoadReducer(state, action)).toEqual(expected);
});

describe("resyncAction without Cells", () => {
  it.each<[string, unknown[], string]>([
    ["the named account's thread", ["messages", "30", "5"], "invalidate"],
    ["another account's thread", ["messages", "10", "5"], "skip"],
    ["merged inbox", ["chats", "all", "10,30"], "splice"],
  ])("%s", (_n, key, want) => expect(resyncAction(key, new Set(["30"]), null)).toBe(want));
});

describe("resyncAction for one stamped account", () => {
  it.each<[string, unknown[], string]>([
    ["its own profile", ["of-profile", "20"], "invalidate"],
    ["another account's profile", ["of-profile", "10"], "skip"],
    ["its own gallery", ["fan-chat-media", "20", 5], "invalidate"],
    ["another account's gallery", ["fan-chat-media", "10", 5], "skip"],
    ["named inside an object", ["unknown", { ids: ["10", "20"] }], "invalidate"],
    ["named in a joined list", ["unknown", "10,20"], "invalidate"],
    ["an agency stat", ["stats", "per-model"], "skip"],
    ["its own thread", ["chat-messages", "20", "5"], "invalidate"],
  ])("%s", (_n, key, want) =>
    expect(resyncAction(key, new Set(["20"]), new Set(["10", "20"]), false, true)).toBe(want));
});

it("retries a missing tail before invalidating a fully affected inbox", () => {
  expect(resyncAction(["chats", "all", "10"], new Set(["10"]), new Set(["10"]), true)).toBe("retryTail");
});
