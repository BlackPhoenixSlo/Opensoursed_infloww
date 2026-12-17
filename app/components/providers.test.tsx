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

import { useQueryClient } from "@tanstack/react-query";
import Providers, { createAppQueryClient } from "./providers";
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
  ])("%j keeps an unwatched answer for %i ms", (queryKey, gcTime) => {
    expect(createAppQueryClient().defaultQueryOptions({ queryKey }).gcTime).toBe(gcTime);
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
