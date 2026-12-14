import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const h = vi.hoisted(() => ({
  describeMedia: vi.fn(), addToOfFolder: vi.fn(), createOfFolder: vi.fn(),
  startCollect: vi.fn(), fetchCollectStatus: vi.fn(), answerCollect: vi.fn(),
}));
vi.mock("@/hooks/useVaultCache", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useVaultCache")>()),
  describeMedia: h.describeMedia,
  addToOfFolder: h.addToOfFolder,
  createOfFolder: h.createOfFolder,
  startCollect: h.startCollect,
  fetchCollectStatus: h.fetchCollectStatus,
  answerCollect: h.answerCollect,
}));

import {
  addSelectedToFolder,
  cappedCount,
  collectHasNews,
  describeOne,
  describeSelected,
  newFolderWithSelection,
  onCollect,
  onCollectAnswer,
  describeNewText,
  onDescribeAll,
  parseDescribeLimit,
  type ManageDeps,
  type Tile,
} from "./vaultManageActions";

describe("describe Max", () => {
  it.each([
    [null, 2000], ["", 0], ["  ", 0], ["0", 0], ["-4", 0], ["abc", 0], ["500", 500], ["12.9", 12],
  ] as const)("parseDescribeLimit(%j) = %s", (raw, want) => {
    expect(parseDescribeLimit(raw)).toBe(want);
  });
  it.each([[300, 0, 300], [300, 2000, 300], [5000, 2000, 2000], [0, 10, 0]])(
    "cappedCount(%s, %s) = %s", (n, limit, want) => {
      expect(cappedCount(n, limit)).toBe(want);
    });
  it("onDescribeAll posts the limit; 0 posts \"all\"", async () => {
    const start = vi.fn(async () => null);
    const base = { capReason: "", refetchPlan: vi.fn(), describeSweep: { busy: false, start }, capped: false,
      plan: undefined, promptVersion: "v2" as const };
    await onDescribeAll("new", { ...base, limit: 2000 });
    await onDescribeAll("new", { ...base, limit: 0 });
    expect(start.mock.calls).toEqual([
      [{ force: false, restage: false, prompt_version: "v2", limit: 2000 }],
      [{ force: false, restage: false, prompt_version: "v2", limit: "all" }],
    ]);
  });

  it("owner 23 Nov: the press says what it will do first; Cancel starts nothing; nothing left says so", async () => {
    const start = vi.fn(async () => null);
    const base = { capReason: "", refetchPlan: vi.fn(), describeSweep: { busy: false, start }, capped: false,
      promptVersion: "v2" as const, limit: 200 };
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
    await onDescribeAll("new", { ...base, plan: { undescribed: 13700 } });
    expect(confirm.mock.calls[0][0]).toBe(
      "Describe 200 items?\n\n13500 more stay for a later press (Max 200)." +
      "\n\nAbout $0.10 (about 0.05 cent an item, estimated; retries and fallback models can add a little).");
    expect(start).not.toHaveBeenCalled();
    await onDescribeAll("new", { ...base, plan: { undescribed: 13700 } });
    expect(start).toHaveBeenCalledTimes(1);
    await onDescribeAll("new", { ...base, plan: { undescribed: 0 } });
    expect(alert).toHaveBeenLastCalledWith("Nothing left to describe: every item in this vault already has a description.");
    expect(start).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
    alert.mockRestore();
    expect(describeNewText({ undescribed: 5 }, 0)).toBe(
      "Describe 5 items?\n\nAbout $0.00 (about 0.05 cent an item, estimated; retries and fallback models can add a little).");
    expect(describeNewText({ undescribed: 1 }, 200)).toBe(
      "Describe 1 item?\n\nAbout $0.00 (about 0.05 cent an item, estimated; retries and fallback models can add a little).");
    expect(describeNewText({ undescribed: 5, cost_per_item_cents: 1.2, cost_measured: false }, 0)).toBe(
      "Describe 5 items?\n\nAbout $0.06 (about 1.20 cent an item, estimated; retries and fallback models can add a little).");
    expect(describeNewText({ undescribed: 13162, cost_per_item_cents: 0.32,
      cap: { cap_millicents: 50000, spent_millicents: 0 } }, 2000)).toBe(
      "Describe 2000 items?\n\n11162 more stay for a later press (Max 2000)." +
      "\n\nAbout $6.40 (about 0.32 cent an item, measured on this vault; retries and fallback models can add a little).\nToday's AI budget left: $5.00 of $5.00 " +
      "(it resets at midnight UTC). It may not cover every item: the press stops when today's budget runs out.");
    expect(describeNewText({ undescribed: 41, cost_per_item_cents: 0.32,
      cap: { cap_millicents: 50000, spent_millicents: 9990 } }, 100)).toBe(
      "Describe 41 items?\n\nAbout $0.13 (about 0.32 cent an item, measured on " +
      "this vault; retries and fallback models can add a little).\nToday's AI budget left: $4.00 of $5.00 (it resets at midnight UTC).");
  });
});

