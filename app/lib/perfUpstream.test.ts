import { afterEach, describe, expect, it, vi } from "vitest";

import { perfDelivered, perfError, perfLogSubscribe, perfOpId, type PerfEvent } from "@/lib/perfLog";
import { chatUpKey, foldUpstream, noteUpstream, parseServerTiming, takeUpstream } from "@/lib/perfUpstream";
import { chatOpenStart, resetVisibleWaitForTests } from "@/hooks/useVisibleWait";
import { request } from "@/lib/relay";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("parseServerTiming", () => {
  it.each([
    ["relay header", "up;dur=812, upn;dur=2, lane;dur=40, sign;dur=5", { upMs: 812, upCalls: 2, laneMs: 40, signMs: 5 }],
    ["cache hit", "up;dur=0, upn;dur=0, lane;dur=0, sign;dur=0", { upMs: 0, upCalls: 0, laneMs: 0, signMs: 0 }],
    ["order and spaces free", "upn;dur=1,up;dur=9", { upMs: 9, upCalls: 1, laneMs: 0, signMs: 0 }],
    ["foreign entries ignored", "cdn;dur=3, up;dur=7, upn;dur=1, app;desc=\"x\"", { upMs: 7, upCalls: 1, laneMs: 0, signMs: 0 }],
    ["missing header", null, null],
    ["no upn", "up;dur=7", null],
    ["non-numeric", "up;dur=abc, upn;dur=1", null],
    ["negative", "up;dur=-5, upn;dur=1", null],
  ])("%s", (_name, header, want) => {
    expect(parseServerTiming(header)).toEqual(want);
  });
});

describe("fan-out across one op", () => {
  const a = { upMs: 300, upCalls: 1, laneMs: 10, signMs: 0, rid: "aaaaaaaaaa" };
  const b = { upMs: 900, upCalls: 2, laneMs: 5, signMs: 7, rid: "bbbbbbbbbb" };
  const zero = { upMs: 0, upCalls: 0, laneMs: 0, signMs: 0 };
  it.each([
    ["max ms, sum calls, slowest rid", a, b, { upMs: 900, upCalls: 3, laneMs: 10, signMs: 7, rid: "bbbbbbbbbb" }],
    ["order does not matter", b, a, { upMs: 900, upCalls: 3, laneMs: 10, signMs: 7, rid: "bbbbbbbbbb" }],
    ["first answer keeps its rid over a cache hit", a, { ...zero, rid: "cccccccccc" }, { ...a, rid: "aaaaaaaaaa" }],
  ])("%s", (_name, x, y, want) => {
    expect(foldUpstream(x, y)).toEqual(want);
  });

  it("every response for the op folds in; take clears it", () => {
    noteUpstream(["op:1"], "up;dur=200, upn;dur=1, lane;dur=0, sign;dur=0", "aaaaaaaaaa");
    noteUpstream(["op:1"], "up;dur=700, upn;dur=1, lane;dur=3, sign;dur=0", "bbbbbbbbbb");
    noteUpstream(["op:1"], "up;dur=0, upn;dur=0, lane;dur=0, sign;dur=0", "cccccccccc");
    expect(takeUpstream("op:1")).toEqual({ upMs: 700, upCalls: 2, laneMs: 3, signMs: 0, rid: "bbbbbbbbbb" });
    expect(takeUpstream("op:1")).toEqual(zero);
  });
});

describe("relay request carries Server-Timing onto the perf event", () => {
  const events: PerfEvent[] = [];
  const stop = perfLogSubscribe((e) => { events.push(e); });
  afterEach(() => { events.length = 0; });

  function answer(timing: string, rid: string) {
    return new Response("{}", {
      status: 200, headers: { "content-type": "application/json", "server-timing": timing, "x-request-id": rid },
    });
  }

  it("a multi-account chat.list stores max(upMs) and sum(upCalls) with the slowest rid", async () => {
    const replies = [answer("up;dur=450, upn;dur=1, lane;dur=0, sign;dur=0", "a1a1a1a1a1"),
      answer("up;dur=1200, upn;dur=2, lane;dur=30, sign;dur=4", "b2b2b2b2b2")];
    vi.stubGlobal("fetch", vi.fn(async () => replies.shift()!));
    const op = perfOpId("chat.list");
    await Promise.all(["1", "2"].map((accountId) => request("/api/of/v2/chats?limit=25", undefined, { accountId, up: [op] })));
    perfDelivered(op, "chat.list", { count: 3 });
    expect(events.at(-1)?.meta).toMatchObject({ upMs: 1200, upCalls: 3, laneMs: 30, signMs: 4, rid: "b2b2b2b2b2", count: 3 });
  });

  it("an answer from the client cache, with no request, stores upCalls=0", () => {
    const op = perfOpId("chat.messages");
    perfDelivered(op, "chat.messages", { count: 20 });
    const meta = events.at(-1)?.meta;
    expect(meta).toMatchObject({ upMs: 0, upCalls: 0, laneMs: 0, signMs: 0, count: 20 });
    expect(meta).not.toHaveProperty("rid");
  });

  it("an error still says where the time went", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{\"detail\":\"x\"}", {
      status: 502, headers: { "content-type": "application/json", "server-timing": "up;dur=3100, upn;dur=1", "x-request-id": "c3c3c3c3c3" },
    })));
    const op = perfOpId("chat.messages");
    await request("/api/of/v2/chats/7/messages", undefined, { accountId: "1", up: [op] }).catch(() => {});
    perfError(op, "chat.messages", {});
    expect(events.at(-1)?.meta).toMatchObject({ upMs: 3100, upCalls: 1, rid: "c3c3c3c3c3" });
  });

  it("a chat.open cut short by the next click keeps its own chat's upstream", () => {
    resetVisibleWaitForTests();
    chatOpenStart("1", 11);
    noteUpstream([chatUpKey("1", 11)], "up;dur=2400, upn;dur=1", "d4d4d4d4d4");
    noteUpstream([chatUpKey("2", 22)], "up;dur=9, upn;dur=1", "e5e5e5e5e5");
    chatOpenStart("2", 22);
    const ended = events.filter((e) => e.kind === "chat.open" && e.phase === "error");
    expect(ended.at(-1)?.meta).toMatchObject({ upMs: 2400, upCalls: 1, rid: "d4d4d4d4d4" });
    expect(takeUpstream(chatUpKey("2", 22))).toEqual({ upMs: 0, upCalls: 0, laneMs: 0, signMs: 0 });
    resetVisibleWaitForTests();
  });

  it("other kinds are untouched", () => {
    perfDelivered(perfOpId("vault.lists"), "vault.lists", { count: 1 });
    expect(Object.keys(events.at(-1)?.meta ?? {})).not.toContain("upMs");
    stop();
  });
});
