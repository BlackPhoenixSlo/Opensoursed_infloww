import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import { jsonRes, renderWithProviders } from "@/test-utils";

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" }, accountId: null }) }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const value = () => ({ user: { user_id: "owner-1", username: "owner" }, loading: false, logout: vi.fn() });
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: value, useOptionalUser: value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = () => ({ chatter: null, logout: vi.fn() });
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: value, useOptionalChatter: value };
});
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null, clear: vi.fn() }) }));
vi.mock("@/components/stats/PerModelKpiGrid", () => ({ default: () => <div data-testid="model-grid" /> }));

import HomePage from "@/app/page";
import { perModelKey } from "@/hooks/useStats";
import { periodWindow } from "@/lib/dateRange";

const TZ = "Pacific/Honolulu";
let observers: Array<{ target: Element; near: () => void; rootMargin?: string }>;
let idle: Array<() => void>;
let perModelUrls: URL[];

beforeEach(() => {
  observers = [];
  idle = [];
  perModelUrls = [];
  vi.stubGlobal("IntersectionObserver", class {
    constructor(
      private cb: (entries: Array<{ isIntersecting: boolean }>) => void,
      private options?: IntersectionObserverInit,
    ) {}
    observe(target: Element) {
      observers.push({ target, near: () => this.cb([{ isIntersecting: true }]), rootMargin: this.options?.rootMargin });
    }
    unobserve() {}
    disconnect() {}
  });
  vi.stubGlobal("requestIdleCallback", (cb: () => void) => idle.push(cb));
  vi.stubGlobal("cancelIdleCallback", (id: number) => { idle[id - 1] = () => {}; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = new URL(String(url), "http://localhost");
    if (u.pathname === "/admin/settings/applied") {
      return jsonRes({
        preferences: { tz: null, report_tz: TZ, week_start: "sunday" },
        messaging: { ai_translation: true },
        permissions: { enforced: false, pages: null, scope: "all" },
      });
    }
    if (u.pathname === "/admin/stats/per-model") {
      perModelUrls.push(u);
      return jsonRes({ from: null, to: null, per_model: [] });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("loads the model grid's data when idle and builds the grid only near the screen", async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  renderWithProviders(<HomePage />, qc);
  await waitFor(() => expect(document.querySelector('[data-control="timeZone"]')?.textContent).toBe("UTC-10:00"));
  expect(perModelUrls).toHaveLength(0);

  await act(async () => { idle.forEach((run) => run()); });
  const [from, to] = periodWindow("week", TZ, "sunday");
  await waitFor(() => expect(qc.getQueryData(perModelKey(from, to, { cards: true }))).toBeDefined());
  expect(perModelUrls.map((u) => u.searchParams.get("cards"))).toEqual(["true"]);
  expect(screen.queryByTestId("model-grid")).toBeNull();

  const anchor = document.querySelector("[data-deferred-model-grid]");
  const seen = observers.find((o) => o.target === anchor)!;
  expect(seen.rootMargin).toBe("150px 0px");
  await act(async () => { seen.near(); });
  expect(await screen.findByTestId("model-grid")).toBeInTheDocument();
  expect(perModelUrls).toHaveLength(1);
});
