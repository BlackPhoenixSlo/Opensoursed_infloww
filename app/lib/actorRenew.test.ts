import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ACTOR_RENEW_MS, RETRY_CAP_MS, WAKE_SPREAD_MS, fetchRenewing, onActorRenewed, renewActor, renewActorOutcome, renewGap,
  resetActorRenewal, retryGap, spread, wakeDelay,
} from "./actorRenew";
import { onAuthChange } from "./authSnapshot";

beforeEach(() => { vi.spyOn(Math, "random").mockReturnValue(0.5); });

afterEach(() => {
  resetActorRenewal();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const WOKE = WAKE_SPREAD_MS / 2;

it.each([
  ["spread low", () => spread(ACTOR_RENEW_MS, 0), 0.85 * ACTOR_RENEW_MS],
  ["spread mid", () => spread(ACTOR_RENEW_MS, 0.5), ACTOR_RENEW_MS],
  ["spread high", () => spread(ACTOR_RENEW_MS, 1), 4_140_000],
  ["1-day pass renews hourly", () => renewGap(86_400_000, 0.5), ACTOR_RENEW_MS],
  ["900 s pass renews at 2/3 of life", () => renewGap(900_000, 0.5), 600_000],
  ["spread never outlives a 900 s pass", () => renewGap(900_000, 1), 690_000],
  ["dying pass floors at a minute", () => renewGap(1_000, 0.5), 60_000],
  ["1st retry 1 min", () => retryGap(1, 0.5), 60_000],
  ["2nd retry 2 min", () => retryGap(2, 0.5), 120_000],
  ["4th retry 8 min", () => retryGap(4, 0.5), 480_000],
  ["retry caps at 15 min", () => retryGap(30, 0.5), RETRY_CAP_MS],
  ["retry cap spread", () => retryGap(30, 1), 1_035_000],
  ["wake/stale delay low", () => wakeDelay(0), 0],
  ["wake/stale delay high", () => wakeDelay(1), WAKE_SPREAD_MS],
])("%s", (_n, f, want) => {
  expect(f()).toBe(want);
});

it.each([
  ["GET", { detail: { error: "actor_expired" } }, true],
  ["POST", { detail: { error: "actor_missing" } }, true],
  ["GET", { detail: "sign in required" }, false],
  ["POST", { detail: { error: "handler_error" } }, false],
  ["POST", "unauthorized", false],
])("handles %s 401 %j, retry=%s", async (method, body, retry) => {
  const unauthorized = typeof body === "string"
    ? new Response(body, { status: 401 })
    : Response.json(body, { status: 401 });
  const retried = new Response(null, { status: 401 });
  const fetch = vi.fn()
    .mockResolvedValueOnce(unauthorized)
    .mockResolvedValueOnce(new Response())
    .mockResolvedValueOnce(retried);
  vi.stubGlobal("window", undefined);
  vi.stubGlobal("fetch", fetch);

  const init = { method };
  const result = await fetchRenewing("/admin/example", init);
  expect(result).toBe(retry ? retried : unauthorized);
  expect(fetch.mock.calls.map(([url]) => url)).toEqual(
    retry ? ["/admin/example", "/auth/actor", "/admin/example"] : ["/admin/example"],
  );
  if (!retry) expect(result.bodyUsed).toBe(false);
});

it.each(["/auth/cells", "/admin/example"])("sends %s without waiting for a stalled renewal", async (url) => {
  vi.useFakeTimers();
  const timeout = vi.fn((ms: number) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(), ms);
    return controller.signal;
  });
  vi.stubGlobal("AbortSignal", { timeout });
  vi.stubGlobal("window", {});
  const response = new Response();
  const fetch = vi.fn((path: string, init: RequestInit) => {
    if (path !== "/auth/actor") return Promise.resolve(response);
    return new Promise<Response>((_, reject) => {
      init.signal?.addEventListener("abort", () => reject(init.signal?.reason), { once: true });
    });
  });
  vi.stubGlobal("fetch", fetch);

  const request = fetchRenewing(url, {});
  const renewal = renewActor();
  await vi.advanceTimersByTimeAsync(0);
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/auth/actor", url]);
  await expect(request).resolves.toBe(response);
  await vi.advanceTimersByTimeAsync(10_000);
  await expect(renewal).resolves.toBe(false);
});

it.each([[401, true], [403, true], [503, false]])(
  "renew %s: denied re-checks this tab's identity (revoked device lands on login) = %s",
  async (status, recheck) => {
    const heard = vi.fn();
    const off = onAuthChange(heard);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status })));
    try {
      await expect(renewActorOutcome()).resolves.toBe(recheck ? "denied" : "retry");
      await new Promise((r) => setTimeout(r, 20));
      expect(heard).toHaveBeenCalledTimes(recheck ? 1 : 0);
    } finally {
      off();
    }
  },
);

