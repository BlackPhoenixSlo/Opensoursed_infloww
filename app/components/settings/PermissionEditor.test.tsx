import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";
import PermissionEditor, {
  optInNote,
  PAGE_HREFS,
  permissionTabs,
  PLATFORM_TABS,
  type PermissionRole,
} from "@/components/settings/PermissionEditor";
import { FANSLY_PAGES, FANVUE_PAGES, PRIVACY_PAGES, SIDEBAR, type NavGroup, type NavNode } from "@/lib/nav";
import { CARD_PERMISSIONS, pageCards } from "@/lib/dashboardCards";
import { PAGE_ACTIONS } from "@/lib/permissionActions";

const ALL: string[] = [];
for (const n of SIDEBAR) {
  if ("divider" in n) continue;
  for (const l of "children" in n ? n.children : [n]) if (!l.permission) ALL.push(l.href);
}
ALL.push(
  ...FANSLY_PAGES.map((p) => p.href),
  ...FANVUE_PAGES.map((p) => p.href),
  ...PRIVACY_PAGES.map((p) => p.href),
);
const groupOf = (nodes: NavNode[], label: string) =>
  nodes.find((n): n is NavGroup => "children" in n && n.label === label)!;
const childHrefs = (label: string) => groupOf(SIDEBAR, label).children.filter((c) => !c.permission).map((c) => c.href);

const ROLE: PermissionRole = { id: "role-alpha", name: "Alpha Role", description: "", permissions: {}, scope: "self" };

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderEditor(canSave = true, role: PermissionRole = ROLE) {
  const onSave = vi.fn();
  const onBack = vi.fn();
  renderWithProviders(<PermissionEditor role={role} onSave={onSave} onBack={onBack} canSave={canSave} />);
  return { onSave, onBack };
}

function expandAllOnTab() {
  const btn = screen.queryByRole("button", { name: "Expand all groups" });
  if (btn) fireEvent.click(btn);
}

function pageHrefsOn(name: string): string[] {
  fireEvent.click(screen.getByRole("tab", { name }));
  expandAllOnTab();
  return screen
    .getAllByRole("checkbox")
    .map((c) => (c as HTMLInputElement).value)
    .filter((v) => v.startsWith("/") && !v.includes("#"));
}

