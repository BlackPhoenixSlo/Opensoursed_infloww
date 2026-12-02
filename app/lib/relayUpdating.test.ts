import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { isGatewayDown, relay, RelayError } from "./relay";
import {
  FAIL_WINDOW_MS, PING_EVERY_MS, relayAnswered, relayUnreachable, relayUpdating, resetRelayUpdating,
  updatingReducer, UPDATING_OK, type UpdatingAction, type UpdatingState,
} from "./relayUpdating";

const T = 1_000_000;
const suspect = (since = T): UpdatingState => ({ phase: "suspect", since });
const updating: UpdatingState = { phase: "updating" };
const fail = (at = T): UpdatingAction => ({ type: "fail", at });

describe("updatingReducer", () => {
  it.each<[string, UpdatingState, UpdatingAction, UpdatingState]>([
    ["first failure only arms", UPDATING_OK, fail(), suspect()],
    ["second failure inside the window shows", suspect(), fail(T + FAIL_WINDOW_MS), updating],
    ["second failure past the window re-arms", suspect(), fail(T + FAIL_WINDOW_MS + 1), suspect(T + FAIL_WINDOW_MS + 1)],
    ["failure + failed ping shows", suspect(), { type: "pingFailed" }, updating],
    ["failed ping while fine is ignored", UPDATING_OK, { type: "pingFailed" }, UPDATING_OK],
    ["more failures keep it shown", updating, fail(T + 60_000), updating],
    ["one OK clears an armed failure", suspect(), { type: "ok" }, UPDATING_OK],
    ["one OK clears the banner", updating, { type: "ok" }, UPDATING_OK],
  ])("%s", (_, from, action, want) => {
    expect(updatingReducer(from, action)).toEqual(want);
  });

  it("no-op actions keep the same object", () => {
    expect(updatingReducer(UPDATING_OK, { type: "ok" })).toBe(UPDATING_OK);
    expect(updatingReducer(updating, { type: "pingFailed" })).toBe(updating);
  });
});

describe("isGatewayDown", () => {
  it.each<[string, unknown, boolean]>([
    ["network failure", new TypeError("Failed to fetch"), true],
    ["Traefik 502 text", new RelayError(502, "Bad Gateway", "Bad Gateway"), true],
    ["empty 503", new RelayError(503, "", "HTTP 503"), true],
    ["Next rewrite 500 text", new RelayError(500, "Internal Server Error"), true],
    ["504 html", new RelayError(504, "<html>timeout</html>"), true],
    ["relay JSON 502 (OF upstream)", new RelayError(502, { detail: { upstream_status: 500, upstream_body: "x" } }), false],
    ["relay JSON 503 writes_paused", new RelayError(503, { detail: { error: "writes_paused" } }), false],
    ["relay JSON 504", new RelayError(504, { detail: "Send window expired before dispatch." }), false],
    ["text 404", new RelayError(404, "404 page not found"), false],
    ["abort", new DOMException("aborted", "AbortError"), false],
    ["timeout", new DOMException("timed out", "TimeoutError"), false],
  ])("%s → %s", (_, err, want) => {
    expect(isGatewayDown(err)).toBe(want);
  });
});

describe("relay store", () => {
  beforeEach(() => { vi.useFakeTimers(); resetRelayUpdating(); });
  afterEach(() => { resetRelayUpdating(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  const livez = (up: () => boolean) => {
    const f = vi.fn(async (url: string) => {
      if (url !== "/livez") throw new Error(`unexpected ${url}`);
      if (!up()) throw new TypeError("Failed to fetch");
      return new Response('{"ok":true}', { status: 200 });
    });
    vi.stubGlobal("fetch", f);
    return f;
  };

  it("one failure + live relay: no banner", async () => {
    const f = livez(() => true);
    relayUnreachable();
    await vi.advanceTimersByTimeAsync(0);
    expect(f).toHaveBeenCalledTimes(1);
    expect(relayUpdating()).toBe(false);
  });

  it("failure + dead ping shows; polls every 5 s; clears on the first OK", async () => {
    let up = false;
    const f = livez(() => up);
    relayUnreachable();
    await vi.advanceTimersByTimeAsync(0);
    expect(relayUpdating()).toBe(true);
    await vi.advanceTimersByTimeAsync(PING_EVERY_MS);
    expect(f).toHaveBeenCalledTimes(2);
    expect(relayUpdating()).toBe(true);
    up = true;
    await vi.advanceTimersByTimeAsync(PING_EVERY_MS);
    expect(f).toHaveBeenCalledTimes(3);
    expect(relayUpdating()).toBe(false);
    await vi.advanceTimersByTimeAsync(PING_EVERY_MS * 3);
    expect(f).toHaveBeenCalledTimes(3);
  });

  it("a relay answer clears it too", async () => {
    livez(() => false);
    relayUnreachable();
    await vi.advanceTimersByTimeAsync(0);
    expect(relayUpdating()).toBe(true);
    relayAnswered();
    expect(relayUpdating()).toBe(false);
  });

  it("offline browser never blames the app", async () => {
    const f = livez(() => false);
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    relayUnreachable();
    relayUnreachable();
    await vi.advanceTimersByTimeAsync(0);
    expect(f).not.toHaveBeenCalled();
    expect(relayUpdating()).toBe(false);
  });

  it("request() reports proxy 502s and network failures, not relay JSON errors", async () => {
    let next: () => Promise<Response> = async () => new Response("Bad Gateway", { status: 502 });
    vi.stubGlobal("fetch", vi.fn((url: string) =>
      url === "/livez" ? Promise.reject(new TypeError("Failed to fetch")) : next()));
    await expect(relay.get("/api/of/v2/labels")).rejects.toBeInstanceOf(RelayError);
    await vi.advanceTimersByTimeAsync(0);
    expect(relayUpdating()).toBe(true);

    next = async () => new Response('{"list":[]}', { status: 200, headers: { "content-type": "application/json" } });
    await relay.get("/api/of/v2/labels");
    expect(relayUpdating()).toBe(false);

    next = async () => new Response(JSON.stringify({ detail: { upstream_status: 500, upstream_body: "x" } }), { status: 502 });
    await expect(relay.get("/api/of/v2/labels")).rejects.toBeInstanceOf(RelayError);
    await expect(relay.get("/api/of/v2/labels")).rejects.toBeInstanceOf(RelayError);
    await vi.advanceTimersByTimeAsync(0);
    expect(relayUpdating()).toBe(false);

    next = () => Promise.reject(new TypeError("Failed to fetch"));
    await expect(relay.get("/api/of/v2/labels")).rejects.toBeInstanceOf(TypeError);
    await vi.advanceTimersByTimeAsync(0);
    expect(relayUpdating()).toBe(true);
  });
});
