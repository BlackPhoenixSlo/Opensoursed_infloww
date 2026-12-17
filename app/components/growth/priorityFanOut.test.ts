import { describe, expect, it, vi } from "vitest";

import type { FanList } from "@/components/audience/fanLists";
import type { FanOutResult } from "@/components/compose/fanOut";
import { RelayError } from "@/lib/relay";
import { priorityFanOutRound, type PriorityFanOutDeps } from "./priorityFanOut";
import { initPriorityMass, priorityMassReducer, type PriorityMassAction } from "./priorityMassForm";

const lists = (exclude: number, fans = 100): FanList[] => [
  { id: "fans", name: "Fans", usersCount: fans }, { id: "following", name: "Following", usersCount: 10 },
  { id: exclude, name: "MASSDMEXCLUDE", usersCount: 1 },
] as FanList[];

function form(results: FanOutResult[] | null = null, unsure: Record<string, number> = {}) {
  const actions: PriorityMassAction[] = [
    { type: "setText", text: " hi " },
    ...Object.entries(unsure).map(([id, at]): PriorityMassAction => ({ type: "unsure", id, at })),
    ...(results ? [{ type: "results", v: results } as const] : []),
  ];
  return actions.reduce(priorityMassReducer, initPriorityMass(null, { allModels: true }));
}

function deps(over: Partial<PriorityFanOutDeps> = {}) {
  const log: string[] = [];
  const d: PriorityFanOutDeps = {
    runs: vi.fn(async (aid: string) => { log.push(`runs ${aid}`); return []; }),
    lists: vi.fn(async (aid: string) => lists(aid === "c1" ? 601 : 602)),
    post: vi.fn(async (aid: string) => { log.push(`post ${aid}`); }),
    confirm: vi.fn(async (m: string) => { log.push(`confirm ${m}`); return true; }),
    dispatch: vi.fn(),
    ...over,
  };
  return { d, log, posted: () => (d.post as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0]) };
}

describe("priorityFanOutRound", () => {
  it("first round: one confirm with the total, then one POST per Creator with its own exclude", async () => {
    const { d, log } = deps();
    const round = await priorityFanOutRound(form(), ["c1", "c2"], d);
    expect(log).toEqual(["confirm Send a priority message from 2 Creators to about 220 fans?", "post c1", "post c2"]);
    expect(d.post).toHaveBeenCalledWith("c2", expect.objectContaining({ text: "hi", excluded_user_lists: ["602"] }));
    expect(round).toEqual([{ accountId: "c1", ok: true }, { accountId: "c2", ok: true }]);
    expect(d.dispatch).toHaveBeenCalledWith({ type: "results", v: round });
    expect(d.dispatch).toHaveBeenLastCalledWith({ type: "idle" });
  });

  it("cancel: null, zero POSTs, back to idle", async () => {
    const { d } = deps({ confirm: vi.fn(async () => false) });
    expect(await priorityFanOutRound(form(), ["c1"], d)).toBeNull();
    expect(d.post).not.toHaveBeenCalled();
    expect(d.dispatch).toHaveBeenLastCalledWith({ type: "idle" });
  });

  it("a retry never POSTs a Creator that took the run", async () => {
    const { d, posted } = deps();
    await priorityFanOutRound(form([{ accountId: "c1", ok: true }, { accountId: "c2", ok: false }]), ["c1", "c2"], d);
    expect(posted()).toEqual(["c2"]);
  });

  it.each<[string, PriorityFanOutDeps["runs"], string[], FanOutResult]>([
    ["the run landed: ok, not resent", async () => [{ text: "hi", created_at: new Date().toISOString() }], [],
      { accountId: "c2", ok: true }],
    ["the runs can't be read: failed, not resent", async () => { throw new Error("502"); }, [],
      { accountId: "c2", ok: false, error: "502" }],
    ["no run: resent", async () => [], ["c2"], { accountId: "c2", ok: true }],
  ])("a lost answer is reconciled before the confirm: %s", async (_, runs, want, result) => {
    const { d, log, posted } = deps({ runs: vi.fn(async (aid: string) => { log.push(`runs ${aid}`); return runs(aid); }) });
    const round = await priorityFanOutRound(form([{ accountId: "c2", ok: false }], { c2: Date.now() }), ["c2"], d);
    expect(log[0]).toBe("runs c2");
    expect(posted()).toEqual(want);
    expect(round).toEqual([result]);
  });

  it("a Creator with no maybe-sent mark is not reconciled", async () => {
    const { d } = deps();
    await priorityFanOutRound(form([{ accountId: "c2", ok: false }]), ["c2"], d);
    expect(d.runs).not.toHaveBeenCalled();
  });

  it.each<[string, Error, boolean]>([
    ["network error marks it maybe-sent", new TypeError("Failed to fetch"), true],
    ["a clean 4xx does not", new RelayError(422, null, "no"), false],
  ])("%s", async (_, err, marked) => {
    const { d } = deps({ post: vi.fn(async () => { throw err; }) });
    const round = await priorityFanOutRound(form(), ["c1"], d);
    expect(round).toEqual([{ accountId: "c1", ok: false, error: err.message }]);
    expect(vi.mocked(d.dispatch).mock.calls.some(([a]) => a.type === "unsure")).toBe(marked);
  });

  it("a Creator whose lists fail is a failed result with no POST, left out of the total", async () => {
    const { d, posted } = deps({ lists: vi.fn(async (aid: string) => aid === "c2" ? Promise.reject(new Error("x")) : lists(601)) });
    const round = await priorityFanOutRound(form(), ["c1", "c2"], d);
    expect(d.confirm).toHaveBeenCalledWith("Send a priority message from 1 Creator to about 110 fans?");
    expect(posted()).toEqual(["c1"]);
    expect(round?.[1]).toEqual({ accountId: "c2", ok: false, error: "Couldn't load the Creator's lists" });
  });
});
