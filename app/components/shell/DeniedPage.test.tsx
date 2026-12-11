import { act, render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { AppliedSettings } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";
import { jsonRes, renderWithProviders } from "@/test-utils";

let pathname = "/";
let applied: { data?: AppliedSettings; isLoading?: boolean } = {};
let user: { username: string } | null = null;
vi.mock("next/navigation", () => ({ usePathname: () => pathname, useSearchParams: () => new URLSearchParams() }));
vi.mock("@/contexts/UserContext", () => { const v = () => ({ user, logout: vi.fn() }); return { useUser: v, useOptionalUser: v }; });
vi.mock("@/contexts/ChatterContext", () => { const v = () => ({ chatter: { username: "fixture-chatter" } }); return { useChatter: v, useOptionalChatter: v }; });
vi.mock("@/components/shell/TopBar", () => ({ default: () => null }));
vi.mock("@/components/shell/PlatformSwitcher", () => ({
  default: () => null,
  usePlatformUnread: () => ({ onlyfans: { count: 0 }, fansly: { count: 0 } }),
}));
vi.mock("@/components/shell/PlatformGate", () => ({ default: () => null, PlatformSync: () => null }));
let realApplied = false;
let scopeAccount: string | null = null;
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: scopeAccount }), useScopeAccountId: () => scopeAccount }));
vi.mock("@/lib/appliedSettings", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/appliedSettings")>();
  return {
    ...actual,
    useAppliedSettings: () => (realApplied ? actual.useAppliedSettings() : applied),
    useAppliedSettingsAfterMount: (on: boolean) => (realApplied ? actual.useAppliedSettingsAfterMount(on) : { failed: false }),
  };
});

import AppShell, { fullAppShell } from "@/components/shell/AppShell";

const fetchMock = vi.fn((_input?: RequestInfo | URL) => Promise.resolve(new Response("{}")));

function EmployeeReportsProbe() {
  useEffect(() => {
    void fetch("/admin/stats/per-employee");
  }, []);
  return <p>Employee reports page</p>;
}

const enforced = (pages: string[] | null): { data: AppliedSettings } => ({
  data: {
    preferences: { tz: null, report_tz: null, week_start: "monday" },
    messaging: { ai_translation: true },
    permissions: { enforced: true, pages, scope: "self" },
    flags: NO_FLAGS,
  },
});

const renderShell = () =>
  render(
    <AppShell>
      <EmployeeReportsProbe />
    </AppShell>,
  );

beforeAll(async () => { await fullAppShell.preload(); });

beforeEach(() => {
  pathname = "/analytics/employee-reports";
  user = null;
  realApplied = false;
  scopeAccount = null;
  fetchMock.mockClear();
  vi.stubGlobal("fetch", fetchMock);
  window.matchMedia = vi.fn().mockReturnValue({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }) as unknown as typeof window.matchMedia;
});

describe("the denied-page panel", () => {
  it("replaces a denied page opened by URL, and the page fires no query", () => {
    applied = enforced(["/", "/messages-pro"]);
    renderShell();
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
    expect(screen.queryByText("Employee reports page")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "Employee reports" })).toBeNull();
    expect(screen.getByRole("link", { name: "Messages Pro" })).toBeInTheDocument();
  });

  it("a chatter granted no page at all lands on a pointer to the Help center instead of the bare denied line", () => {
    applied = enforced([]);
    renderShell();
    expect(screen.getByText("Your role does not give you any pages yet")).toBeInTheDocument();
    expect(screen.queryByText("Your role does not allow this page")).toBeNull();
    const help = screen.getAllByRole("link", { name: "Help center" });
    expect(help.some((a) => a.closest("main, [class*='max-w-shell']") && a.getAttribute("href") === "/help-center")).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("renders a granted page, which fires its query", () => {
    applied = enforced(["/analytics/employee-reports"]);
    renderShell();
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
    expect(screen.queryByText("Your role does not allow this page")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("renders every page with pages: null", () => {
    applied = enforced(null);
    renderShell();
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("holds a chatter's page until the Applied settings read answers", () => {
    applied = { isLoading: true };
    renderShell();
    expect(screen.queryByText("Employee reports page")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps a chatter's page mounted while the read for a newly picked Creator loads", async () => {
    realApplied = true;
    let answerSecond: (r: Response) => void = () => {};
    const granted = () => jsonRes(enforced(["/analytics/employee-reports"]).data);
    fetchMock.mockImplementation((input) => {
      if (!String(input).includes("/admin/settings/applied")) return Promise.resolve(new Response("{}"));
      if (scopeAccount === null) return Promise.resolve(granted());
      return new Promise<Response>((resolve) => (answerSecond = resolve));
    });
    let mounts = 0;
    function MountCounter() {
      useEffect(() => {
        mounts += 1;
      }, []);
      return <p>Employee reports page</p>;
    }
    const { rerender } = renderWithProviders(
      <AppShell>
        <MountCounter />
      </AppShell>,
    );
    expect(await screen.findByText("Employee reports page")).toBeInTheDocument();
    expect(mounts).toBe(1);

    scopeAccount = "acc-2";
    rerender(
      <AppShell>
        <MountCounter />
      </AppShell>,
    );
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
    await act(async () => answerSecond(granted()));
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
    expect(mounts).toBe(1);
  });

  it("never holds an owner's page while the read loads", () => {
    user = { username: "fixture-owner" };
    applied = { isLoading: true };
    renderShell();
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
  });

  it("lets a granted chatter through on /messages-pro and blocks a denied chatter there", () => {
    pathname = "/messages-pro";
    applied = enforced(["/messages-pro"]);
    const { rerender } = renderWithProviders(
      <AppShell>
        <EmployeeReportsProbe />
      </AppShell>,
    );
    expect(screen.getByText("Employee reports page")).toBeInTheDocument();
    expect(screen.queryByText("Your role does not allow this page")).toBeNull();

    applied = enforced(["/"]);
    rerender(
      <AppShell>
        <EmployeeReportsProbe />
      </AppShell>,
    );
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
  });
});
