import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { UserProvider } from "@/contexts/UserContext";
import RoleSettingsTab, { filterRoles } from "@/components/settings/RoleSettingsTab";
import type { PermissionRole } from "@/components/settings/PermissionEditor";
import { FANSLY_PAGES, FANVUE_PAGES, PRIVACY_PAGES, SIDEBAR } from "@/lib/nav";
import { CARD_PERMISSIONS, REVENUE_CARD_KEYS } from "@/lib/dashboardCards";
import { PAGE_ACTIONS } from "@/lib/permissionActions";
import { permissionTabs, tabPageHrefs } from "@/components/settings/permissionEditorState";

let mockChatter: { owners: { username: string }[] } | null = null;
vi.mock("@/contexts/ChatterContext", () => ({ useOptionalChatter: () => ({ chatter: mockChatter }) }));

type Call = { method: string; url: string; body: unknown };

let fetchMock: ReturnType<typeof vi.fn>;
let getReply: () => Response;

function calls(): Call[] {
  return fetchMock.mock.calls.map(([url, init]) => ({
    method: (init?.method ?? "GET") as string,
    url: String(url),
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  }));
}
const puts = () => calls().filter((c) => c.method === "PUT");

const HREFS: string[] = [];
for (const n of SIDEBAR) {
  if ("divider" in n) continue;
  for (const l of "children" in n ? n.children : [n]) if (!l.permission) HREFS.push(l.href);
}
HREFS.push(...FANSLY_PAGES.map((p) => p.href), ...FANVUE_PAGES.map((p) => p.href), ...PRIVACY_PAGES.map((p) => p.href));
const pages = (allowed: boolean) => Object.fromEntries(HREFS.map((h) => [h, allowed]));
const actions = (allowed: boolean) => Object.fromEntries(Object.keys(PAGE_ACTIONS).map((k) => [k, allowed]));
const cards = (allowed: boolean) => Object.fromEntries(Object.keys(CARD_PERMISSIONS).map((k) => [k, allowed]));
/** The built-ins: every page but My Automations, which a chatter gets only from a role storing it ticked. */
const MY_AUTOMATIONS = ["/growth/auto-post", "/growth/auto-story", "/growth/auto-mass", "/growth/auto-reply", "/growth/auto-funnel", "/growth/gen-info"];
const builtIn = () => ({ ...pages(true), ...Object.fromEntries(MY_AUTOMATIONS.map((h) => [h, false])) });
const OWNER = { id: "owner", name: "Owner", description: "", permissions: builtIn(), scope: "all" };
const ADMIN = { id: "admin", name: "Admin", description: "", permissions: builtIn(), scope: "all" };
const PLATFORM_PAGES = [...FANSLY_PAGES, ...FANVUE_PAGES, ...PRIVACY_PAGES];
const only = (hrefs: string[]) => ({
  ...pages(false),
  ...Object.fromEntries([...hrefs, ...PLATFORM_PAGES.filter((p) => hrefs.includes(p.of)).map((p) => p.href)].map((h) => [h, true])),
});
const CHATTING = [
  "/messages-pro", "/of-manager/messages", "/of-manager/notifications", "/growth/scripts", "/growth/get-to-know-fans",
];
const DEFAULT_ROLES = [
  {
    id: "team-leader", name: "Team Leader", description: "", scope: "subordinates",
    permissions: only([
      "/", ...CHATTING, "/growth/smart-messages", "/of-manager/home", "/of-manager/vault", "/creators",
      "/creators/proxy", "/creators/leaks", "/employees", "/employees/shifts", "/analytics/creator-reports",
      "/analytics/employee-reports", "/analytics/message-dashboard", "/analytics/sales-records",
    ]),
  },
  { id: "chatter", name: "Chatter", description: "", scope: "team",
    permissions: {
      ...only(["/", ...CHATTING, "/analytics/employee-reports"]), ...Object.fromEntries(REVENUE_CARD_KEYS.map((k) => [k, false])),
      "/analytics/employee-reports#reassign-sales": false,
      "/analytics/employee-reports#manage-report-data": false,
      "/analytics/employee-reports#export": false,
    } },
  {
    id: "creator", name: "Creator", description: "", scope: "self",
    permissions: only([
      "/of-manager/home", "/of-manager/new-post", "/of-manager/vault", "/of-manager/queue",
      "/of-manager/collections", "/of-manager/collections/bookmarks/all", "/of-manager/profile", "/of-manager/release-forms",
      "/growth/vault-pro",
    ]),
  },
];
/** The five built-ins' names, in list order. */
const BUILT_IN_NAMES = ["Owner", "Admin", "Team Leader", "Chatter", "Creator"];
/** Their display-only descriptions while none is stored. */
const BUILT_IN_DESCRIPTIONS = [
  "Full access; owns the Agency", "Full access to every page", "Chatting, creators, employees and reports for their team",
  "Dashboard and chatting pages, own chats only", "OF Manager pages: posts, vault, queue, profile",
];
const ALPHA = { id: "role-alpha", name: "Alpha Role", description: "Stored", permissions: { "/": false }, scope: "self" };
const BETA = {
  id: "role-beta", name: "Beta Role", description: "",
  permissions: { "/": true, "/growth/scripts": true, "/stale-page": true }, scope: "self",
};

