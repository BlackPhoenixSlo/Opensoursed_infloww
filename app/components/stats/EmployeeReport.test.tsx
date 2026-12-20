import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/analytics/employee-reports",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));
const role = vi.hoisted(() => ({ pages: null as Set<string> | null, denied: new Set<string>() }));
vi.mock("@/components/shell/useGrantedPages", () => ({
  useGrantedPages: () => role.pages,
  useActionAllowed: (action: string) => !role.denied.has(action),
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/contexts/UserContext", () => { const v = () => ({ user: { user_id: "o", username: "owner" }, loading: false }); return { useUser: v, useOptionalUser: v }; });
vi.mock("@/contexts/ChatterContext", () => { const v = () => ({ chatter: null }); return { useChatter: v, useOptionalChatter: v }; });
vi.mock("@/components/analytics/SalesRecords", () => ({ default: () => <p>Sales records body</p> }));

import EmployeeReport from "@/components/stats/EmployeeReport";

const EMPLOYEE_PAGE = "/analytics/employee-reports";
const SALES_PAGE = "/analytics/sales-records";
const NOTICE = /The sales data is based on your organization's sales settings/;

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  role.pages = null;
  role.denied.clear();
  fetchMock = vi.fn(async (url: string) => {
    const path = String(url).split("?")[0];
    if (path === "/admin/settings/applied") {
      return jsonRes({ preferences: { tz: null, report_tz: null, week_start: "monday" },
        messaging: { ai_translation: true }, permissions: { enforced: false, pages: null, scope: "all" } });
    }
    if (path === "/admin/stats/chatting-stats") {
      return jsonRes({ employees: [], attribution_fallback: null, series: [], by_employee: {} });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  push.mockReset();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("keeps employee statistics available without requesting report management data", async () => {
  role.pages = new Set([EMPLOYEE_PAGE]);
  role.denied.add("manage-report-data");
  role.denied.add("reassign-sales");
  renderWithProviders(<EmployeeReport />);
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.startsWith("/admin/stats/per-employee"))).toBe(true));
  expect(fetchMock.mock.calls.some(([url]) => /attribution-coverage|sales-needing-attribution|orphan-tips/.test(url))).toBe(false);
  expect(screen.queryByText("Ingest health")).toBeNull();
});

it("loads attribution candidates without ingest access", async () => {
  role.denied.add("manage-report-data");
  renderWithProviders(<EmployeeReport />);
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes("sales-needing-attribution"))).toBe(true));
  expect(fetchMock.mock.calls.some(([url]) => url.includes("attribution-coverage"))).toBe(false);
});

const tabNames = () => within(screen.getByRole("tablist", { name: "Employee reports" })).getAllByRole("tab")
  .map((t) => t.textContent);