it("reload while Control is down: a cached actor reaches the Cell, no wait on POST /auth/actor", async () => {
  vi.stubGlobal("window", {});
  const cellAnswer = new Response("{}");
  const fetch = vi.fn((path: string) => path === "/auth/actor"
    ? new Promise<Response>(() => {})
    : Promise.resolve(cellAnswer));
  vi.stubGlobal("fetch", fetch);

  await expect(fetchRenewing("/api/of/v2/chats", {})).resolves.toBe(cellAnswer);
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/auth/actor", "/api/of/v2/chats"]);
});

it("no cached actor yet: the Cell's actor_missing 401 waits for the first mint, then retries", async () => {
  vi.stubGlobal("window", {});
  const ok = new Response("{}");
  const fetch = vi.fn()
    .mockResolvedValueOnce(new Response())
    .mockResolvedValueOnce(Response.json({ detail: { error: "actor_missing" } }, { status: 401 }))
    .mockResolvedValueOnce(ok);
  vi.stubGlobal("fetch", fetch);

  await expect(fetchRenewing("/api/of/v2/chats", {})).resolves.toBe(ok);
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/auth/actor", "/api/of/v2/chats", "/api/of/v2/chats"]);
});

it("a Cell's actor 401 waits for the mint only until the caller's deadline, then returns the 401 without a retry", async () => {
  vi.stubGlobal("window", {});
  const unauthorized = Response.json({ detail: { error: "actor_missing" } }, { status: 401 });
  const fetch = vi.fn((path: string) => path === "/auth/actor" ? new Promise<Response>(() => {}) : Promise.resolve(unauthorized));
  vi.stubGlobal("fetch", fetch);
  const deadline = new AbortController();

  const request = fetchRenewing("/api/of/v2/chats", { signal: deadline.signal });
  await new Promise((r) => setTimeout(r, 0));
  deadline.abort(new DOMException("signal timed out", "TimeoutError"));

  await expect(request).resolves.toBe(unauthorized);
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/auth/actor", "/api/of/v2/chats"]);
});

it("a listener that throws leaves the renew successful and the other listeners still hear it", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response()));
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  const heard = vi.fn();
  const stops = [onActorRenewed(() => { throw new Error("boom"); }), onActorRenewed(heard)];
  try {
    await expect(renewActor()).resolves.toBe(true);
    expect(heard).toHaveBeenCalledTimes(1);
    expect(error).toHaveBeenCalledTimes(1);
  } finally {
    stops.forEach((stop) => stop());
    error.mockRestore();
  }
});

it.each<[string, () => Promise<Response>, string]>([
  ["200", async () => new Response(), "ok"],
  ["503 (Control restarting)", async () => new Response(null, { status: 503 }), "retry"],
  ["network error / timeout", async () => { throw new TypeError("offline"); }, "retry"],
  ["401 (signed out)", async () => new Response(null, { status: 401 }), "denied"],
  ["403", async () => new Response(null, { status: 403 }), "denied"],
])("POST /auth/actor %s → %s", async (_n, answer, want) => {
  vi.stubGlobal("fetch", vi.fn(answer));
  await expect(renewActorOutcome()).resolves.toBe(want);
  await expect(renewActor()).resolves.toBe(want === "ok");
});

