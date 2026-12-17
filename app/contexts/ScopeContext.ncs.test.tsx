import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ScopeOverride, ScopeProvider, useScope } from "@/contexts/ScopeContext";
import { useInboxCreators } from "@/hooks/useInboxPickGate";
import { makeTestQueryClient } from "@/test-utils";

vi.mock("@/lib/events", () => ({
  eventBus: {
    setScope: vi.fn(),
    on: () => () => {},
    onStreamState: () => () => {},
    onStateChange: () => () => {},
  },
}));

vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => [
    { id: "acct-1", is_active: true, has_session: true },
    { id: "acct-2", is_active: true, has_session: true },
    { id: "acct-3", is_active: true, has_session: true },
  ],
}));

describe("NCS deep-link initial scope guard", () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it("narrows settling inbox creators via ScopeOverride without seeding root ScopeProvider or clobbering saved scope", () => {
    localStorage.setItem("chatterly:scope", "all");
    const qc = makeTestQueryClient();
    const outerSeen: Array<string | null> = [];
    const innerSeen: string[] = [];
    function OuterProbe({ children }: { children: ReactNode }) {
      outerSeen.push(useScope().accountId);
      return <>{children}</>;
    }
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>
        <ScopeProvider>
          <OuterProbe>
            <ScopeOverride accountId="acct-2">{children}</ScopeOverride>
          </OuterProbe>
        </ScopeProvider>
      </QueryClientProvider>
    );
    const { result } = renderHook(() => {
      const s = useScope();
      innerSeen.push(s.scope.kind === "model" ? s.scope.accountId : "all");
      return { scope: s.scope, creators: useInboxCreators() };
    }, { wrapper });

    expect(outerSeen[0]).toBeNull();
    expect(innerSeen[0]).toBe("acct-2");
    expect(result.current.scope).toEqual({ kind: "model", accountId: "acct-2" });
    expect(result.current.creators).toEqual(["acct-2"]);
    expect(localStorage.getItem("chatterly:scope")).toBe("all");
  });

  it("useInboxCreators narrows to forcedAccountId even while ScopeProvider is all", () => {
    const qc = makeTestQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>
        <ScopeProvider>{children}</ScopeProvider>
      </QueryClientProvider>
    );
    const { result } = renderHook(() => useInboxCreators("acct-3"), { wrapper });
    expect(result.current).toEqual(["acct-3"]);
  });
});
