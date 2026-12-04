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

import Providers from "./providers";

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
