import { describe, expect, it, vi } from "vitest";

import type { ChatExportRow, ChatThreadPage } from "@/hooks/useStats";
import type { FanId } from "@/lib/fanId";
import { RelayError } from "@/lib/relay";

import { gatherThreads, MAX_POLL_ERRORS, SKIP_REASON, type ExportDeps } from "./chatExportPull";

const row = (fan: number, complete = true, over: Partial<ChatExportRow> = {}): ChatExportRow => ({
  fan_id: fan, name: null, username: null, first_at: null, last_at: null, chat_cents: 0, unverified_cents: 0,
  lifetime_cents: 0, cut_at: null, made_cents: 0, msgs: 0, history_complete: complete, ai_sold: false, currency: "USD",
  pull: null, pull_result: null, ...over,
});
const page = (ids: number[], next: string | null, complete = true): ChatThreadPage => ({
  messages: ids.map((id) => ({ id, dir: "in", body: "", at: "", price_cents: 0, bought: false, tip: false, unsent: false,
    mass: false, ai: null, n_media: 0 })),
  next, history_complete: complete, currency: "USD",
});
type Poll = { rows: ChatExportRow[]; gone: FanId[] } | Error;
const deps = (polls: Poll[], over: Partial<ExportDeps> = {}) => {
  const log: string[] = [];
  const d: ExportDeps = {
    start: vi.fn(async (ids: FanId[]) => { log.push(`start ${ids.join(",")}`); }),
    rows: vi.fn(async () => {
      const p = polls.length > 1 ? polls.shift()! : polls[0];
      if (p instanceof Error) throw p;
      return p;
    }),
    page: async (r, after) => { log.push(`page ${r.fan_id} ${after}`); return page([Number(r.fan_id)], null); },
    wait: async () => { log.push("wait"); },
    pulling: (settled, current) => log.push(`pulling ${settled} ${current}`),
    step: (done) => log.push(`step ${done}`),
    ...over,
  };
  return { d, log };
};
const picks = (...rows: ChatExportRow[]) => rows.map((r, i) => ({ rank: i + 1, row: r }));

describe("gatherThreads", () => {
  it("complete picks are read straight from the stored chat, no pull and no polling", async () => {
    const { d, log } = deps([]);
    const out = await gatherThreads(picks(row(1), row(2)), {
      ...d, page: async (r, after) => {
        log.push(`page ${r.fan_id} ${after}`);
        return r.fan_id === 1 && !after ? page([1, 2], "c1") : page([3], null);
      },
    });
    expect(log).toEqual(["step 0", "page 1 null", "page 1 c1", "step 1", "page 2 null"]);
    expect(d.start).not.toHaveBeenCalled();
    expect(out.threads.map((t) => [t.rank, t.messages.map((m) => m.id)])).toEqual([[1, [1, 2, 3]], [2, [3]]]);
    expect(out.skipped).toEqual([]);
  });

  it("starts one server pull for the incomplete picks and polls until none is pulling, then reads the fresh rows", async () => {
    const { d, log } = deps([
      { rows: [row(1), row(2, false, { pull: "running", name: "Mia" }), row(3, false, { pull: "queued" })], gone: [] },
      { rows: [row(1), row(2, true, { pull_result: "complete" }), row(3, false, { pull: "running", name: "Kay" })], gone: [] },
      { rows: [row(1), row(2, true, { pull_result: "complete", made_cents: 4200 }), row(3, false, { pull_result: "stalled" })],
        gone: [] },
    ]);
    const out = await gatherThreads(picks(row(1), row(2, false), row(3, false)), d);
    expect(log.slice(0, 6)).toEqual(["start 2,3", "pulling 0 Mia", "wait", "pulling 1 Kay", "wait", "pulling 2 "]);
    expect(d.rows).toHaveBeenCalledTimes(3);
    expect(out.threads.map((t) => t.rank)).toEqual([1, 2, 3]);
    expect(out.threads[1].row.made_cents).toBe(4200);
    expect(out.skipped).toEqual([]);
  });

  it("skips gone, rate-limited and failed pulls and unreadable chats, names why, and keeps going", async () => {
    const { d } = deps([{
      rows: [row(2, false, { pull_result: "rate_limited" }), row(3, false, { pull_result: "error" }), row(4)],
      gone: [1],
    }], {
      page: async (r) => {
        if (r.fan_id === 4) throw new RelayError(500, "boom", "relay 500");
        return page([Number(r.fan_id)], null);
      },
    });
    const out = await gatherThreads(picks(row(1, false), row(2, false), row(3, false), row(4), row(5)), d);
    expect(out.threads.map((t) => t.rank)).toEqual([5]);
    expect(out.skipped.map((s) => [s.rank, s.reason])).toEqual([
      [1, SKIP_REASON.gone], [2, SKIP_REASON.rate_limited], [3, SKIP_REASON.error], [4, SKIP_REASON.read],
    ]);
  });

  it("a failed start skips only the chats that needed a pull", async () => {
    const { d } = deps([], { start: async () => { throw new RelayError(503, "down", "down"); } });
    const out = await gatherThreads(picks(row(1, false), row(2)), d);
    expect(d.rows).not.toHaveBeenCalled();
    expect(out.threads.map((t) => t.rank)).toEqual([2]);
    expect(out.skipped.map((s) => [s.rank, s.reason])).toEqual([[1, SKIP_REASON.error]]);
  });

  it("rides out a failed poll, gives up after enough in a row", async () => {
    const blip = deps([new Error("blip"), { rows: [row(1, true, { pull_result: "complete" })], gone: [] }]);
    const ok = await gatherThreads(picks(row(1, false)), blip.d);
    expect([blip.d.rows, ok.threads.length]).toEqual([expect.anything(), 1]);
    expect(blip.d.rows).toHaveBeenCalledTimes(2);

    const dead = deps([new Error("down")]);
    const out = await gatherThreads(picks(row(1, false), row(2)), dead.d);
    expect(dead.d.rows).toHaveBeenCalledTimes(MAX_POLL_ERRORS);
    expect(out.threads.map((t) => t.rank)).toEqual([2]);
    expect(out.skipped.map((s) => s.reason)).toEqual([SKIP_REASON.error]);
  });
});
