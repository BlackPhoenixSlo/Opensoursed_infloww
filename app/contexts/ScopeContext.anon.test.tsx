import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";

const busScope = vi.fn();
let mockUserCtx: { user: { user_id: string } | null } | null = null;
let mockChatterCtx: { chatter: { chatter_id: string } | null } | null = null;
let mockShareToken: string | null = null;

vi.mock("@/lib/events", () => ({ eventBus: { setScope: (s: string) => busScope(s) } }));
vi.mock("@/hooks/useAccountStateEvents", () => ({ useAccountStateEvents: () => {} }));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => mockUserCtx }));
vi.mock("@/contexts/ChatterContext", () => ({ useOptionalChatter: () => mockChatterCtx }));
vi.mock("@/lib/shareToken", () => ({ resolveShareToken: () => mockShareToken }));

import { ScopeProvider } from "@/contexts/ScopeContext";

afterEach(() => {
  cleanup();
  busScope.mockClear();
  mockUserCtx = null;
  mockChatterCtx = null;
  mockShareToken = null;
  window.localStorage.clear();
});

describe("ScopeProvider SSE gating when signed out", () => {
  it("does not call eventBus.setScope while inside auth providers with no user, chatter, or share token", async () => {
    mockUserCtx = { user: null };
    mockChatterCtx = { chatter: null };
    render(<ScopeProvider><div /></ScopeProvider>);
    await act(async () => {});
    expect(busScope).not.toHaveBeenCalled();
  });

  it("calls eventBus.setScope once a user signs in", async () => {
    mockUserCtx = { user: null };
    mockChatterCtx = { chatter: null };
    const { rerender } = render(<ScopeProvider><div /></ScopeProvider>);
    await act(async () => {});
    expect(busScope).not.toHaveBeenCalled();

    mockUserCtx = { user: { user_id: "u1" } };
    rerender(<ScopeProvider><span>signed in</span></ScopeProvider>);
    await act(async () => {});
    expect(busScope).toHaveBeenLastCalledWith("all");
  });

  it("calls eventBus.setScope when a chatter is signed in", async () => {
    mockUserCtx = { user: null };
    mockChatterCtx = { chatter: { chatter_id: "c1" } };
    render(<ScopeProvider><div /></ScopeProvider>);
    await act(async () => {});
    expect(busScope).toHaveBeenLastCalledWith("all");
  });

  it("calls eventBus.setScope when a share token is present", async () => {
    mockUserCtx = { user: null };
    mockChatterCtx = { chatter: null };
    mockShareToken = "tok";
    render(<ScopeProvider><div /></ScopeProvider>);
    await act(async () => {});
    expect(busScope).toHaveBeenLastCalledWith("all");
  });
});