const ROSTER = [
  { id: 1, display_name: "Alpha One", color: "#a78bfa", is_active: true, chatter_id: "c1" },
  { id: 2, display_name: "Beta Two", color: "#60a5fa", is_active: true, chatter_id: "c2" },
  { id: 3, display_name: "Gamma Three", color: "#34d399", is_active: false, chatter_id: "c3" },
];

beforeEach(() => {
  getReply = () => jsonRes({ tab: "roles", config: {} });
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/auth/me") return jsonRes({ user_id: "u1", username: "alphaone" });
    if (url === "/admin/employees?include_disabled=true") return jsonRes({ employees: ROSTER });
    if (url === "/admin/employees?include_disabled=false") {
      return jsonRes({ employees: ROSTER.filter((e) => e.is_active) });
    }
    if (url === "/admin/settings/roles" && method === "GET") return getReply();
    if (url === "/admin/settings/roles" && method === "PUT") {
      return jsonRes({ tab: "roles", config: JSON.parse(String(init?.body)) });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  mockChatter = null;
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function mount() {
  return renderWithProviders(
    <UserProvider>
      <RoleSettingsTab />
    </UserProvider>,
  );
}

const addRole = () => screen.getByRole("button", { name: "Add role" });
const rows = () =>
  within(screen.getByRole("table", { name: "Roles" })).getAllByRole("row").slice(1)
    .map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));

async function fillAddRole(name: string, description = "") {
  await waitFor(() => expect(addRole()).toBeEnabled());
  fireEvent.click(addRole());
  const dialog = screen.getByRole("dialog", { name: "Add role" });
  fireEvent.change(within(dialog).getByLabelText("Role Name"), { target: { value: name } });
  fireEvent.change(within(dialog).getByLabelText("Description"), { target: { value: description } });
  return within(dialog).getByRole("button", { name: "Submit" });
}

async function rosterLoaded() {
  await waitFor(() => expect(calls().some((c) => c.url === "/admin/employees?include_disabled=false")).toBe(true));
  await new Promise((r) => setTimeout(r, 20));
}

async function openEdit(name: string) {
  await waitFor(() => expect(addRole()).toBeEnabled());
  const row = within(screen.getByRole("table", { name: "Roles" })).getByRole("cell", { name }).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Edit" }));
  return within(screen.getByRole("dialog", { name: "Edit role" }));
}

async function openPermissions(name: string) {
  await waitFor(() => expect(addRole()).toBeEnabled());
  const row = within(screen.getByRole("table", { name: "Roles" })).getByRole("cell", { name }).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "Set permissions" }));
  expect(screen.getByRole("heading", { name: `Set permissions for ${name}` })).toBeInTheDocument();
}