describe("hourly renew + renew on wake when the pass is over an hour old", () => {
  function tab() {
    const target = new EventTarget();
    const doc = Object.assign(new EventTarget(), { visibilityState: "visible" as DocumentVisibilityState });
    vi.stubGlobal("window", target);
    vi.stubGlobal("document", doc);
    const fetch = vi.fn((path: string) => Promise.resolve(path === "/auth/actor" ? new Response() : new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    const mints = () => fetch.mock.calls.filter(([p]) => p === "/auth/actor").length;
    return { target, doc, mints };
  }

  it("renews once an hour, not before", async () => {
    vi.useFakeTimers();
    const { mints } = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    expect(ACTOR_RENEW_MS).toBe(60 * 60 * 1000);
    expect(mints()).toBe(1);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS - 1);
    expect(mints()).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mints()).toBe(2);
  });

  it.each([
    ["visible", (t: ReturnType<typeof tab>) => t.doc.dispatchEvent(new Event("visibilitychange"))],
    ["online", (t: ReturnType<typeof tab>) => t.target.dispatchEvent(new Event("online"))],
  ])("%s: renews only when the pass is over an hour old", async (_n, wake) => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    expect(t.mints()).toBe(1);
    wake(t);
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(t.mints()).toBe(1);
    vi.setSystemTime(Date.now() + ACTOR_RENEW_MS + 1);
    wake(t);
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(t.mints()).toBe(2);
    wake(t);
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(t.mints()).toBe(2);
  });

  it("hidden tab: visibilitychange to hidden does not renew", async () => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    vi.setSystemTime(Date.now() + ACTOR_RENEW_MS + 1);
    t.doc.visibilityState = "hidden";
    t.doc.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(t.mints()).toBe(1);
  });

  it("a failed renew leaves the pass old, so the next wake tries again", async () => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    vi.setSystemTime(Date.now() + ACTOR_RENEW_MS + 1);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 503 })));
    t.target.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(WOKE);
    const fetch = vi.fn().mockResolvedValue(new Response());
    vi.stubGlobal("fetch", fetch);
    t.target.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(fetch).toHaveBeenCalledWith("/auth/actor", expect.anything());
  });

  function passFor(t: ReturnType<typeof tab>, lifeS: number) {
    const fetch = vi.fn((path: string) => Promise.resolve(
      path === "/auth/actor" ? Response.json({ exp: Math.floor(Date.now() / 1000) + lifeS, ggen: 1, ro: false }) : new Response("{}"),
    ));
    vi.stubGlobal("fetch", fetch);
    return () => fetch.mock.calls.filter(([p]) => p === "/auth/actor").length;
  }

  it("1-day pass: one mint per hour, nothing in between", async () => {
    vi.useFakeTimers({ now: 1_700_000_000_500 });
    const mints = passFor(tab(), 86400);
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    for (let h = 1; h <= 3; h++) {
      await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS - 1);
      expect(mints()).toBe(h);
      await vi.advanceTimersByTimeAsync(1);
      expect(mints()).toBe(h + 1);
    }
  });

  it("900 s pass: one mint per ~600 s, no extra hourly one", async () => {
    vi.useFakeTimers({ now: 1_700_000_000_500 });
    const mints = passFor(tab(), 900);
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS);
    expect(mints()).toBe(1 + 6);
  });

  it("wake when due: one mint, and the next renew is an hour after it", async () => {
    vi.useFakeTimers();
    const t = tab();
    const mints = passFor(t, 86400);
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS / 2);
    vi.setSystemTime(Date.now() + ACTOR_RENEW_MS / 2 + 1);
    t.target.dispatchEvent(new Event("online"));
    t.doc.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(mints()).toBe(2);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS - 2);
    expect(mints()).toBe(2);
    await vi.advanceTimersByTimeAsync(2);
    expect(mints()).toBe(3);
  });

  it("wake is spread: no mint before its delay, one after", async () => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    vi.setSystemTime(Date.now() + ACTOR_RENEW_MS + 1);
    t.target.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(WOKE - 1);
    expect(t.mints()).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(t.mints()).toBe(2);
  });

  it("failed scheduled renews back off 1, 2, 4 min", async () => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    const down = vi.fn().mockResolvedValue(new Response(null, { status: 503 }));
    vi.stubGlobal("fetch", down);
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS);
    expect(down).toHaveBeenCalledTimes(1);
    for (const [gap, n] of [[60_000, 2], [120_000, 3], [240_000, 4]] as const) {
      await vi.advanceTimersByTimeAsync(gap - 1);
      expect(down).toHaveBeenCalledTimes(n - 1);
      await vi.advanceTimersByTimeAsync(1);
      expect(down).toHaveBeenCalledTimes(n);
    }
    expect(t.mints()).toBe(1);
  });

  it("a failed scheduled renew retries a minute later, not an hour", async () => {
    vi.useFakeTimers();
    const t = tab();
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 503 })));
    await vi.advanceTimersByTimeAsync(ACTOR_RENEW_MS);
    const mints = passFor(t, 86400);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(mints()).toBe(1);
  });

  it("a short pass (legacy Creators, 15 min) renews at 2/3 of its life, and wake honours it", async () => {
    vi.useFakeTimers();
    const t = tab();
    const short = () => Response.json({ exp: Math.floor(Date.now() / 1000) + 900, ggen: 1, ro: false });
    const fetch = vi.fn((path: string) => Promise.resolve(path === "/auth/actor" ? short() : new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    const mints = () => fetch.mock.calls.filter(([p]) => p === "/auth/actor").length;
    await fetchRenewing("/api/of/v2/chats", {});
    await vi.advanceTimersByTimeAsync(0);
    expect(mints()).toBe(1);
    await vi.advanceTimersByTimeAsync(600_000 - 1_000);
    expect(mints()).toBe(1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(mints()).toBe(2);
    vi.setSystemTime(Date.now() + 600_000);
    t.target.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(WOKE);
    expect(mints()).toBe(3);
  });
});