function deps(selected: number[] = [1, 2]) {
  let line = "";
  const seen: string[] = [];
  const d: ManageDeps & { setPreview: (t: Tile) => void } = {
    accountId: "1000001",
    qc: new QueryClient(),
    busy: { get: () => line, set: (s) => { line = s; seen.push(s); } },
    selected: new Set(selected),
    clearSelection: vi.fn(),
    refreshAll: vi.fn(),
    capReason: "cap",
    refetchPlan: vi.fn(),
    setPreview: vi.fn(),
  };
  return { d, seen, line: () => line };
}

const tile = { id: 7, type: "photo" } as Tile;

describe("collectHasNews", () => {
  const run = (total_seen: number | null, phase: string | null, status = "running") =>
    ({ id: 1, status, phase, total_seen, upserted: total_seen, pages_done: total_seen, error: null,
       started_at: null, finished_at: null, running: status === "running" });
  it.each<[string, Parameters<typeof collectHasNews>[0], boolean]>([
    ["no run", null, false],
    ["owner, paging, nothing yet", run(0, "media"), false],
    ["owner, paging, seen some", run(100, "media"), true],
    ["chatter, paging", run(null, "media"), false],
    ["chatter, past paging (thumbs)", run(null, "thumbs"), true],
    ["chatter, warm phase", run(null, "images"), true],
    ["chatter, run ended", run(null, "media", "error"), true],
    ["chatter, done", run(null, "done", "done"), true],
  ])("%s", (_, r, want) => {
    expect(collectHasNews(r)).toBe(want);
  });
});