describe("EmployeeReport frame", () => {
  it("shows the sales-settings bar once, above the three tabs, linking to the sales settings", async () => {
    renderWithProviders(<EmployeeReport />);
    expect(screen.getAllByText(NOTICE)).toHaveLength(1);
    const link = screen.getByRole("link", { name: "View sales settings" });
    expect(link).toHaveTextContent(/^View sales settings$/);
    expect(link).toHaveAttribute("href", "/settings/sales");
    const tablist = screen.getByRole("tablist", { name: "Employee reports" });
    expect(screen.getByText(NOTICE).compareDocumentPosition(tablist) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(tabNames()).toEqual(["Overview", "Sales records", "Employee performance"]);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "Employee sales" })).toBeInTheDocument();
    expect(await screen.findByRole("group", { name: "Total sales" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Inflowwww extras" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Date range/ })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Shown by" })).toBeInTheDocument();
  });

  it("leaves Sales records out for a role without its page", () => {
    role.pages = new Set([EMPLOYEE_PAGE]);
    renderWithProviders(<EmployeeReport />);
    expect(tabNames()).toEqual(["Overview", "Employee performance"]);
  });

  it("gives a role with Sales records alone the frame with that one tab", () => {
    role.pages = new Set([SALES_PAGE]);
    renderWithProviders(<EmployeeReport tab="sales" />);
    expect(tabNames()).toEqual(["Sales records"]);
    expect(screen.getByText("Sales records body")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Shown by" })).toBeNull();
    expect(screen.getAllByText(NOTICE)).toHaveLength(1);
  });

  it("opens Employee performance from ?tab=performance", async () => {
    window.history.replaceState(null, "", `${EMPLOYEE_PAGE}?tab=performance`);
    renderWithProviders(<EmployeeReport />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Employee performance" }))
      .toHaveAttribute("aria-selected", "true"));
    expect(await screen.findByText("No chatting in this window.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Inflowwww extras" })).toBeNull();
  });

  it("pushes each tab's URL: Sales records to its own route", () => {
    renderWithProviders(<EmployeeReport />);
    fireEvent.click(screen.getByRole("tab", { name: "Sales records" }));
    expect(push).toHaveBeenLastCalledWith(SALES_PAGE);
    fireEvent.click(screen.getByRole("tab", { name: "Employee performance" }));
    expect(push).toHaveBeenLastCalledWith(`${EMPLOYEE_PAGE}?tab=performance`);
    cleanup();
    window.history.replaceState(null, "", `${EMPLOYEE_PAGE}?tab=performance`);
    renderWithProviders(<EmployeeReport />);
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(push).toHaveBeenLastCalledWith(EMPLOYEE_PAGE);
  });

  it("follows the URL back from Employee performance to Overview (the Back button)", async () => {
    window.history.replaceState(null, "", `${EMPLOYEE_PAGE}?tab=performance`);
    const { rerender } = renderWithProviders(<EmployeeReport />);
    expect(screen.getByRole("tab", { name: "Employee performance" })).toHaveAttribute("aria-selected", "true");
    act(() => window.history.replaceState(null, "", EMPLOYEE_PAGE));
    rerender(<EmployeeReport />);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "Inflowwww extras" })).toBeInTheDocument();
  });

  it("sends no Chatting statistics read on Sales records", async () => {
    role.pages = new Set([SALES_PAGE]);
    renderWithProviders(<EmployeeReport tab="sales" />);
    expect(screen.getByText("Sales records body")).toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith("/admin/settings/applied")))
      .toBe(true));
    await act(() => new Promise((r) => setTimeout(r, 50)));
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith("/admin/stats/chatting-stats"))).toBe(false);
  });

  it("asks for the Chatter role's Employees from the checkbox in Chatting statistics' title row", async () => {
    renderWithProviders(<EmployeeReport />);
    const card = await screen.findByRole("region", { name: "Chatting statistics" });
    expect(screen.getAllByRole("checkbox", { name: /chatter role only/i })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^Filters/ })).toBeNull();
    fireEvent.click(within(card).getByRole("checkbox", { name: "Show employees with chatter role only" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => {
      const q = new URL(String(u), "http://relay.test");
      return q.pathname === "/admin/stats/per-employee" && q.searchParams.get("chatter_only") === "true";
    })).toBe(true));
  });

  it("Employee performance shows the same one checkbox, sharing the Overview's state", async () => {
    window.history.replaceState(null, "", `${EMPLOYEE_PAGE}?tab=performance`);
    const { rerender } = renderWithProviders(<EmployeeReport />);
    const box = await screen.findByRole("checkbox", { name: "Show employees with chatter role only" });
    expect(screen.getAllByRole("checkbox", { name: /chatter role only/i })).toHaveLength(1);
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => {
      const q = new URL(String(u), "http://relay.test");
      return q.pathname === "/admin/stats/chatting-stats" && q.searchParams.get("chatter_only") === "true";
    })).toBe(true));
    window.history.replaceState(null, "", EMPLOYEE_PAGE);
    rerender(<EmployeeReport />);
    const card = await screen.findByRole("region", { name: "Chatting statistics" });
    expect(screen.getAllByRole("checkbox", { name: /chatter role only/i })).toHaveLength(1);
    expect(within(card).getByRole("checkbox", { name: "Show employees with chatter role only" })).toBeChecked();
  });

  it("keeps the tab/filter toolbar sticky under chrome-top", async () => {
    renderWithProviders(<EmployeeReport />);
    const tablist = await screen.findByRole("tablist", { name: "Employee reports" });
    const sticky = tablist.closest(".sticky");
    expect(sticky).not.toBeNull();
    expect(sticky!.className).toContain("top-[var(--chrome-top,0px)]");
  });
});
