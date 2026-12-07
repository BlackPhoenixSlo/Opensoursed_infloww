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
type Poll = ChatExportRow[] | Error;
const deps = (polls: Poll[], over: Partial<ExportDeps> = {}) => {
  const log: string[] = [];
  const d: ExportDeps = {
    start: vi.fn(async (ids: FanId[]) => { log.push(`start ${ids.join(",")}`); }),
    statuses: vi.fn(async () => {
      const p = polls.length > 1 ? polls.shift()! : polls[0];
      if (p instanceof Error) throw p;
      return { statuses: p };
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
    }, { need: [] });
    expect(log).toEqual(["step 0", "page 1 null", "page 1 c1", "step 1", "page 2 null"]);
    expect(d.start).not.toHaveBeenCalled();
    expect(out.threads.map((t) => [t.rank, t.messages.map((m) => m.id)])).toEqual([[1, [1, 2, 3]], [2, [3]]]);
    expect(out.skipped).toEqual([]);
  });

  it("starts one server pull for the incomplete picks and polls until none is pulling, then reads the fresh rows", async () => {
    const { d, log } = deps([
      [row(1), row(2, false, { pull: "running", name: "Mia" }), row(3, false, { pull: "queued" })],
      [row(1), row(2, true, { pull_result: "complete" }), row(3, false, { pull: "running", name: "Kay" })],
      [row(1), row(2, true, { pull_result: "complete", made_cents: 4200 }), row(3, false, { pull_result: "stalled" })],
    ]);
    const out = await gatherThreads(picks(row(1), row(2, false, { name: "Mia" }), row(3, false, { name: "Kay" })), d, { need: [2, 3] });
    expect(log.slice(0, 6)).toEqual(["start 2,3", "pulling 0 Mia", "wait", "pulling 1 Kay", "wait", "pulling 2 "]);
    expect(d.statuses).toHaveBeenCalledTimes(3);
    expect(out.threads.map((t) => t.rank)).toEqual([1, 2, 3]);
    expect(out.threads[1].row).toMatchObject({ made_cents: 0, msgs: 1 });
    expect(out.skipped).toEqual([]);
  });

  it("skips gone, rate-limited and failed pulls and unreadable chats, names why, and keeps going", async () => {
    const { d } = deps([[
      row(1, false, { pull_result: "gone" }),
      row(2, false, { pull_result: "rate_limited" }),
      row(3, false, { pull_result: "error" }),
      row(4),
    ]], {
      page: async (r) => {
        if (r.fan_id === 4) throw new RelayError(500, "boom", "relay 500");
        return page([Number(r.fan_id)], null);
      },
    });
    const out = await gatherThreads(picks(row(1, false), row(2, false), row(3, false), row(4), row(5)), d, { need: [1, 2, 3] });
    expect(out.threads.map((t) => t.rank)).toEqual([5]);
    expect(out.skipped.map((s) => [s.rank, s.reason])).toEqual([
      [1, SKIP_REASON.gone], [2, SKIP_REASON.rate_limited], [3, SKIP_REASON.error], [4, SKIP_REASON.read],
    ]);
  });

  it.each([
    [409, "queue full, try again later"], [404, "not found"], [503, SKIP_REASON.error],
  ])("a %s start skips only chats that needed a pull and explains why", async (status, reason) => {
    const { d } = deps([], { start: async () => { throw new RelayError(status, "down", "down"); } });
    const out = await gatherThreads(picks(row(1, false), row(2)), d, { need: [1] });
    expect(d.statuses).not.toHaveBeenCalled();
    expect(out.threads.map((t) => t.rank)).toEqual([2]);
    expect(out.skipped.map((s) => [s.rank, s.reason])).toEqual([[1, reason]]);
  });

  it("rides out a failed poll, gives up after enough in a row", async () => {
    const blip = deps([new Error("blip"), [row(1, true, { pull_result: "complete" })]]);
    const ok = await gatherThreads(picks(row(1, false)), blip.d, { need: [1] });
    expect([blip.d.statuses, ok.threads.length]).toEqual([expect.anything(), 1]);
    expect(blip.d.statuses).toHaveBeenCalledTimes(2);

    const dead = deps([new Error("down")]);
    const out = await gatherThreads(picks(row(1, false), row(2)), dead.d, { need: [1] });
    expect(dead.d.statuses).toHaveBeenCalledTimes(MAX_POLL_ERRORS);
    expect(out.threads.map((t) => t.rank)).toEqual([2]);
    expect(out.skipped.map((s) => s.reason)).toEqual([SKIP_REASON.error]);
  });

  it.each([
    ["missing after running", [[row(1, false, { pull: "running" })], []], SKIP_REASON.missing],
    ["lost after restart", [[row(1, false)]], SKIP_REASON.lost],
    ["expired session", [[row(1, false, { pull_result: "session_expired" })]], SKIP_REASON.session_expired],
    ["empty upstream", [[row(1, false, { pull_result: "empty" })]], SKIP_REASON.empty],
  ] satisfies [string, Poll[], string][])("skips %s with its own reason", async (_, polls, reason) => {
    const { d } = deps(polls);
    const out = await gatherThreads(picks(row(1, false)), d, { need: [1] });
    expect(out.threads).toEqual([]);
    expect(out.skipped.map((chat) => chat.reason)).toEqual([reason]);
  });

  it("times out even when a poll hangs", async () => {
    const { d } = deps([], { statuses: () => new Promise(() => {}) });
    const out = await gatherThreads(picks(row(1, false)), d, { need: [1], timeoutMs: 1 });
    expect(out.skipped.map((chat) => chat.reason)).toEqual(["still pulling — export again later"]);
  });

  it("cancels the run while a poll is in flight", async () => {
    const controller = new AbortController();
    const { d } = deps([], {
      statuses: () => new Promise(() => { queueMicrotask(() => controller.abort()); }),
      page: vi.fn(),
    });
    await expect(gatherThreads(picks(row(1, false)), d, { need: [1], signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
    expect(d.page).not.toHaveBeenCalled();
  });

  it("does not export an empty stored transcript", async () => {
    const { d } = deps([], { page: async () => page([], null) });
    const out = await gatherThreads(picks(row(1)), d, { need: [] });
    expect(out.threads).toEqual([]);
    expect(out.skipped.map((chat) => chat.reason)).toEqual([SKIP_REASON.empty]);
  });

});
