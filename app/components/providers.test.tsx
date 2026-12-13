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
import { INACTIVE_FAMILY_CAPS } from "@/lib/rqBounds";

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
