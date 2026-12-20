import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { UserProvider } from "@/contexts/UserContext";
import { ChatterProvider } from "@/contexts/ChatterContext";
import EmployeesTab from "@/components/settings/EmployeesTab";

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));

const ROSTER = [
  ...Array.from({ length: 12 }, (_, k) => ({ name: `Staff ${String(k).padStart(2, "0")}`, active: true })),
  ...Array.from({ length: 12 }, (_, k) => ({ name: `Temp ${String(k).padStart(2, "0")}`, active: false })),
].map(({ name, active }, i) => ({
  id: i + 1, display_name: name, color: "#777777", is_active: active, chatter_id: `c${i + 1}`,
  username: `u${i + 1}`, account_ids: null, group_id: null,
}));

beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/auth/me") return jsonRes({ user_id: "u1", username: "ownerone" });
    if (url === "/chatter/me") return jsonRes({ detail: "no" }, 401);
    if (url === "/admin/employees?include_disabled=true") return jsonRes({ employees: ROSTER });
    if (url === "/admin/accounts") return jsonRes({ accounts: [], active_account_id: null });
    if (url === "/admin/settings/roles") return jsonRes({ tab: "roles", config: { roles: [] } });
    if (url === "/admin/chatters/invites") return jsonRes([]);
    if (url === "/admin/employee-groups") return jsonRes({ groups: [] });
    return jsonRes({ detail: "unmocked" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const names = () => [...document.querySelectorAll("tr[data-employee]")].map((r) => r.getAttribute("data-employee"));
const pager = () => screen.getByRole("navigation", { name: "Pagination" });
const currentPage = () =>
  within(pager()).getAllByRole("button").find((b) => b.getAttribute("aria-current") === "page")?.textContent;

describe("EmployeesTab paging", () => {
  it("a filter change on page 2 goes back to page 1", async () => {
    renderWithProviders(<UserProvider><ChatterProvider><EmployeesTab /></ChatterProvider></UserProvider>);
    await waitFor(() => expect(names()).toHaveLength(10));
    expect(pager()).toHaveTextContent("Total: 24 employees");
    expect(screen.getByText(/active · \d+ total/)).toHaveTextContent("12 active · 24 total");

    fireEvent.click(within(pager()).getByRole("button", { name: "Page 2" }));
    expect(currentPage()).toBe("2");
    expect(names()[0]).toBe("Staff 10");

    const status = screen.getByRole("combobox", { name: "By status" });
    fireEvent.click(status);
    fireEvent.click(within(document.getElementById(status.getAttribute("aria-controls")!)!).getByRole("option", { name: "Activated" }));

    expect(pager()).toHaveTextContent("Total: 12 employees");
    expect(screen.getByText(/active · \d+ total/)).toHaveTextContent("12 active · 12 total");
    expect(currentPage()).toBe("1");
    expect(names()).toEqual(Array.from({ length: 10 }, (_, k) => `Staff ${String(k).padStart(2, "0")}`));
  });
});

describe("EmployeesTab filter bar", () => {
  it("has a primary Search beside Reset that applies the form, and shows Group from desktop widths", async () => {
    renderWithProviders(<UserProvider><ChatterProvider><EmployeesTab /></ChatterProvider></UserProvider>);
    await waitFor(() => expect(names()).toHaveLength(10));
    const form = screen.getByRole("search", { name: "Employee filters" });
    const buttons = within(form).getAllByRole("button").filter((b) => ["Search", "Reset"].includes(b.textContent ?? ""));
    expect(buttons.map((b) => [b.textContent, b.getAttribute("type")])).toEqual([["Search", "submit"], ["Reset", "button"]]);
    const name = within(form).getByRole("textbox", { name: "By employee" });
    fireEvent.change(name, { target: { value: "  Temp 03  " } });
    fireEvent.click(within(form).getByRole("button", { name: "Search" }));
    expect(name).toHaveValue("Temp 03");
    expect(names()).toEqual(["Temp 03"]);
    fireEvent.click(within(form).getByRole("button", { name: "Reset" }));
    expect(name).toHaveValue("");
    expect(names()).toHaveLength(10);
    expect(screen.getByRole("columnheader", { name: "Group" })).toHaveClass("lg:table-cell");
    expect(screen.getByRole("columnheader", { name: "Group" })).not.toHaveClass("2xl:table-cell");
  });
});
