import { describe, expect, it, vi } from "vitest";

import type { ChatExportRow, ChatThreadPage, RescrapeResp } from "@/hooks/useStats";
import { RelayError } from "@/lib/relay";

import { gatherThreads, MAX_PULLS, pullFullHistory, type PullOutcome } from "./chatExportPull";

const answers = (...rs: (RescrapeResp | Error)[]) => {
  const post = vi.fn(async () => {
    const r = rs.shift();
    if (!r) throw new Error("no more answers");
    if (r instanceof Error) throw r;
    return r;
  });
  return post;
};

describe("pullFullHistory", () => {
  it.each<[string, (RescrapeResp | Error)[], PullOutcome, number]>([
    ["complete at once", [{ ok: true, status: "complete", inserted: 0 }], { kind: "complete" }, 1],
    ["polls while pending, then complete",
      [{ ok: false, status: "pending" }, { ok: false, status: "pending" }, { ok: true, status: "complete", inserted: 40 }],
      { kind: "complete" }, 3],
    ["keeps going while partial pulls add rows",
      [{ ok: false, status: "partial", inserted: 100 }, { ok: true, status: "complete", inserted: 10 }], { kind: "complete" }, 2],
    ["stops when a partial pull adds nothing",
      [{ ok: false, status: "partial", inserted: 100 }, { ok: false, status: "partial", inserted: 0 }], { kind: "stalled" }, 2],
    ["a rate limit after progress stops, it does not pull again",
      [{ ok: false, status: "partial", inserted: 100 }, { ok: false, status: "partial", inserted: 40, error: "HTTP 429" }],
      { kind: "error", reason: "rate limited, try again later" }, 2],
    ["stops on a pull error", [{ ok: false, status: "partial", error: "session expired" }],
      { kind: "error", reason: "session expired" }, 1],
    ["names a rate limit", [{ ok: false, status: "partial", error: "OF 429 Too Many Requests" }],
      { kind: "error", reason: "rate limited, try again later" }, 1],
    ["names an HTTP 429", [new RelayError(429, "slow down")], { kind: "error", reason: "rate limited, try again later" }, 1],
  ])("%s", async (_name, rs, want, calls) => {
    const post = answers(...rs);
    expect(await pullFullHistory(post)).toEqual(want);
    expect(post).toHaveBeenCalledTimes(calls);
  });

  it.each<[string, RescrapeResp]>([
    ["pending", { ok: false, status: "pending" }],
    ["partial with progress", { ok: false, status: "partial", inserted: 10 }],
  ])(`gives up after ${MAX_PULLS} calls that stay %s`, async (_n, answer) => {
    const post = vi.fn(async (): Promise<RescrapeResp> => answer);
    expect(await pullFullHistory(post)).toEqual({ kind: "stalled" });
    expect(post).toHaveBeenCalledTimes(MAX_PULLS);
  });

  it("stops calling once the page is gone", async () => {
    let alive = true;
    const post = vi.fn(async (): Promise<RescrapeResp> => { alive = false; return { ok: false, status: "pending" }; });
    expect(await pullFullHistory(post, () => alive)).toEqual({ kind: "stalled" });
    expect(post).toHaveBeenCalledTimes(1);
  });
});

const row = (fan: number, complete = true): ChatExportRow => ({
  fan_id: fan, name: null, username: null, first_at: null, last_at: null, chat_cents: 0, unverified_cents: 0,
  lifetime_cents: 0, cut_at: null, made_cents: 0, msgs: 0, history_complete: complete, ai_sold: false, currency: "USD",
});
const page = (ids: number[], next: string | null, complete = true): ChatThreadPage => ({
  messages: ids.map((id) => ({ id, dir: "in", body: "", at: "", price_cents: 0, bought: false, tip: false, unsent: false,
    mass: false, ai: null, n_media: 0 })),
  next, history_complete: complete, currency: "USD",
});

describe("gatherThreads", () => {
  it("pulls only incomplete chats, one at a time, re-reads the pulled row and walks every page", async () => {
    const order: string[] = [];
    const out = await gatherThreads([{ rank: 1, row: row(1) }, { rank: 2, row: row(2, false) }], {
      pull: async (r) => { order.push(`pull ${r.fan_id}`); return { kind: "complete" }; },
      refresh: async (r) => {
        order.push(`refresh ${r.fan_id}`);
        return { ...r, history_complete: true, cut_at: "2026-03-02T00:00:00Z", made_cents: 4200 };
      },
      page: async (r, after) => {
        order.push(`page ${r.fan_id} ${after}`);
        return r.fan_id === 1 && !after ? page([1, 2], "c1") : page([3], null);
      },
      step: (done) => order.push(`step ${done}`),
    });
    expect(order).toEqual(["step 0", "page 1 null", "page 1 c1", "step 1", "pull 2", "refresh 2", "page 2 null"]);
    expect(out.stopped).toBeNull();
    expect([out.threads[1].row.cut_at, out.threads[1].row.made_cents]).toEqual(["2026-03-02T00:00:00Z", 4200]);
    expect(out.threads.map((t) => [t.rank, t.messages.map((m) => m.id)])).toEqual([[1, [1, 2, 3]], [2, [3]]]);
  });

  it("a stalled pull still exports what is stored, marked partial", async () => {
    const out = await gatherThreads([{ rank: 1, row: row(1, false) }], {
      pull: async () => ({ kind: "stalled" }), refresh: async () => null, page: async () => page([5], null, false),
      step: () => {},
    });
    expect(out.threads[0].complete).toBe(false);
    expect(out.stopped).toBeNull();
  });

  it("stops at the first pull error or failed page and keeps the chats before it", async () => {
    const rows = [1, 2, 3].map((f) => ({ rank: f, row: row(f, f !== 2) }));
    const pulled = await gatherThreads(rows, {
      pull: async () => ({ kind: "error", reason: "rate limited, try again later" }),
      refresh: async (r) => r, page: async () => page([1], null), step: () => {},
    });
    expect([pulled.threads.map((t) => t.rank), pulled.stopped])
      .toEqual([[1], "pulling Fan 2's chat failed (rate limited, try again later)"]);
    const paged = await gatherThreads(rows, {
      pull: async () => ({ kind: "complete" }), refresh: async (r) => r,
      page: async (r) => { if (r.fan_id === 3) throw new RelayError(500, "boom", "relay 500"); return page([1], null); },
      step: () => {},
    });
    expect([paged.threads.map((t) => t.rank), paged.stopped]).toEqual([[1, 2], "relay 500"]);
  });
});
