import { describe, expect, it, vi } from "vitest";

import {
  buildChanged, deployNoticeReducer, liveBuild, fmtCountdown, fromFrame, NOTICE_IDLE, pollDeployBuild,
  type DeployNotice, type DeployNoticeAction,
} from "@/lib/deployNotice";

const announce = (until: number, now = 0, total = 60_000): DeployNoticeAction =>
  ({ type: "announce", until, expires: until + 600_000, total, now });
const pre = (open: boolean, until = 60_000): Extract<DeployNotice, { phase: "pre" }> =>
  ({ phase: "pre", until, expires: until + 600_000, total: 60_000, open, countingDown: true });
const done: DeployNotice = { phase: "done", until: 60_000 };

describe("deployNoticeReducer", () => {
  it.each<[string, DeployNotice, DeployNoticeAction, DeployNotice]>([
    ["announce opens the popup", NOTICE_IDLE, announce(60_000), pre(true)],
    ["new notice keeps a dismissed popup collapsed", pre(false), announce(90_000), pre(false, 90_000)],
    ["a new notice can shorten the countdown", pre(true), announce(30_000), pre(true, 30_000)],
    ["late notice waits for a new build", NOTICE_IDLE, announce(60_000, 61_000), { ...pre(false), countingDown: false }],
    ["deadline collapses the popup and ends the countdown", pre(true), { type: "deadline", until: 60_000 }, { ...pre(false), countingDown: false }],
    ["notice past linger is ignored", NOTICE_IDLE, announce(60_000, 660_000), NOTICE_IDLE],
    ["old snapshot after closing is ignored", { phase: "idle", until: 60_000 }, announce(60_000, 61_000), { phase: "idle", until: 60_000 }],
    ["new deploy after done starts over", done, announce(90_000), pre(true, 90_000)],
    ["OK collapses to the banner", pre(true), { type: "ok" }, pre(false)],
    ["expire drops a stale countdown", pre(false), { type: "expire", until: 60_000 }, { phase: "idle", until: 60_000 }],
    ["confirmed build change offers reload", pre(false), { type: "buildChanged", until: 60_000 }, done],
    ["stale build response cannot finish a newer notice", pre(false, 90_000), { type: "buildChanged", until: 60_000 }, pre(false, 90_000)],
    ["unannounced build change keeps idle", NOTICE_IDLE, { type: "buildChanged", until: 60_000 }, NOTICE_IDLE],
    ["close ends the toast", done, { type: "close" }, { phase: "idle", until: 60_000 }],
    ["a missing chunk raises the reload banner with no notice", NOTICE_IDLE, { type: "stale", now: 5 }, { phase: "done", until: 5 }],
    ["a missing chunk mid-countdown means the build already changed", pre(false), { type: "stale", now: 5 }, done],
    ["a missing chunk keeps a shown banner", done, { type: "stale", now: 5 }, done],
    ["in_s=0 under positive ping jitter: no countdown popup", NOTICE_IDLE, announce(60_000, 59_500, 0),
      { ...pre(false), total: 0, countingDown: false }],
  ])("%s", (_name, s, a, want) => {
    expect(deployNoticeReducer(s, a)).toEqual(want);
  });
});

describe("fromFrame", () => {
  it("maps the relay deadline onto the tab clock and uses the advertised linger", () => {
    expect(fromFrame({ deploy_notice: { deadline_ts: 160, set_at: 100, linger_s: 30 } }, 7, 2_000))
      .toEqual({ type: "announce", until: 162_000, expires: 192_000, total: 60_000, now: 7 });
  });
  it.each([[null], [{}], [{ deploy_notice: { deadline_ts: "x", set_at: 1 } }], [{ deploy_notice: { set_at: 1 } }]])(
    "rejects %j", (e) => expect(fromFrame(e, 0, 0)).toBeNull(),
  );
});

describe("pollDeployBuild", () => {
  it("waits for the deadline, then retries an unchanged build and reports a changed one", async () => {
    vi.useFakeTimers();
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "old");
    const fetchBuild = vi.fn()
      .mockResolvedValueOnce(Response.json({ id: "old" }))
      .mockResolvedValueOnce(Response.json({ id: "new" }));
    vi.stubGlobal("fetch", fetchBuild);
    const dispatch = vi.fn();
    const until = Date.now() + 1_000;
    const stop = pollDeployBuild(until, until + 30_000, dispatch);
    try {
      await vi.advanceTimersByTimeAsync(999);
      expect(fetchBuild).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchBuild).toHaveBeenCalledTimes(1);
      expect(dispatch).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(15_000);
      expect(dispatch).toHaveBeenCalledExactlyOnceWith({ type: "buildChanged", until });
      await vi.advanceTimersByTimeAsync(30_000);
      expect(fetchBuild).toHaveBeenCalledTimes(2);
    } finally {
      stop();
      vi.useRealTimers();
      vi.unstubAllEnvs();
      vi.unstubAllGlobals();
    }
  });
});

describe("buildChanged", () => {
  const answer = (body: unknown, ok = true) => vi.fn(async () => ({ ok, json: async () => body }) as Response);
  it.each<[string, string | undefined, typeof fetch, boolean]>([
    ["new build", "a1", answer({ id: "b2" }), true],
    ["same build", "a1", answer({ id: "a1" }), false],
    ["empty server id", "a1", answer({ id: "" }), false],
    ["whitespace server id", "a1", answer({ id: "  " }), false],
    ["server error keeps waiting", "a1", answer({ id: "b2" }, false), false],
    ["network down keeps waiting", "a1", vi.fn(async () => { throw new TypeError("Failed to fetch"); }), false],
    ["tab has no id", undefined, answer({ id: "b2" }), false],
  ])("%s", async (_name, mine, fetchFn, want) => {
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", mine ?? "");
    expect(await buildChanged(fetchFn)).toBe(want);
    vi.unstubAllEnvs();
  });
});

describe("liveBuild", () => {
  const answer = (body: unknown) => vi.fn(async () => ({ ok: true, json: async () => body }) as Response);
  it.each<[string, unknown, unknown]>([
    ["old server with no flag → reload allowed", { id: "b2" }, { id: "b2", staleReload: true }],
    ["server kill switch", { id: "b2", staleReload: false }, { id: "b2", staleReload: false }],
    ["no id", { staleReload: true }, null],
  ])("%s", async (_name, body, want) => {
    expect(await liveBuild(answer(body))).toEqual(want);
  });
});

describe("fmtCountdown", () => {
  it.each([[60_000, "1:00"], [59_001, "1:00"], [59_000, "0:59"], [5_000, "0:05"], [0, "0:00"], [-3_000, "0:00"]])(
    "%i ms -> %s", (ms, want) => expect(fmtCountdown(ms)).toBe(want),
  );
});
