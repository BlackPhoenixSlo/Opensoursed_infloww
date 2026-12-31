import type { ReactNode } from "react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { log, pass, shell } = vi.hoisted(() => ({
  log: [] as string[],
  pass: ({ children }: { children: ReactNode }) => children,
  shell: { on: false },
}));

vi.mock("@/lib/nativeShell", async (importOriginal) => ({
  leaveTarget: (await importOriginal<typeof import("@/lib/nativeShell")>()).leaveTarget,
  navigateToServer: () => {},
  inNativeShell: () => shell.on,
  install: () => {
    log.push("install");
    return () => log.push("uninstall");
  },
}));
vi.mock("@/lib/webPush", () => ({
  leaveServer: (to: string) => { log.push(`leave ${to}`); },
  listenNotificationClicks: () => {
    log.push("listen");
    return () => log.push("unlisten");
  },
}));
vi.mock("@/lib/errorReporter", () => ({ installGlobalErrorHandlers: vi.fn() }));
vi.mock("@/lib/registerImageSW", () => ({ registerImageSW: vi.fn() }));
vi.mock("@/lib/perfLog", () => ({ perfBoot: vi.fn() }));
vi.mock("@/lib/rqPersister", () => ({
  LEGACY_LOCALSTORAGE_KEY: "rq",
  createIdbPersister: vi.fn(),
  persistQueryClientLazily: () => [vi.fn(), new Promise(() => {})],
}));
vi.mock("@tanstack/react-query-devtools", () => ({ ReactQueryDevtools: () => null }));
vi.mock("@/contexts/UserContext", () => ({ UserProvider: pass }));
vi.mock("@/contexts/ChatterContext", () => ({ ChatterProvider: pass }));
vi.mock("@/contexts/EmployeeContext", () => ({ EmployeeProvider: pass }));
vi.mock("@/contexts/ScopeContext", () => ({ ScopeProvider: pass, useDropWatcherScope: vi.fn() }));
vi.mock("@/hooks/useAccounts", () => ({ useWatcherAccounts: () => [] }));

import { QueryObserver, dehydrate, hydrate, useQueryClient } from "@tanstack/react-query";
import Providers, { createAppQueryClient, effectiveGcTime } from "./providers";
import { snapshotOptions } from "@/lib/persistPolicy";
import { shownFor } from "@/lib/ofMirrorStatsLastGood";
import { INACTIVE_FAMILY_CAPS, attachRqBounds } from "@/lib/rqBounds";
import { chatListRetry, threadRetryDelay } from "@/lib/relay";

describe("Providers mount", () => {
  afterEach(() => {
    cleanup();
    log.length = 0;
    shell.on = false;
    delete window.SHELL_LEAVE_TO;
  });

  it("installs In-place navigation before the notification-click listener and undoes both on unmount", () => {
    const { unmount } = render(<Providers>x</Providers>);
    expect(log).toEqual(["install", "listen"]);
    unmount();
    expect(log.slice(2).sort()).toEqual(["uninstall", "unlisten"]);
  });

  it("bounds inactive per-fan queries inside Providers", async () => {
    let qc!: ReturnType<typeof useQueryClient>;
    function Capture() {
      qc = useQueryClient();
      return null;
    }
    const { unmount } = render(<Providers><Capture /></Providers>);
    try {
      for (let i = 0; i < 25; i++) qc.setQueryData(["msg-attribution", "a1", i], { i });
      await Promise.resolve();
      expect(qc.getQueryCache().findAll({ queryKey: ["msg-attribution"] })).toHaveLength(
        INACTIVE_FAMILY_CAPS["msg-attribution"],
      );
    } finally {
      unmount();
    }
  });

  it.each<[string, boolean, unknown, string[]]>([
    ["in the shell with another server to go to: cleans up here, then leaves", true, "https://other.example/", ["install", "leave https://other.example/", "listen"]],
    ["in the shell, already on that server: stays", true, window.location.href, ["install", "listen"]],
    ["in a browser: never leaves", false, "https://other.example/", ["install", "listen"]],
  ])("%s", (_l, on, to, want) => {
    shell.on = on;
    window.SHELL_LEAVE_TO = to;
    render(<Providers>x</Providers>);
    expect(log).toEqual(want);
  });
});