const NOT_ENFORCED = "Saved for your organization; not enforced until Enforce role permissions is on.";
async function enforceSwitch() {
  const s = await screen.findByRole("switch", { name: "Enforce role permissions" });
  await waitFor(() => expect(s).toBeEnabled());
  return s;
}

describe("RoleSettingsTab", () => {
  it("with an empty blob lists the five built-ins with Users column, greys Owner/Admin actions and built-in Delete, and shows no not-enforced note", async () => {
    mount();
    expect(screen.getByRole("heading", { name: "Role Settings" })).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Roles" })).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Role", "Description", "Users", "Status", "Operations"]);
    await waitFor(() => expect(addRole()).toBeEnabled());
    await waitFor(() => expect(rows()[0][2]).toBe("alphaone"));
    await rosterLoaded();
    const users = ["alphaone", "", "", "Alpha One, Beta Two", ""];
    expect(rows()).toEqual(BUILT_IN_NAMES.map((n, i) => [n, BUILT_IN_DESCRIPTIONS[i], users[i], "", "Set permissionsEditDelete"]));
    const tableRows = within(screen.getByRole("table", { name: "Roles" })).getAllByRole("row").slice(1);
    for (const [idx, row] of tableRows.entries()) {
      const ops = within(row).getAllByRole("cell")[4];
      const btns = within(ops).getAllByRole("button");
      expect(btns.map((b) => b.textContent)).toEqual(["Set permissions", "Edit", "Delete"]);
      if (idx < 2) {
        btns.forEach((b) => expect(b).toBeDisabled());
      } else {
        expect(btns[0]).toBeEnabled();
        expect(btns[1]).toBeEnabled();
        expect(btns[2]).toBeDisabled();
      }
    }
    expect(screen.queryByText(NOT_ENFORCED)).toBeNull();
    expect(screen.queryByText(/learn more/i)).toBeNull();
  });

  it("shows assigned active employees in the Users column and a dash for blank custom descriptions", async () => {
    getReply = () => jsonRes({
      tab: "roles",
      config: { roles: [ALPHA, BETA], assignments: { "1": "role-alpha", "2": "role-alpha", "3": "role-beta" } },
    });
    mount();
    await rosterLoaded();
    await waitFor(() => expect(rows().find((r) => r[0] === "Alpha Role")?.[2]).toBe("Alpha One, Beta Two"));
    expect(rows().find((r) => r[0] === "Beta Role")?.slice(0, 3)).toEqual(["Beta Role", "-", ""]);
  });

  it("lists an unassigned employee under the default Chatter role", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA], assignments: { "1": "role-alpha" } } });
    mount();
    await rosterLoaded();
    await waitFor(() => expect(rows().find((r) => r[0] === "Chatter")?.[2]).toBe("Beta Two"));
    expect(rows().find((r) => r[0] === "Alpha Role")?.[2]).toBe("Alpha One");
  });

  it("an employee viewer sees the agency owner's name under Owner, not their own", async () => {
    mockChatter = { owners: [{ username: "bossowner" }] };
    const base = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url === "/auth/me" ? jsonRes({ detail: "not logged in" }, 401) : base(url, init));
    mount();
    await rosterLoaded();
    await waitFor(() => expect(rows()[0][2]).toBe("bossowner"));
  });

  it("adding \"Alpha Role\" sends one PUT of every role, the new one deny-all with scope self, and closes the modal", async () => {
    mount();
    const submit = await fillAddRole("Alpha Role", "Synthetic description");
    vi.spyOn(Date, "now").mockReturnValue(1760000000000);
    fireEvent.click(submit);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts()).toEqual([{
      method: "PUT",
      url: "/admin/settings/roles",
      body: {
        roles: [OWNER, ADMIN, ...DEFAULT_ROLES, {
          id: "role-mgj6k3cw", name: "Alpha Role", description: "Synthetic description",
          permissions: pages(false), scope: "self",
        }],
      },
    }]);
    expect(OWNER.permissions).toMatchObject({ "/": true, "/of-manager/home": true, "/employees": true });
    expect(ADMIN.permissions).toMatchObject({ "/growth/smart-messages": true, "/growth/auto-mass": false });
    expect(Object.keys(OWNER.permissions)).not.toContain("/automations");
    expect(Object.keys(OWNER.permissions)).not.toContain("/settings");
    await waitFor(() => expect(rows().map((r) => r[0])).toEqual([...BUILT_IN_NAMES, "Alpha Role"]));
  });

  it("keeps Submit disabled for a blank name or one repeating a role in another case, and enables it for a fresh name", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA] } });
    mount();
    const submit = await fillAddRole("");
    expect(submit).toBeDisabled();
    const name = screen.getByLabelText("Role Name");
    for (const dup of ["owner", "ALPHA ROLE", "  "]) {
      fireEvent.change(name, { target: { value: dup } });
      expect(submit).toBeDisabled();
    }
    fireEvent.change(name, { target: { value: "Beta Role" } });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(puts()).toHaveLength(1));
  });

  it("keeps a stored unknown key, stored assignments and a stored built-in, and lists the built-ins first", async () => {
    const owner = { ...OWNER, description: "Stored owner", permissions: { "/": false } };
    const stored = { roles: [ALPHA, owner], assignments: { "7": "role-alpha" }, extra_key: 1 };
    getReply = () => jsonRes({ tab: "roles", config: stored });
    mount();
    await waitFor(() => expect(rows().map((r) => r[0])).toEqual([...BUILT_IN_NAMES, "Alpha Role"]));
    await waitFor(() => expect(rows()[0][2]).toBe("alphaone"));
    expect(rows()[0]).toEqual(["Owner", "Stored owner", "alphaone", "", "Set permissionsEditDelete"]);
    const submit = await fillAddRole("Beta Role");
    vi.spyOn(Date, "now").mockReturnValue(1760000000000);
    fireEvent.click(submit);

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({
      ...stored,
      roles: [owner, ADMIN, ...DEFAULT_ROLES, ALPHA, {
        id: "role-mgj6k3cw", name: "Beta Role", description: "", permissions: pages(false), scope: "self",
      }],
    });
  });

  it("Edit on a stored custom role is pre-filled; a new name and description Submit as one PUT, the role kept in place with its id", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA] } });
    mount();
    const dialog = await openEdit("Alpha Role");
    const name = dialog.getByLabelText("Role Name");
    expect(name).toHaveValue("Alpha Role");
    expect(name).toBeEnabled();
    expect(dialog.getByLabelText("Description")).toHaveValue("Stored");
    fireEvent.change(name, { target: { value: "Gamma Three" } });
    fireEvent.change(dialog.getByLabelText("Description"), { target: { value: "Renamed" } });
    fireEvent.click(dialog.getByRole("button", { name: "Submit" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts()).toEqual([{
      method: "PUT",
      url: "/admin/settings/roles",
      body: { roles: [OWNER, ADMIN, ...DEFAULT_ROLES, { ...ALPHA, name: "Gamma Three", description: "Renamed" }, BETA] },
    }]);
    await waitFor(() => expect(rows().map((r) => r[0])).toEqual([...BUILT_IN_NAMES, "Gamma Three", "Beta Role"]));
  });

  it("Edit on Team Leader shows Role Name disabled and still saves a new description under the name Team Leader", async () => {
    mount();
    const dialog = await openEdit("Team Leader");
    expect(dialog.getByLabelText("Role Name")).toHaveValue("Team Leader");
    expect(dialog.getByLabelText("Role Name")).toBeDisabled();
    fireEvent.change(dialog.getByLabelText("Description"), { target: { value: "Leads the floor" } });
    fireEvent.click(dialog.getByRole("button", { name: "Submit" }));

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({
      roles: [OWNER, ADMIN, { ...DEFAULT_ROLES[0], description: "Leads the floor" }, DEFAULT_ROLES[1], DEFAULT_ROLES[2]],
    });
  });

  it("renaming a custom role to another role's name in another case keeps Submit disabled; its own name enables it", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA] } });
    mount();
    const dialog = await openEdit("Alpha Role");
    const submit = dialog.getByRole("button", { name: "Submit" });
    expect(submit).toBeEnabled();
    const name = dialog.getByLabelText("Role Name");
    for (const dup of ["beta role", "ADMIN"]) {
      fireEvent.change(name, { target: { value: dup } });
      expect(submit).toBeDisabled();
    }
    fireEvent.change(name, { target: { value: "ALPHA ROLE" } });
    expect(submit).toBeEnabled();
  });

  it("Set Permissions on the built-in Team Leader shows My Automations unticked and Dashboard ticked", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [] } });
    mount();
    await openPermissions("Team Leader");
    fireEvent.click(screen.getByRole("button", { name: "Expand My Automations" }));
    fireEvent.click(screen.getByRole("button", { name: "Expand My AI Chatter" }));
    for (const label of ["Auto Post", "Auto Story", "Auto Mass", "Auto-reply", "Auto Funnel"]) {
      expect(screen.getByRole("checkbox", { name: label })).not.toBeChecked();
    }
    expect(screen.getByRole("checkbox", { name: "Dashboard" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Messages Pro" })).toBeChecked();
  });

  it("Set Permissions on a stored custom role, Dashboard off and Self and subordinates, Save sends one PUT with every page explicit", async () => {
    const GENERAL = new Set(tabPageHrefs(permissionTabs().find((t) => t.tab === "General")!));
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA] } });
    mount();
    await openPermissions("Beta Role");
    fireEvent.click(screen.getByRole("checkbox", { name: "Dashboard" }));
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "All data permissions" })).getByRole("radio", { name: "Self and subordinates" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.getByRole("table", { name: "Roles" })).toBeInTheDocument());
    expect(puts()).toEqual([{
      method: "PUT",
      url: "/admin/settings/roles",
      body: {
        roles: [OWNER, ADMIN, ...DEFAULT_ROLES, ALPHA, {
          ...BETA,
          permissions: { ...pages(false), ...actions(true), ...cards(true), "/growth/scripts": true, "/stale-page": true },
          scope: "subordinates",
          scopes: Object.fromEntries(HREFS.map((h) => [h, GENERAL.has(h) ? "subordinates" : "self"])),
        }],
      },
    }]);
  });

  it("Back after a toggle sends no PUT, and reopening shows the stored values", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA] } });
    mount();
    await openPermissions("Beta Role");
    fireEvent.click(screen.getByRole("checkbox", { name: "Dashboard" }));
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "All data permissions" })).getByRole("radio", { name: "All data" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("table", { name: "Roles" })).toBeInTheDocument();

    await openPermissions("Beta Role");
    expect(screen.getByRole("checkbox", { name: "Dashboard" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Messages Pro" })).not.toBeChecked();
    expect(within(screen.getByRole("radiogroup", { name: "All data permissions" })).getByRole("radio", { name: "Data about self" })).toBeChecked();
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toEqual([]);
  });

  it("a failed Save PUT keeps the editor open and shows the error", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA] } });
    const served = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>;
    let answer!: () => void;
    const held = new Promise<void>((r) => { answer = r; });
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method !== "PUT") return served(url, init);
      await held;
      return jsonRes({ detail: "roles save boom" }, 500);
    });
    mount();
    await openPermissions("Beta Role");
    const save = screen.getByRole("button", { name: "Save" });
    fireEvent.click(save);
    await waitFor(() => expect(save).toBeDisabled());
    fireEvent.click(save);
    answer();

    expect(await screen.findByRole("alert")).toHaveTextContent("roles save boom");
    expect(screen.getByRole("heading", { name: "Set permissions for Beta Role" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Roles" })).toBeNull();
    expect(puts()).toHaveLength(1);
  });

  it("a failed GET leaves \"+ Add Role\" and every Edit disabled, shows Retry and sends no PUT; a good Retry enables them", async () => {
    getReply = () => jsonRes({ detail: "boom" }, 500);
    mount();
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(addRole()).toBeDisabled();
    const edits = () => within(screen.getByRole("table", { name: "Roles" })).getAllByRole("button", { name: "Edit" });
    const setPerms = () => within(screen.getByRole("table", { name: "Roles" })).getAllByRole("button", { name: "Set permissions" });
    expect(edits()).toHaveLength(5);
    edits().forEach((b) => expect(b).toBeDisabled());
    expect(setPerms()).toHaveLength(5);
    setPerms().forEach((b) => expect(b).toBeDisabled());
    fireEvent.click(addRole());
    fireEvent.click(edits()[0]);
    fireEvent.click(setPerms()[0]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("table", { name: "Roles" })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toEqual([]);

    getReply = () => jsonRes({ tab: "roles", config: {} });
    fireEvent.click(retry);
    await waitFor(() => expect(addRole()).toBeEnabled());
    edits().slice(0, 2).forEach((b) => expect(b).toBeDisabled());
    edits().slice(2).forEach((b) => expect(b).toBeEnabled());
    setPerms().slice(0, 2).forEach((b) => expect(b).toBeDisabled());
    setPerms().slice(2).forEach((b) => expect(b).toBeEnabled());
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(puts()).toEqual([]);
  });

  it("has no Employee roles table or Save: it links to Employees, where roles are assigned", async () => {
    mount();
    await waitFor(() => expect(addRole()).toBeEnabled());
    expect(screen.queryByRole("heading", { name: "Employee roles" })).toBeNull();
    expect(screen.queryByRole("table", { name: "Employee roles" })).toBeNull();
    expect(screen.queryAllByRole("combobox").map((c) => c.getAttribute("aria-label"))).toEqual(["By status"]);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.getByRole("link", { name: "Employees" })).toHaveAttribute("href", "/employees");
  });

  it("Cancel closes the role modal and saves nothing", async () => {
    mount();
    await fillAddRole("Never Saved");
    fireEvent.click(within(screen.getByRole("dialog", { name: "Add role" })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts()).toEqual([]);
  });

  const deleteRole = async (name: string) => {
    await waitFor(() => expect(addRole()).toBeEnabled());
    const row = within(screen.getByRole("table", { name: "Roles" })).getByRole("cell", { name }).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
  };

  it("Delete on a role an Employee holds is refused, as Infloww refuses it, and sends no PUT", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, BETA], assignments: { "9": "role-alpha" } } });
    const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
    const confirm = vi.spyOn(window, "confirm");
    mount();
    await deleteRole("Alpha Role");

    expect(alert).toHaveBeenCalledWith("This role is in use and cannot be deleted. Give its Employees another role first.");
    expect(confirm).not.toHaveBeenCalled();
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toEqual([]);
  });

  it("Delete on a role no Employee holds confirms, then saves the roles without it and the assignments unchanged", async () => {
    const stored = { roles: [ALPHA, BETA], assignments: { "1": "role-alpha" } };
    getReply = () => jsonRes({ tab: "roles", config: stored });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    mount();
    await deleteRole("Beta Role");

    expect(confirm).toHaveBeenCalledWith('Delete the role "Beta Role"?');
    await waitFor(() => expect(puts()).toHaveLength(1));
    const body = puts()[0].body as { roles: { id: string }[]; assignments: unknown };
    expect(body.roles.map((r) => r.id)).toEqual(["owner", "admin", "team-leader", "chatter", "creator", "role-alpha"]);
    expect(body.assignments).toEqual({ "1": "role-alpha" });
  });

  it("a custom role's Status switch saves disabled at once, confirming when an active Employee holds it; built-ins stay on", async () => {
    const stored = { roles: [ALPHA, BETA], assignments: { "2": "role-beta" } };
    getReply = () => jsonRes({ tab: "roles", config: stored });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    mount();
    await waitFor(() => expect(screen.getByRole("switch", { name: "Alpha Role status" })).toBeEnabled());
    expect(screen.getByRole("switch", { name: "Owner status" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "Owner status" })).toHaveAttribute("aria-checked", "true");

    fireEvent.click(screen.getByRole("switch", { name: "Alpha Role status" }));
    expect(confirm).not.toHaveBeenCalled();
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ ...stored, roles: [OWNER, ADMIN, ...DEFAULT_ROLES, { ...ALPHA, disabled: true }, BETA] });

    await waitFor(() => expect(screen.getByRole("switch", { name: "Beta Role status" })).toBeEnabled());
    fireEvent.click(screen.getByRole("switch", { name: "Beta Role status" }));
    expect(confirm).toHaveBeenCalledWith('Disable the role "Beta Role"? 1 active Employee holds it and will be refused every page.');
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(await screen.findByText(/1 active Employee holds a role granting no page/)).toBeInTheDocument();
  });

  it("a built-in role stored disabled still reads on, as the Relay ignores it", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [{ ...ADMIN, disabled: true }], assignments: {} } });
    mount();
    await waitFor(() => expect(screen.getByRole("switch", { name: "Admin status" })).toHaveAttribute("aria-checked", "true"));
  });

  describe("Enforce role permissions", () => {
    it("is on by default, as the Relay reads a never-stored switch, with no note", async () => {
      mount();
      expect(await enforceSwitch()).toHaveAttribute("aria-checked", "true");
      expect(screen.queryByText(NOT_ENFORCED)).toBeNull();
    });

    it("turning it on confirms with the count of active Employees whose role grants no page, then saves enforce and drops the note",
      async () => {
        const stored = {
          enforce: false, roles: [ALPHA], assignments: { "1": "role-gone", "2": "role-alpha", "3": "role-alpha" },
        };
        getReply = () => jsonRes({ tab: "roles", config: stored });
        const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
        mount();
        await rosterLoaded();
        fireEvent.click(await enforceSwitch());

        expect(confirm).toHaveBeenCalledTimes(1);
        expect(confirm.mock.calls[0][0]).toContain("2 active Employees hold a role granting no page and will be refused every page");
        await waitFor(() => expect(puts()).toHaveLength(1));
        expect(puts()[0].body).toEqual({ ...stored, enforce: true });
        await waitFor(() => expect(screen.getByRole("switch", { name: "Enforce role permissions" }))
          .toHaveAttribute("aria-checked", "true"));
        expect(screen.queryByText(NOT_ENFORCED)).toBeNull();
      });

    it("names one Employee in the singular; an unassigned one reads as Chatter, which grants pages", async () => {
      getReply = () =>
        jsonRes({ tab: "roles", config: { enforce: false, roles: [ALPHA], assignments: { "1": "role-alpha" } } });
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      mount();
      await rosterLoaded();
      fireEvent.click(await enforceSwitch());
      expect(confirm.mock.calls[0][0]).toContain("1 active Employee holds a role granting no page and will be refused every page");
    });

    it("turning it on with every active Employee granted a page asks nothing", async () => {
      getReply = () => jsonRes({ tab: "roles", config: { enforce: false, assignments: { "1": "admin" } } });
      const confirm = vi.spyOn(window, "confirm");
      mount();
      await rosterLoaded();
      fireEvent.click(await enforceSwitch());
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(confirm).not.toHaveBeenCalled();
      expect(puts()[0].body).toEqual({ roles: [], enforce: true, assignments: { "1": "admin" } });
    });

    it("while on, a warning counts the active Employees whose role grants no page; none, no warning", async () => {
      getReply = () => jsonRes({
        tab: "roles", config: { roles: [ALPHA], assignments: { "1": "role-alpha", "2": "role-gone", "3": "role-alpha" } },
      });
      mount();
      await rosterLoaded();
      expect(await screen.findByText("2 active Employees hold a role granting no page and are refused every page."))
        .toBeInTheDocument();
      cleanup();
      getReply = () => jsonRes({ tab: "roles", config: { assignments: { "1": "admin" } } });
      mount();
      await rosterLoaded();
      expect(screen.queryByText(/a role granting no page/)).toBeNull();
    });

    it("declining the confirm saves nothing and leaves it off", async () => {
      getReply = () => jsonRes({ tab: "roles", config: { enforce: false, roles: [ALPHA], assignments: { "1": "role-alpha" } } });
      vi.spyOn(window, "confirm").mockReturnValue(false);
      mount();
      const sw = await enforceSwitch();
      fireEvent.click(sw);
      expect(sw).toHaveAttribute("aria-checked", "false");
      expect(screen.getByText(NOT_ENFORCED)).toBeInTheDocument();
      expect(puts()).toEqual([]);
    });

    it("stored on, it shows no note; turning it off saves at once with no confirm and brings the note back", async () => {
      const stored = { enforce: true, roles: [ALPHA], assignments: { "1": "role-alpha" } };
      getReply = () => jsonRes({ tab: "roles", config: stored });
      const confirm = vi.spyOn(window, "confirm");
      mount();
      const sw = await enforceSwitch();
      expect(sw).toHaveAttribute("aria-checked", "true");
      expect(screen.queryByText(NOT_ENFORCED)).toBeNull();
      fireEvent.click(sw);

      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(confirm).not.toHaveBeenCalled();
      expect(puts()[0].body).toEqual({ ...stored, enforce: false });
      expect(await screen.findByText(NOT_ENFORCED)).toBeInTheDocument();
    });
  });
});

