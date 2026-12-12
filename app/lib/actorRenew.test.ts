import { afterEach, expect, it, vi } from "vitest";
import { fetchRenewing, onActorRenewed, renewActor, renewActorOutcome, resetActorRenewal } from "./actorRenew";

afterEach(() => {
  resetActorRenewal();
  vi.unstubAllGlobals();
  vi.useRealTimers();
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
