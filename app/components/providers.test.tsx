import type { ReactNode } from "react";
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { log, pass } = vi.hoisted(() => ({
  log: [] as string[],
  pass: ({ children }: { children: ReactNode }) => children,
}));

vi.mock("@/lib/nativeShell", () => ({
  install: () => {
    log.push("install");
    return () => log.push("uninstall");
  },
}));
vi.mock("@/lib/webPush", () => ({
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
  it("installs In-place navigation before the notification-click listener and undoes both on unmount", () => {
    const { unmount } = render(<Providers>x</Providers>);
    expect(log).toEqual(["install", "listen"]);
    unmount();
    expect(log.slice(2).sort()).toEqual(["uninstall", "unlisten"]);
  });
});