describe("PermissionEditor", () => {
  it("renders 'Set permissions for {role}' header, platform tabs, three-column table, and no role-wide Data scope section", () => {
    renderEditor();
    expect(screen.getByRole("heading", { name: "Set permissions for Alpha Role" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([...PLATFORM_TABS]);
    const table = screen.getByRole("table", { name: "Role permissions" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Menus", "Function permissions", "Data permissions",
    ]);
    expect(screen.queryByRole("heading", { name: "Data scope" })).toBeNull();
    expect(within(screen.getByRole("radiogroup", { name: "All data permissions" })).getAllByRole("radio").map((r) => (r as HTMLInputElement).value)).toEqual([
      "all", "subordinates", "team", "self",
    ]);
  });

  it("shows General groups collapsed initially with '-' in function and data columns, and expands on click", () => {
    renderEditor();
    const table = screen.getByRole("table", { name: "Role permissions" });
    const growthBtn = screen.getByRole("button", { name: "Expand Growth" });
    expect(growthBtn).toHaveAttribute("aria-expanded", "false");
    const growthRow = growthBtn.closest("tr")!;
    expect(within(growthRow).getAllByRole("cell").slice(1).map((c) => c.textContent)).toEqual(["-", "-"]);
    expect(screen.queryByRole("checkbox", { name: "Smart lists" })).toBeNull();

    fireEvent.click(growthBtn);
    expect(screen.getByRole("button", { name: "Collapse Growth" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("checkbox", { name: "Smart lists" })).toBeInTheDocument();
    expect(within(table).getByRole("checkbox", { name: "Smart lists: View list" })).toBeChecked();
    expect(within(table).getByRole("checkbox", { name: "Smart lists: View list" })).toBeDisabled();
  });

  it("says My Automations and My AI Chatter are off for chatters until ticked, under those groups only", () => {
    renderEditor();
    const notes = screen.getAllByText(/^Off for chatters by default/);
    expect(notes.map((n) => [n.previousElementSibling?.textContent, n.textContent])).toEqual([
      ["My Automations", optInNote(["Welcome chat"])],
      ["My AI Chatter", optInNote([])],
    ]);
    expect(notes[0].textContent).toMatch(/^Off for chatters by default, except Welcome chat\. Tick/);
    expect(notes[1].textContent).toMatch(/^Off for chatters by default\. Tick/);
    expect(notes[0].getAttribute("title")).toBe("Inflowwww extra");
  });

  it("lists every PERMISSION_PAGES href exactly once across the five platform tabs", () => {
    renderEditor();
    const onlyFans = pageHrefsOn("OnlyFans");
    const fansly = pageHrefsOn("Fansly");
    const fanvue = pageHrefsOn("Fanvue");
    const privacy = pageHrefsOn("Privacy");
    const general = pageHrefsOn("General");
    expect(onlyFans).toEqual(childHrefs("OF Manager"));
    expect(fansly).toEqual(FANSLY_PAGES.map((p) => p.href));
    expect(fanvue).toEqual(FANVUE_PAGES.map((p) => p.href));
    expect(privacy).toEqual(PRIVACY_PAGES.map((p) => p.href));
    const union = [...general, ...onlyFans, ...fansly, ...fanvue, ...privacy];
    expect(union).toHaveLength(ALL.length);
    expect([...union].sort()).toEqual([...ALL].sort());
    expect(PAGE_HREFS).toEqual(ALL);
  });

  it("ticks independent Fansly, Fanvue and Privacy keys without toggling OnlyFans", () => {
    const { onSave } = renderEditor();
    fireEvent.click(screen.getByRole("tab", { name: "Fanvue" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Fanvue messages" }));
    fireEvent.click(screen.getByRole("tab", { name: "Fansly" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Lists" }));
    fireEvent.click(screen.getByRole("tab", { name: "Privacy" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Bank" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saved = onSave.mock.calls[0][0].permissions;
    expect(saved["/fanvue-manager/messages"]).toBe(true);
    expect(saved["/fansly-manager/lists"]).toBe(true);
    expect(saved["/privacy-manager/banco"]).toBe(true);
    expect(saved["/of-manager/messages"]).toBe(false);
    expect(saved["/of-manager/collections"]).toBe(false);
    expect(saved["/of-manager/bank"]).toBe(false);
  });

  it("supports tri-state group and All menus checkboxes", () => {
    const role = { ...ROLE, permissions: { "/employees": true } };
    renderEditor(true, role);
    const empGroup = screen.getByRole("checkbox", { name: "Employees" });
    expect(empGroup).toHaveAttribute("aria-checked", "mixed");
    expect(screen.getByRole("checkbox", { name: "All menus" })).toHaveAttribute("aria-checked", "mixed");

    fireEvent.click(empGroup);
    expect(empGroup).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Expand Employees" }));
    expect(screen.getByRole("checkbox", { name: "Manage employees" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Shift schedule" })).toBeChecked();
  });

  it("files a fake SIDEBAR's added Growth child under General's Growth group and excludes permission-aliased links", () => {
    const fake: NavNode[] = SIDEBAR.map((n) =>
      "children" in n && n.label === "Growth"
        ? {
            ...n,
            children: [
              ...n.children,
              { label: "Fake Growth Page", href: "/growth/fake" },
              { label: "Fake Child", href: "/growth/aliased", permission: "/messages-pro" },
            ],
          }
        : n,
    );
    fake.push({ label: "Fake Top Page", href: "/fake-top" });
    fake.push({ label: "Fake Top Aliased", href: "/fake-top-aliased", permission: "/messages-pro" });
    const tabs = permissionTabs(fake);
    const general = tabs.find((t) => t.tab === "General")!;
    const growth = general.entries.find((e) => e.kind === "group" && e.title === "Growth");
    expect(growth?.kind === "group" && growth.pages.map((p) => p.href)).toEqual([...childHrefs("Growth"), "/growth/fake"]);
    expect(general.entries.some((e) => e.kind === "page" && e.page.href === "/fake-top")).toBe(true);
    const all = tabs.flatMap((t) => t.entries.flatMap((e) => (e.kind === "page" ? [e.page.href] : e.pages.map((p) => p.href))));
    expect(all).not.toContain("/growth/aliased");
    expect(all).not.toContain("/fake-top-aliased");
  });

  it("lists Function permissions and Dashboard cards inline per row, disabled while page is off, and saves action keys", () => {
    const role: PermissionRole = { ...ROLE, permissions: { "/messages-pro": true, "/messages-pro#unsend": false } };
    const { onSave } = renderEditor(true, role);
    const unsend = screen.getByRole("checkbox", { name: "Messages Pro: Unsend messages" });
    const exportCsv = screen.getByRole("checkbox", { name: "Messages Pro: Export CSV" });
    expect(unsend).not.toBeChecked();
    expect(exportCsv).toBeChecked();
    expect(unsend).toBeEnabled();
    fireEvent.click(exportCsv);

    fireEvent.click(screen.getByRole("button", { name: "Expand Analytics" }));
    const salesExport = screen.getByRole("checkbox", { name: "Sales records: Export CSV" });
    expect(salesExport).toBeDisabled();
    expect(salesExport).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saved = onSave.mock.calls[0][0] as PermissionRole;
    const keys = Object.keys(PAGE_ACTIONS);
    for (const key of keys) expect(saved.permissions[key]).toBe(!/#(unsend|export)$/.test(key));
    expect(saved.permissions["/of-manager/messages#unsend"]).toBe(false);
    expect(Object.keys(saved.permissions).filter((k) => k.includes("#") && !(k in CARD_PERMISSIONS)).sort()).toEqual(keys.sort());
  });

  it("lists Dashboard cards inline, disabled while Dashboard is off, and saves stored false", () => {
    const role: PermissionRole = { ...ROLE, permissions: { "/": true, "/#card-earnings": false, "/#card-per-model": false } };
    const { onSave } = renderEditor(true, role);
    const cardBoxes = screen.getAllByRole("checkbox", { name: /^Dashboard: .* card$/ });
    expect(cardBoxes.map((c) => c.getAttribute("aria-label")))
      .toEqual(pageCards("/").map(([, label]) => `Dashboard: ${label} card`));
    const sales = screen.getByRole("checkbox", { name: "Dashboard: Employee sales card" });
    expect(sales).toBeChecked();
    fireEvent.click(sales);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saved = (onSave.mock.calls[0][0] as PermissionRole).permissions;
    expect(Object.fromEntries(Object.keys(CARD_PERMISSIONS).map((k) => [k, saved[k]]))).toEqual({
      "/#card-earnings": false, "/#card-employee-sales": false, "/#card-per-model": false,
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Dashboard" }));
    expect(sales).toBeDisabled();
  });

  it("sets per-row data scopes including team, and the All row sets every page of the tab", () => {
    const role: PermissionRole = {
      ...ROLE,
      permissions: { "/": true, "/messages-pro": true },
      scope: "self",
    };
    const { onSave } = renderEditor(true, role);
    const allGroup = screen.getByRole("radiogroup", { name: "All data permissions" });
    fireEvent.click(within(allGroup).getByRole("radio", { name: "Self and teammates (same Creators)" }));

    const dashGroup = screen.getByRole("radiogroup", { name: "Dashboard data permissions" });
    expect(within(dashGroup).getByRole("radio", { name: "Self and teammates (same Creators)" })).toBeChecked();
    fireEvent.click(within(dashGroup).getByRole("radio", { name: "All data" }));

    expect(within(allGroup).getByRole("radio", { name: "Self and teammates (same Creators)" })).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saved = onSave.mock.calls[0][0] as PermissionRole;
    expect(saved.scopes?.["/"]).toBe("all");
    expect(saved.scopes?.["/messages-pro"]).toBe("team");
    expect(saved.scope).toBe("team");
  });

  it("Back after a toggle calls onBack and sends nothing, and Save respects canSave", () => {
    const { onSave, onBack } = renderEditor(false);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Dashboard" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(onSave).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