describe("createAppQueryClient last-good retention", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("an OF Mirror stats answer unwatched for over 15 min still backs a failed rolling-window read", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    await qc.fetchQuery({ queryKey: ["of-mirror-data", "a", "/r?start=2026-10-19&end=2026-11-18"], meta: { selection: "30d" }, queryFn: () => ({ n: 1 }) });
    const at = Date.now();
    vi.advanceTimersByTime(16 * 60_000);
    expect(shownFor(qc, "a", "30d", "/r?start=2026-10-20&end=2026-11-19", { data: undefined, failed: true, at: 0 })).toEqual({ data: { n: 1 }, asOf: at });
    qc.clear();
  });

  it.each([["timesheet"], ["records"]])("shift %s Cell sales unwatched for over 15 min stay for the next read's failed Cells", async (kind) => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    const key = ["shifts", kind, "/admin/shifts/x"];
    await qc.fetchQuery({ queryKey: key, queryFn: () => ({ cellSales: { shares: [], failedCells: [], key: "k", byCell: { c1: [] } } }) });
    vi.advanceTimersByTime(16 * 60_000);
    expect(qc.getQueryData(key)).toMatchObject({ cellSales: { key: "k" } });
    qc.clear();
  });
});

describe("createAppQueryClient per-family gcTime", () => {
  afterEach(() => { vi.useRealTimers(); });

  it.each<[readonly unknown[], number]>([
    [["chats", "all", "a1"], 24 * 60 * 60_000],
    [["accounts", "u1"], 24 * 60 * 60_000],
    [["messages", "a1", 7], 12 * 60 * 60_000],
    [["of-user", "a1", 7], 15 * 60_000],
    [["fan", "a1", 7], 15 * 60_000],
    [["templates"], 15 * 60_000],
  ])("%j uses Infinity native gcTime and keeps an unwatched answer for %i ms via sweep", (queryKey, gcTime) => {
    const qc = createAppQueryClient();
    expect(qc.defaultQueryOptions({ queryKey }).gcTime).toBe(Infinity);
    expect(effectiveGcTime(qc, queryKey)).toBe(gcTime);
  });

  it("replaces per-query GC timeouts with one 60 s sweep while preserving TTLs, active protection, Infinity and 0", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    for (let i = 0; i < 40; i++) {
      qc.setQueryData(["of-user", "a1", i], { i });
      await qc.prefetchQuery({ queryKey: ["messages-local-seed", "a1", i], queryFn: () => ({ i }), gcTime: 30 * 60_000 });
      await qc.prefetchQuery({ queryKey: ["fan-chat-media", "a1", i], queryFn: () => ({ i }), gcTime: 24 * 60 * 60_000 });
    }
    qc.setQueryData(["messages", "a1", 1], [{ id: 1 }]);
    qc.setQueryData(["chats", "all", "a1"], { pages: [] });
    qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey: ["creator-freshness", "u1"], gcTime: Infinity }));
    qc.setQueryData(["creator-freshness", "u1"], { v: 1 });

    const activeObs = new QueryObserver(qc, { queryKey: ["of-user", "a1", "active"], queryFn: () => ({ active: true }), staleTime: Infinity });
    const unsubActive = activeObs.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);

    const zeroObs = new QueryObserver(qc, { queryKey: ["about-diag"], queryFn: () => ({ z: 1 }), gcTime: 0 });
    const unsubZero = zeroObs.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);
    unsubZero();
    await vi.advanceTimersByTimeAsync(0);
    expect(qc.getQueryData(["about-diag"])).toBeUndefined();

    expect(vi.getTimerCount()).toBe(1);

    await vi.advanceTimersByTimeAsync(14 * 60_000);
    expect(qc.getQueryData(["of-user", "a1", 0])).toEqual({ i: 0 });

    await vi.advanceTimersByTimeAsync(60_000);
    expect(qc.getQueryData(["of-user", "a1", 0])).toBeUndefined();
    expect(qc.getQueryData(["of-user", "a1", "active"])).toEqual({ active: true });
    expect(qc.getQueryData(["messages-local-seed", "a1", 0])).toEqual({ i: 0 });
    expect(qc.getQueryData(["messages", "a1", 1])).toEqual([{ id: 1 }]);

    await vi.advanceTimersByTimeAsync(5 * 60_000);
    unsubActive();
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(qc.getQueryData(["of-user", "a1", "active"])).toEqual({ active: true });
    expect(qc.getQueryData(["messages-local-seed", "a1", 0])).toBeUndefined();
    expect(qc.getQueryData(["fan-chat-media", "a1", 0])).toEqual({ i: 0 });

    await vi.advanceTimersByTimeAsync(5 * 60_000);
    expect(qc.getQueryData(["of-user", "a1", "active"])).toBeUndefined();

    await vi.advanceTimersByTimeAsync(48 * 60 * 60_000);
    expect(qc.getQueryData(["chats", "all", "a1"])).toBeUndefined();
    expect(qc.getQueryData(["fan-chat-media", "a1", 0])).toBeUndefined();
    expect(qc.getQueryData(["creator-freshness", "u1"])).toEqual({ v: 1 });
    expect(vi.getTimerCount()).toBe(0);

    qc.clear();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps restored entries older than 15 min alive for their full gcTime after reload", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-29T10:00:00Z"));
    const saved = createAppQueryClient();
    saved.setQueryData(["templates", "a1"], [{ id: 1 }]);
    saved.setQueryData(["employees", "u1"], [{ id: "e1" }]);
    saved.setQueryData(["chats", "all", "a1", null, null, null, 25], { pages: [{ rows: [] }], pageParams: [0] });
    const snap = JSON.parse(JSON.stringify(dehydrate(saved, snapshotOptions((q) => q.state.dataUpdatedAt))));
    saved.clear();

    vi.advanceTimersByTime(20 * 60_000);
    const qc = createAppQueryClient();
    hydrate(qc, snap);

    await vi.advanceTimersByTimeAsync(61_000);
    expect(qc.getQueryData(["templates", "a1"])).toEqual([{ id: 1 }]);
    expect(qc.getQueryData(["employees", "u1"])).toEqual([{ id: "e1" }]);
    expect(qc.getQueryData(["chats", "all", "a1", null, null, null, 25])).toBeDefined();

    await vi.advanceTimersByTimeAsync(13 * 60_000);
    expect(qc.getQueryData(["templates", "a1"])).toEqual([{ id: 1 }]);
    expect(qc.getQueryData(["employees", "u1"])).toEqual([{ id: "e1" }]);

    await vi.advanceTimersByTimeAsync(2 * 60_000);
    expect(qc.getQueryData(["templates", "a1"])).toBeUndefined();
    expect(qc.getQueryData(["employees", "u1"])).toBeUndefined();
    expect(qc.getQueryData(["chats", "all", "a1", null, null, null, 25])).toBeDefined();
    qc.clear();
  });

  it("never arms or pins a sweep timer when only gcTime:Infinity entries exist", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey: ["creator-freshness", "u1"], gcTime: Infinity }));
    qc.setQueryData(["creator-freshness", "u1"], { v: 1 });
    expect(vi.getTimerCount()).toBe(0);

    qc.setQueryData(["of-user", "a1", 1], { id: 1 });
    expect(vi.getTimerCount()).toBe(1);
    await vi.advanceTimersByTimeAsync(16 * 60_000);
    expect(qc.getQueryData(["of-user", "a1", 1])).toBeUndefined();
    expect(qc.getQueryData(["creator-freshness", "u1"])).toEqual({ v: 1 });
    expect(vi.getTimerCount()).toBe(0);
    qc.clear();
  });

  it("does not copy the query cache on a cache event, only once per sweep", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    for (let i = 0; i < 100; i += 1) qc.setQueryData(["of-user", "a1", i], { id: i });
    const getAll = vi.spyOn(qc.getQueryCache(), "getAll");
    for (let i = 0; i < 50; i += 1) {
      const off = new QueryObserver(qc, { queryKey: ["of-user", "a1", i], enabled: false }).subscribe(() => {});
      qc.setQueryData(["of-user", "a1", i], { id: -i });
      off();
    }
    expect(getAll).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(getAll).toHaveBeenCalledTimes(1);
    qc.clear();
  });

  it("an event from a query already removed does not re-arm the sweep", () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    qc.setQueryData(["of-user", "a1", 1], { id: 1 });
    const gone = qc.getQueryCache().find({ queryKey: ["of-user", "a1", 1] })!;
    qc.getQueryCache().remove(gone);
    expect(vi.getTimerCount()).toBe(0);
    gone.setData({ id: 2 });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("a late remove of a replaced query does not stop the live one from expiring", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    const cache = qc.getQueryCache();
    const key = ["of-user", "a1", 1];
    qc.setQueryData(key, { id: 1 });
    const gone = cache.find({ queryKey: key })!;
    cache.remove(gone);
    qc.setQueryData(key, { id: 2 });
    cache.remove(gone);
    expect(qc.getQueryData(key)).toEqual({ id: 2 });
    await vi.advanceTimersByTimeAsync(16 * 60_000);
    expect(qc.getQueryData(key)).toBeUndefined();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("late events of a replaced query neither shorten nor lengthen the live one's TTL", async () => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    const cache = qc.getQueryCache();
    const long = ["of-user", "a1", 1];
    const short = ["of-user", "a1", 2];
    const read = (queryKey: (string | number)[], id: number, gcTime: number) =>
      qc.prefetchQuery({ queryKey, queryFn: () => ({ id }), gcTime });
    await read(long, 1, 15 * 60_000);
    await read(short, 1, 60 * 60_000);
    const [goneShort, goneLong] = [long, short].map((queryKey) => cache.find({ queryKey })!);
    cache.remove(goneShort);
    cache.remove(goneLong);
    await read(long, 2, 60 * 60_000);
    await read(short, 2, 15 * 60_000);
    cache.remove(goneShort);
    goneLong.setData({ id: 1 });

    await vi.advanceTimersByTimeAsync(16 * 60_000);
    expect(qc.getQueryData(long)).toEqual({ id: 2 });
    expect(qc.getQueryData(short)).toBeUndefined();
    await vi.advanceTimersByTimeAsync(45 * 60_000);
    expect(qc.getQueryData(long)).toBeUndefined();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("chats and messages keep their retry rules beside the longer gcTime", () => {
    const qc = createAppQueryClient();
    expect(qc.defaultQueryOptions({ queryKey: ["chats", "all"] }).retry).toBe(chatListRetry);
    expect(qc.defaultQueryOptions({ queryKey: ["messages", "a1", 7] }).retryDelay).toBe(threadRetryDelay);
  });

  it.each<[string, (i: number) => unknown[]]>([
    ["messages", (i) => ["messages", "a1", i]],
    ["of-user", (i) => ["of-user", "a1", i]],
    ["chats", (i) => ["chats", "model", `a${i}`, null, null, null, 25]],
  ])("300 %s entries opened over hours stay under the inactive cap", async (family, key) => {
    vi.useFakeTimers();
    const qc = createAppQueryClient();
    const off = attachRqBounds(qc);
    for (let i = 0; i < 300; i++) {
      qc.setQueryData(key(i), { i });
      await vi.advanceTimersByTimeAsync(60_000);
    }
    expect(qc.getQueryCache().findAll({ queryKey: [family] }).length).toBeLessThanOrEqual(INACTIVE_FAMILY_CAPS[family]);
    off();
    qc.clear();
  });
});