describe("onCollect", () => {
  const run = (total_seen: number | null, phase: string) =>
    ({ id: 1, status: "running", phase, total_seen, upserted: null, pages_done: null, error: null,
       started_at: null, finished_at: null, running: true });
  it.each<[string, ReturnType<typeof run>[], number]>([
    ["owner, news on poll 2", [run(0, "media"), run(100, "media")], 2],
    ["chatter, still paging after the window", [run(null, "media")], 4],
  ])("%s", async (_, runs, polls) => {
    vi.useFakeTimers();
    try {
      h.startCollect.mockResolvedValue(undefined);
      h.fetchCollectStatus.mockReset();
      runs.forEach((r) => h.fetchCollectStatus.mockResolvedValueOnce({ run: r }));
      h.fetchCollectStatus.mockResolvedValue({ run: runs[runs.length - 1] });
      const { d } = deps();
      const p = onCollect({ ...d, isCollecting: false });
      await vi.runAllTimersAsync();
      await p;
      expect(h.fetchCollectStatus).toHaveBeenCalledTimes(polls);
      expect(d.refreshAll).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("onCollectAnswer", () => {
  it.each<["continue" | "stop", boolean]>([["continue", true], ["stop", true], ["continue", false]])(
    "%s (endpoint ok: %s)", async (answer, ok) => {
      h.answerCollect.mockReset();
      if (ok) h.answerCollect.mockResolvedValue({ status: answer });
      else h.answerCollect.mockRejectedValue(new Error("409 collect_not_paused"));
      const qc = new QueryClient();
      const inv = vi.spyOn(qc, "invalidateQueries");
      await onCollectAnswer(answer, { accountId: "a1", qc });
      expect(h.answerCollect.mock.calls).toEqual([["a1", answer]]);
      expect(inv).toHaveBeenCalledWith({ queryKey: ["vault-cache-summary", "a1"] });
    });
});

function heldDescribe() {
  const release: (() => void)[] = [];
  h.describeMedia.mockImplementation(
    (_a: string, id: number) =>
      new Promise((r) => release.push(() => r({ media_id: id, ok: true, status: "described" }))),
  );
  return () => release.splice(0).forEach((f) => f());
}

beforeEach(() => {
  h.describeMedia.mockReset();
  h.addToOfFolder.mockReset().mockResolvedValue({});
  h.createOfFolder.mockReset().mockResolvedValue({});
});

describe("a describe while busy fires nothing", () => {
  type Fire = (d: ReturnType<typeof deps>["d"]) => Promise<void>[];
  it.each<[string, Fire]>([
    ["describeOne twice", (d) => [describeOne(tile, d), describeOne(tile, d)]],
    ["describeSelected twice", (d) => [describeSelected(d), describeSelected(d)]],
    ["describeOne then describeSelected", (d) => [describeOne(tile, d), describeSelected(d)]],
    ["describeSelected then describeOne", (d) => [describeSelected(d), describeOne(tile, d)]],
  ])("%s -> one describe call", async (_, fire) => {
    const answer = heldDescribe();
    const { d, line } = deps([1]);
    const runs = fire(d);
    expect(h.describeMedia).toHaveBeenCalledTimes(1);
    answer();
    await Promise.all(runs);
    expect(h.describeMedia).toHaveBeenCalledTimes(1);
    expect(line()).toBe("");
  });

  it("a second describe after the first settled does fire", async () => {
    h.describeMedia.mockResolvedValue({ media_id: 7, ok: true, status: "described" });
    const { d } = deps();
    await describeOne(tile, d);
    await describeOne(tile, d);
    expect(h.describeMedia).toHaveBeenCalledTimes(2);
  });
});

describe("the busy line", () => {
  it("describeSelected counts up, then clears, the ticks and the line", async () => {
    h.describeMedia.mockResolvedValue({ media_id: 1, ok: true, status: "described" });
    const { d, seen } = deps([1, 2, 3]);
    await describeSelected(d);
    expect(seen).toEqual(["describing 0/3", "describing 1/3", "describing 2/3", ""]);
    expect(h.describeMedia.mock.calls.map((c) => c[1])).toEqual([1, 2, 3]);
    expect(d.clearSelection).toHaveBeenCalledTimes(1);
  });

  it("describeSelected stops at the cap and says so", async () => {
    h.describeMedia.mockResolvedValueOnce({ media_id: 1, ok: true, status: "described" })
      .mockResolvedValueOnce({ media_id: 2, ok: false, status: "capped", detail: "spent" });
    const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
    const { d } = deps([1, 2, 3]);
    await describeSelected(d);
    expect(h.describeMedia).toHaveBeenCalledTimes(2);
    expect(d.refetchPlan).toHaveBeenCalledTimes(1);
    expect(alert).toHaveBeenCalledWith("spent\n\nDescribed 1 of 3 before the cap.");
    alert.mockRestore();
  });

  it("add-to-folder while busy sends nothing; once free it sends the ticks and clears", async () => {
    const { d } = deps([4, 5]);
    d.busy.set("describing");
    await addSelectedToFolder(9, d);
    expect(h.addToOfFolder).not.toHaveBeenCalled();
    d.busy.set("");
    await addSelectedToFolder(9, d);
    expect(h.addToOfFolder).toHaveBeenCalledWith("1000001", 9, [4, 5]);
    expect(d.clearSelection).toHaveBeenCalledTimes(1);
    expect(d.refreshAll).toHaveBeenCalledTimes(1);
  });

  it("new folder while busy asks nothing", async () => {
    const prompt = vi.spyOn(window, "prompt").mockReturnValue("Beach");
    const { d } = deps([4]);
    d.busy.set("adding to OF…");
    await newFolderWithSelection(d);
    expect(prompt).not.toHaveBeenCalled();
    d.busy.set("");
    await newFolderWithSelection(d);
    expect(h.createOfFolder).toHaveBeenCalledWith("1000001", "Beach", [4]);
    prompt.mockRestore();
  });

  it("a failed folder create tells the user and keeps the selection", async () => {
    const prompt = vi.spyOn(window, "prompt").mockReturnValue("Beach");
    const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
    h.createOfFolder.mockRejectedValueOnce(new Error("relay 500"));
    const { d } = deps([4]);
    await newFolderWithSelection(d);
    expect(alert).toHaveBeenCalledWith("Couldn't create the OF folder: relay 500");
    expect(d.clearSelection).not.toHaveBeenCalled();
    expect(d.busy.get()).toBe("");
    prompt.mockRestore();
    alert.mockRestore();
  });
});