describe("Role filters", () => {
  const OFF = { ...BETA, disabled: true };
  it("filterRoles matches name case-insensitively and splits Active/Disabled by the status switch", () => {
    const all = [ALPHA, OFF] as PermissionRole[];
    expect(filterRoles(all, { name: " alpha ", status: "all" })).toEqual([ALPHA]);
    expect(filterRoles(all, { name: "", status: "disabled" })).toEqual([OFF]);
    expect(filterRoles(all, { name: "", status: "active" })).toEqual([ALPHA]);
    expect(filterRoles(all, { name: "", status: "all" })).toEqual(all);
  });

  it("By role narrows the table, Reset brings every role back, and the Add role button carries a plus icon", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA, OFF] } });
    mount();
    await waitFor(() => expect(rows().map((r) => r[0])).toContain("Beta Role"));
    expect(addRole().querySelector("svg.lucide-plus")).not.toBeNull();
    const search = screen.getByRole("search", { name: "Role filters" });
    fireEvent.change(within(search).getByLabelText("By role"), { target: { value: "beta" } });
    expect(rows().map((r) => r[0])).toEqual(["Beta Role"]);
    const pick = (name: string) => {
      const status = within(search).getByRole("combobox", { name: "By status" });
      fireEvent.click(status);
      fireEvent.click(within(document.getElementById(status.getAttribute("aria-controls")!)!).getByRole("option", { name }));
    };
    pick("Active");
    expect(rows()).toEqual([]);
    pick("All");
    expect(rows().map((r) => r[0])).toEqual(["Beta Role"]);
    expect(within(search).getByLabelText("By role")).toHaveValue("beta");
    fireEvent.click(within(search).getByRole("button", { name: "Reset" }));
    expect(rows().map((r) => r[0])).toEqual([...BUILT_IN_NAMES, "Alpha Role", "Beta Role"]);
  });

  it("Add role Radix dialog uses z-50 overlay and z-[51] content", async () => {
    getReply = () => jsonRes({ tab: "roles", config: { roles: [ALPHA] } });
    mount();
    await waitFor(() => expect(addRole()).not.toBeDisabled());
    fireEvent.click(addRole());
    const dialog = await screen.findByRole("dialog", { name: "Add role" });
    expect(dialog.className).toContain("z-[51]");
    const overlay = dialog.previousElementSibling as HTMLElement;
    expect(overlay.className).toContain("z-50");
  });
});
