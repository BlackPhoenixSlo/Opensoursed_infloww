import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, Profiler } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const picked = vi.hoisted(() => ({ accountId: "acc-0" }));
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ scope: { kind: "model", accountId: picked.accountId }, accountId: picked.accountId, setScope: vi.fn() }),
}));
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => [{ id: "acc-0", nickname: "Ava", platform: "onlyfans", is_active: true, has_session: true }],
}));
vi.mock("@/hooks/useOfNotifCount", () => ({
  useOfNotifCount: () => ({ count: 0, counts: {}, refetch: vi.fn() }),
}));

import { NotificationBell, type NotificationBellProps } from "@/components/NotificationBell";
import { dismissToast, pushToast, useToastStack } from "@/components/toastStore";
import { installFrameNotify } from "@/lib/frameNotify";
import { dispatchNotifArrived, dispatchNotifCleared } from "@/lib/notifSettings";

describe("NotificationBell single-frame commit coalescing (NRT3)", () => {
  afterEach(() => {
    cleanup();
    picked.accountId = "acc-0";
    for (let i = 0; i < 10; i++) dismissToast("acc-0", `nrt3-t-${i}`);
    vi.restoreAllMocks();
  });

  it("coalesces mid-frame arrival bursts with QueryCache and toastStore into 1 rAF React commit with 0 pre-frame commits", async () => {
    const rafs: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      rafs.push(cb);
      return rafs.length;
    });
    const uninstall = installFrameNotify();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    qc.setQueryData(["nrt3-bell-q"], 0);

    function Shell() {
      const q = useQuery({ queryKey: ["nrt3-bell-q"], queryFn: async () => 0, initialData: 0, staleTime: Infinity });
      const toasts = useToastStack();
      return createElement("div", null,
        createElement("span", { "data-testid": "state" }, `${q.data}:${toasts.length}`),
        createElement(NotificationBell),
      );
    }

    let commits = 0;
    render(
      createElement(
        QueryClientProvider,
        { client: qc },
        createElement(Profiler, { id: "bell-frame", onRender: () => { commits += 1; } }, createElement(Shell)),
      ),
    );
    commits = 0;

    const prevAct = (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT;
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = false;
    try {
      for (let i = 0; i < 5; i++) {
        qc.setQueryData(["nrt3-bell-q"], i + 1);
        pushToast({
          id: `nrt3-t-${i}`,
          accountId: "acc-0",
          typeKey: "tip",
          rawType: "tip",
          user: { id: 1001, name: "Fan" },
          text: "Tipped $10",
          createdAt: Date.now(),
          bubble: false,
          href: null,
          expiresAt: Date.now() + 8_000,
        });
        dispatchNotifArrived("tip", "acc-0");
      }

      await new Promise((r) => setTimeout(r, 5));
      expect(commits).toBe(0);

      while (rafs.length) rafs.shift()!(16);
      await new Promise((r) => setTimeout(r, 5));

      expect(commits).toBe(1);
      expect(screen.getByTestId("state")).toHaveTextContent("5:5");
      expect(screen.getByTestId("bell-count")).toHaveTextContent("5");
    } finally {
      (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = prevAct;
      uninstall();
    }
  });

  it("drops buffered arrivals when cleared before the animation frame drains", async () => {
    const rafs: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      rafs.push(cb);
      return rafs.length;
    });
    const uninstall = installFrameNotify();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });

    render(createElement(QueryClientProvider, { client: qc }, createElement(NotificationBell)));

    act(() => {
      dispatchNotifArrived("tip", "acc-0");
      dispatchNotifArrived("tip", "acc-0");
      dispatchNotifCleared();
      while (rafs.length) rafs.shift()!(16);
    });

    expect(screen.queryByTestId("bell-count")).toBeNull();
    uninstall();
  });

  function mountFramed(props: NotificationBellProps = {}) {
    const rafs: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => rafs.push(cb));
    const uninstall = installFrameNotify();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    let commits = 0;
    const ui = () => createElement(QueryClientProvider, { client: qc },
      createElement(Profiler, { id: "bell", onRender: () => { commits += 1; } }, createElement<NotificationBellProps>(NotificationBell, props)));
    const view = render(ui());
    return {
      rerender: () => view.rerender(ui()),
      frame: () => act(() => { while (rafs.length) rafs.shift()!(16); }),
      commits: () => commits,
      uninstall,
    };
  }

  it("keeps an arrival when the Creator is switched in the same frame", () => {
    const bell = mountFramed();
    act(() => { dispatchNotifArrived("tip", "acc-0"); });
    picked.accountId = "acc-1";
    bell.rerender();
    bell.frame();
    expect(screen.getByTestId("bell-count")).toHaveTextContent("1");
    bell.uninstall();
  });

  it("does not badge an arrival seen in the open panel when it closes in the same frame", () => {
    const bell = mountFramed();
    const button = screen.getByRole("button", { name: "Notifications" });
    fireEvent.click(button);
    bell.frame();
    act(() => { dispatchNotifArrived("tip", "acc-0"); });
    fireEvent.click(button);
    bell.frame();
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("bell-count")).toBeNull();
    bell.uninstall();
  });

  it("does not re-render the messages-pro bell for an arrival its counts do not show", () => {
    const bell = mountFramed({ variant: "messages-pro", classNames: { button: "", icon: "", badge: "", panel: "" } });
    bell.frame();
    const before = bell.commits();
    act(() => { dispatchNotifArrived("message", "acc-0"); });
    bell.frame();
    expect(bell.commits()).toBe(before);
    bell.uninstall();
  });
});
