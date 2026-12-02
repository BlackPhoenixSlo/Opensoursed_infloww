import { describe, expect, it, vi } from "vitest";

import {
  buildChanged, deployNoticeReducer, fmtCountdown, fromFrame, linkStep, NOTICE_IDLE,
  type DeployNotice, type DeployNoticeAction, type Link,
} from "@/lib/deployNotice";

const pre = (open: boolean, until = 60_000): DeployNotice => ({ phase: "pre", until, total: 60_000, open });
const down: DeployNotice = { phase: "down" };
const done: DeployNotice = { phase: "done", reload: false };
const announce = (until: number, now = 0): DeployNoticeAction => ({ type: "announce", until, total: 60_000, now });

describe("deployNoticeReducer", () => {
  it.each<[string, DeployNotice, DeployNoticeAction, DeployNotice]>([
    ["announce opens the popup", NOTICE_IDLE, announce(60_000), pre(true)],
    ["re-announce keeps a dismissed popup collapsed", pre(false), announce(90_000), pre(false, 90_000)],
    ["announce while down is ignored", down, announce(60_000), down],
    ["announce with a passed deadline is ignored", NOTICE_IDLE, announce(5_000, 5_000), NOTICE_IDLE],
    ["late re-send after done is ignored", done, announce(5_000, 9_000), done],
    ["new deploy after done starts over", done, announce(60_000), pre(true)],
    ["OK collapses to the banner", pre(true), { type: "ok" }, pre(false)],
    ["expire drops a stale countdown", pre(false), { type: "expire" }, NOTICE_IDLE],
    ["expire leaves the toast", done, { type: "expire" }, done],
    ["down from pre", pre(false), { type: "down" }, down],
    ["down unannounced", NOTICE_IDLE, { type: "down" }, down],
    ["back with same build", down, { type: "back", buildChanged: false }, done],
    ["back with new build", down, { type: "back", buildChanged: true }, { phase: "done", reload: true }],
    ["back without down is ignored", pre(true), { type: "back", buildChanged: true }, pre(true)],
    ["back on a plain load is ignored", NOTICE_IDLE, { type: "back", buildChanged: true }, NOTICE_IDLE],
    ["close ends the toast", { phase: "done", reload: true }, { type: "close" }, NOTICE_IDLE],
    ["close does not drop a countdown", pre(false), { type: "close" }, pre(false)],
  ])("%s", (_name, s, a, want) => {
    expect(deployNoticeReducer(s, a)).toEqual(want);
  });

  it("no-op actions keep identity", () => {
    const s = pre(false);
    expect(deployNoticeReducer(s, { type: "ok" })).toBe(s);
    expect(deployNoticeReducer(s, announce(60_000))).toBe(s);
    expect(deployNoticeReducer(down, { type: "down" })).toBe(down);
  });
});

describe("linkStep", () => {
  const l = (updating: boolean, live: boolean, wasLive: boolean): Link => ({ updating, live, wasLive });
  it.each<[string, DeployNotice, Link, "down" | "back" | null]>([
    ["plain load stays quiet", NOTICE_IDLE, l(false, false, false), null],
    ["relay outage marks down", NOTICE_IDLE, l(true, false, true), "down"],
    ["stream blip without a notice is not an outage", NOTICE_IDLE, l(false, false, true), null],
    ["stream drop after a notice is the outage", pre(false), l(false, false, true), "down"],
    ["stream not yet open during a notice", pre(true), l(false, false, false), null],
    ["still down while the relay fails", down, l(true, true, true), null],
    ["still down until the stream is back", down, l(false, false, true), null],
    ["back once relay answers and stream is live", down, l(false, true, true), "back"],
    ["back on a page with no stream", down, l(false, false, false), "back"],
    ["toast is not re-marked", done, l(false, true, true), null],
  ])("%s", (_name, s, link, want) => expect(linkStep(s, link)).toBe(want));
});

describe("fromFrame", () => {
  it("maps the relay deadline onto this tab's clock", () => {
    expect(fromFrame({ deploy_notice: { deadline_ts: 160, set_at: 100 } }, 7, 2_000))
      .toEqual({ type: "announce", until: 162_000, total: 60_000, now: 7 });
  });
  it.each([[null], [{}], [{ deploy_notice: { deadline_ts: "x", set_at: 1 } }], [{ deploy_notice: { set_at: 1 } }]])(
    "rejects %j", (e) => expect(fromFrame(e, 0, 0)).toBeNull(),
  );
});

describe("buildChanged", () => {
  const answer = (body: unknown, ok = true) => vi.fn(async () => ({ ok, json: async () => body }) as Response);
  it.each<[string, string | undefined, typeof fetch, boolean]>([
    ["new build", "a1", answer({ id: "b2" }), true],
    ["same build", "a1", answer({ id: "a1" }), false],
    ["empty server id", "a1", answer({ id: "" }), false],
    ["server error offers reload", "a1", answer({ id: "b2" }, false), true],
    ["network down offers reload", "a1", vi.fn(async () => { throw new TypeError("Failed to fetch"); }), true],
    ["tab has no id", undefined, answer({ id: "b2" }), false],
  ])("%s", async (_name, mine, fetchFn, want) => {
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", mine ?? "");
    expect(await buildChanged(fetchFn)).toBe(want);
    vi.unstubAllEnvs();
  });
});

describe("fmtCountdown", () => {
  it.each([[60_000, "1:00"], [59_001, "1:00"], [59_000, "0:59"], [5_000, "0:05"], [0, "0:00"], [-3_000, "0:00"]])(
    "%i ms -> %s", (ms, want) => expect(fmtCountdown(ms)).toBe(want),
  );
});
