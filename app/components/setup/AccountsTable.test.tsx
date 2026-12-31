import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (original) => ({
  ...await original<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), delete: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn() },
}));

let chatterSession = false;
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ChatterContext")>()),
  useOptionalChatter: () => (chatterSession ? { chatter: { username: "fixture-chatter" } } : null),
}));

vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => (chatterSession ? null : { user: { user_id: "u1", username: "owner" }, loading: false }),
}));

import AccountsTable, { connectivity } from "@/components/setup/AccountsTable";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import PasteCurlCard from "@/components/setup/PasteCurlCard";
import AddCreatorModal from "@/components/setup/AddCreatorModal";
import { FANSLY_T } from "@/components/setup/FanslyPasteSessionCard";
import { relay, type AccountMeta } from "@/lib/relay";
const relayGet = relay.get as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayPatch = relay.patch as unknown as Mock;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  relayGet.mockReset();
  relayDelete.mockReset();
  relayPost.mockReset();
  relayPut.mockReset();
  relayPatch.mockReset();
  chatterSession = false;
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function pick(row: string, item: string) {
  fireEvent.click(screen.getByRole("button", { name: `More actions for ${row}` }));
  fireEvent.click(screen.getByRole("menuitem", { name: item }));
}

describe("AccountsTable delete — full per-account cache eviction", () => {
  it("hard-removes every per-account query for the dropped account and spares others", async () => {
    let accountsCalls = 0;
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        accountsCalls += 1;
        return Promise.resolve(
          accountsCalls === 1
            ? { accounts: [{ id: "acct-del" }, { id: "acct-keep" }], active_account_id: "acct-keep" }
            : { accounts: [{ id: "acct-keep" }], active_account_id: "acct-keep" },
        );
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
    relayDelete.mockResolvedValue({ ok: true });

    client.setQueryData(["chats", "model", "acct-del", null, null, null, 30], "del-chats");
    client.setQueryData(["chats", "model", "acct-keep", null, null, null, 30], "keep-chats");
    client.setQueryData(["chats", "all", "acct-del,acct-keep", null, null, null, 30], "combined-chats");
    client.setQueryData(["vault-media", "acct-del"], "del-vault");
    client.setQueryData(["vault-media", "acct-keep"], "keep-vault");
    client.setQueryData(["of-user", "acct-del", "fan1"], "del-ofuser");
    client.setQueryData(["fan", "acct-del", 12345], "del-fan");

    render(<AccountsTable onLink={vi.fn()} />, { wrapper });

    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: /^More actions for / })).toHaveLength(2),
    );

    pick("acct-del", "Delete");
    expect(relayDelete).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Delete creator" }));
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));

    await waitFor(() =>
      expect(relayDelete.mock.calls).toEqual([["/admin/accounts/acct-del"]]),
    );

    await waitFor(() => {
      expect(client.getQueryData(["chats", "model", "acct-del", null, null, null, 30])).toBeUndefined();
    });
    expect(client.getQueryData(["vault-media", "acct-del"])).toBeUndefined();
    expect(client.getQueryData(["of-user", "acct-del", "fan1"])).toBeUndefined();
    expect(client.getQueryData(["fan", "acct-del", 12345])).toBeUndefined();
    expect(client.getQueryData(["chats", "all", "acct-del,acct-keep", null, null, null, 30])).toBeUndefined();

    expect(client.getQueryData(["chats", "model", "acct-keep", null, null, null, 30])).toBe("keep-chats");
    expect(client.getQueryData(["vault-media", "acct-keep"])).toBe("keep-vault");

    await waitFor(() => expect(screen.queryByText("acct-del")).not.toBeInTheDocument());
    expect(screen.getAllByText("acct-keep").length).toBeGreaterThanOrEqual(1);
    expect(accountsCalls).toBeGreaterThanOrEqual(2);
  });
});

describe("AccountsTable — a paused account says it is paused", () => {
  it("badges the dead account, spares the healthy one, and names the repair", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [
            {
              id: "acct-dead",
              has_session: true,
              session_dead_at: "2026-07-10T14:14:37Z",
              session_dead_reason: "no_session",
            },
            { id: "acct-live", has_session: true },
          ],
          active_account_id: "acct-live",
        });
      }
      if (path.startsWith("/health")) {
        return Promise.resolve({
          ok: true,
          accounts: [
            { account_id: "acct-dead", ok: true, name: "Dead" },
            { account_id: "acct-live", ok: true, name: "Live" },
          ],
        });
      }
      return Promise.resolve({});
    });

    render(<AccountsTable onLink={vi.fn()} />, { wrapper });

    await waitFor(() =>
      expect(screen.getByText("automations paused")).toBeInTheDocument(),
    );
    expect(screen.getAllByText("automations paused")).toHaveLength(1);
    expect(screen.getByTitle(/captured in Manage creators/i)).toBeInTheDocument();
    expect(screen.queryByText("no_session")).not.toBeInTheDocument();
    expect(screen.getByText(/^unlinked /)).toBeInTheDocument();
  });

  it("names Browserbase login as the repair when OnlyFans wants a 2FA code", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [{ id: "acct-otp", has_session: true, session_dead_at: "2026-10-25T09:00:00Z", session_dead_reason: "otp_required" }],
          active_account_id: "acct-otp",
        });
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });

    render(<AccountsTable onLink={vi.fn()} />, { wrapper });

    const badge = await screen.findByText("automations paused");
    expect(badge.closest("[title]")).toHaveAttribute("title", expect.stringMatching(/2FA code.*Browserbase login/));
    expect(screen.queryByText("otp_required")).not.toBeInTheDocument();
  });

  it("leaves a fleet with no dead sessions completely unbadged", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [{ id: "acct-live", has_session: true }],
          active_account_id: "acct-live",
        });
      }
      if (path.startsWith("/health")) {
        return Promise.resolve({
          ok: true,
          accounts: [{ account_id: "acct-live", ok: true, name: "Live" }],
        });
      }
      return Promise.resolve({});
    });

    render(<AccountsTable onLink={vi.fn()} />, { wrapper });

    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: /^More actions for / })).toHaveLength(1),
    );
    expect(screen.queryByText("automations paused")).not.toBeInTheDocument();
    expect(screen.queryByText(/^unlinked /)).not.toBeInTheDocument();
  });
});

describe("AccountsTable — one copy of the creator list", () => {
  it("shares useAccounts' entry: one key, one GET at mount and one per invalidate", async () => {
    relayGet.mockImplementation((path: string) => Promise.resolve(path === "/admin/accounts"
      ? { accounts: [{ id: "acct-live", has_session: true }], active_account_id: "acct-live" }
      : path.startsWith("/health") ? { ok: true, accounts: [] } : {}));
    const reads = () => relayGet.mock.calls.filter(([p]) => p === "/admin/accounts").length;
    function Shell() {
      useQuery(ownerAccountsQuery("u1"));
      return null;
    }
    render(<><Shell /><AccountsTable onLink={vi.fn()} /></>, { wrapper });
    await waitFor(() => expect(screen.getAllByRole("button", { name: /^More actions for / })).toHaveLength(1));
    expect(client.getQueryCache().findAll({ queryKey: ["accounts"] }).map((q) => q.queryKey)).toEqual([["accounts", "u1"]]);
    expect(reads()).toBe(1);
    await act(async () => { await client.invalidateQueries({ queryKey: ["accounts"] }); });
    expect(reads()).toBe(2);
  });
});

describe("AccountsTable Creator avatar — no Display image picked", () => {
  function serve(accounts: object[]) {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts, active_account_id: null });
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      if (path === "/api/of/v2/users/me") return Promise.resolve({ id: "acct-of", avatar: "https://public.onlyfans.com/files/a/av.jpg" });
      return Promise.resolve({});
    });
  }

  it("falls back to the OF profile picture, through the /img proxy", async () => {
    serve([{ id: "acct-of", nickname: "Oscar", platform: "onlyfans" }]);
    const { container } = render(<AccountsTable />, { wrapper });
    await waitFor(() => expect(container.querySelector('img[src^="/img?"]')).not.toBeNull());
    const src = container.querySelector('img[src^="/img?"]')!.getAttribute("src")!;
    expect(new URLSearchParams(src.slice(5)).get("u")).toBe("https://public.onlyfans.com/files/a/av.jpg");
    expect(new URLSearchParams(src.slice(5)).get("account_id")).toBe("acct-of");
  });

  it("does not ask OF for a Fansly row's avatar", async () => {
    serve([{ id: "acct-fy", nickname: "Fiona", platform: "fansly" }]);
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Fiona");
    expect(relayGet.mock.calls.map(([p]) => p)).not.toContain("/api/of/v2/users/me");
  });
});

describe("AccountsTable reads the Platform row", () => {
  function serve() {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [
            { id: "of-1", nickname: "Oscar", platform: "onlyfans", has_session: true, is_active: true },
            { id: "fy-1", nickname: "Fiona", platform: "fansly", has_session: true, is_active: true },
            { id: "my-1", nickname: "Mia", platform: "mym", has_session: true, is_active: true },
          ],
          active_account_id: null,
        });
      }
      if (path.startsWith("/health")) {
        return Promise.resolve({ ok: true, accounts: ["of-1", "fy-1", "my-1"].map((id) => ({ account_id: id, ok: false, error: "401" })) });
      }
      return Promise.resolve({});
    });
  }
  const row = (name: string) => screen.getByRole("button", { name: `More actions for ${name}` }).closest("tr")!;

  it("an unregistered key reads Unknown platform with no logo, no relink and no recovery; OnlyFans and Fansly keep theirs", async () => {
    serve();
    const onLink = vi.fn();
    render(<AccountsTable onLink={onLink} />, { wrapper });
    await screen.findByRole("button", { name: "More actions for Mia" });

    const mia = row("Mia");
    expect(within(mia).getByText("Unknown platform").querySelector("svg")).toBeNull();
    expect(within(mia).queryByRole("button", { name: "Link creator account" })).toBeNull();
    expect(within(mia).getByTitle("401")).toHaveTextContent("Disconnected");
    fireEvent.click(within(mia).getByRole("button", { name: "More actions for Mia" }));
    expect(screen.queryByRole("group", { name: "Recovery" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Delete" })).toBeEnabled();
    fireEvent.click(within(mia).getByRole("button", { name: "More actions for Mia" }));

    expect(within(row("Fiona")).getByText("Fansly").querySelector('[data-testid="platform-logo-fansly"]')).not.toBeNull();
    const oscarCell = within(row("Oscar")).getByText("OnlyFans");
    expect(oscarCell.querySelector("svg")).not.toBeNull();
    expect(oscarCell.querySelector('[data-testid^="platform-logo-"]')).toBeNull();

    for (const who of ["Fiona", "Oscar"]) {
      expect(within(row(who)).getByRole("button", { name: "Link creator account" }).querySelector("svg.lucide-plus")).not.toBeNull();
    }
    fireEvent.click(within(row("Fiona")).getByRole("button", { name: "Link creator account" }));
    expect(onLink).toHaveBeenLastCalledWith("fansly", "fy-1");
    fireEvent.click(within(row("Oscar")).getByRole("button", { name: "Link creator account" }));
    expect(onLink).toHaveBeenLastCalledWith("browserbase", "of-1");
    fireEvent.click(within(row("Oscar")).getByRole("button", { name: "More actions for Oscar" }));
    expect(screen.getByRole("menuitem", { name: "Log in to account via OnlyFans" })).toBeEnabled();
  });
});

describe("AccountsTable — watcher accounts", () => {
  function serve(accounts: object[], watchers?: object[]) {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts, active_account_id: null, ...(watchers ? { watchers } : {}) });
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
  }
  const W = { id: "acct-w", nickname: "Company Account", name: null, has_session: true, role: "watcher" };

  it("lists a watcher after the creators, badged, its session from the accounts read, with the watcher's actions", async () => {
    serve(
      [{ id: "acct-a", nickname: "Ana", has_session: true, is_active: true }, { id: "acct-b", nickname: "Bea", has_session: true, is_active: true }],
      [W],
    );
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    const row = await screen.findByTestId("accounts-watcher-row");
    expect(row).not.toHaveClass("opacity-50");
    expect(within(row).getByText("watcher")).toBeInTheDocument();
    expect(within(row).getByText("Session captured")).toBeInTheDocument();
    expect(within(row).queryByText(/no health answer/)).toBeNull();
    const rows = screen.getAllByRole("row");
    expect(rows[rows.length - 1]).toBe(row);
    expect(screen.getAllByRole("button", { name: /^More actions for / })).toHaveLength(3);
    expect(within(row).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /^Link creator account/ })).toBeNull();
    fireEvent.click(within(row).getByRole("button", { name: "More actions for Company Account" }));
    const items = screen.getAllByRole("menuitem").map((m) => m.textContent);
    expect(items).toEqual(expect.arrayContaining(["Delete", "Rename"]));
    for (const gone of ["Edit", "Log in to account via OnlyFans", "Link another account", "Deactivate", "Activate", "Make default"]) {
      expect(items).not.toContain(gone);
    }
    expect(screen.getByText("Total: 2 creators + 1 watcher")).toBeInTheDocument();
  });

  it("Rename patches the watcher's nickname", async () => {
    serve([], [W]);
    relayPatch.mockResolvedValue({ ok: true });
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findByTestId("accounts-watcher-row");
    pick("Company Account", "Rename");
    const input = screen.getByRole("textbox", { name: "Rename Company Account" });
    fireEvent.change(input, { target: { value: "Company Account 2" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(relayPatch).toHaveBeenCalledWith("/admin/accounts/acct-w", { nickname: "Company Account 2" }));
  });

  it("Delete says the watcher stops reading", async () => {
    serve([], [W]);
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findByTestId("accounts-watcher-row");
    pick("Company Account", "Delete");
    expect(await screen.findByText("This watcher account stops reading your Creators.")).toBeInTheDocument();
  });

  it("a lone watcher is a row, not the empty table; no session reads —", async () => {
    serve([], [{ id: "acct-w", nickname: null, name: "Company Account", has_session: false, role: "watcher" }]);
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    const row = await screen.findByTestId("accounts-watcher-row");
    expect(row).toHaveTextContent("acct-w");
    expect(within(row).getByText("—")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: "Edit" })).toBeNull();
    fireEvent.click(within(row).getByRole("button", { name: /^More actions for / }));
    const items = screen.getAllByRole("menuitem").map((m) => m.textContent);
    expect(items).toEqual(expect.arrayContaining(["Edit", "Log in to account via OnlyFans", "Rename", "Delete"]));
    expect(screen.queryByText("No data")).not.toBeInTheDocument();
    expect(screen.getByText("Total: 0 creators + 1 watcher")).toBeInTheDocument();
  });

  it("an older relay without `watchers` lists none", async () => {
    serve([{ id: "acct-a", nickname: "Ana", has_session: true, is_active: true }]);
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Ana");
    expect(screen.queryByTestId("accounts-watcher-row")).not.toBeInTheDocument();
  });
});

describe("connectivity — watcher", () => {
  const base = { id: "w", is_active: true, proxy_down: false, role: "watcher" as const };
  const read = { loaded: true, error: null };
  it.each<[string, Partial<AccountMeta>, string, boolean]>([
    ["a captured session", { has_session: true }, "Session captured", true],
    ["no session", { has_session: false }, "—", false],
    ["a flagged session", { has_session: true, session_dead_at: "2026-11-01T00:00:00Z" }, "Disconnected", false],
  ])("%s", (_n, a, label, connected) => {
    expect(connectivity({ ...base, ...a } as AccountMeta, undefined, read)).toMatchObject({ label, connected });
  });
});

describe("AccountsTable — deactivate / activate a creator", () => {
  function serve() {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [
            { id: "acct-on", nickname: "Onna", has_session: true, is_active: true },
            { id: "acct-off", nickname: "Offie", has_session: true, is_active: false },
          ],
          active_account_id: "acct-on",
        });
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
    relayPost.mockResolvedValue({ ok: true });
  }

  it("confirms, then posts active:false for an active creator", async () => {
    serve();
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Onna");
    pick("Onna", "Deactivate");
    expect(screen.getByText(/Fees still apply/)).toBeInTheDocument();
    expect(relayPost).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/accounts/acct-on/active", { active: false }));
  });

  it("keeps the deactivated row, chips it, and offers Activate", async () => {
    serve();
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Offie");
    expect(screen.getAllByText("Deactivated", { selector: "span" }).length).toBeGreaterThan(0);
    pick("Offie", "Activate");
    fireEvent.click(screen.getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/accounts/acct-off/active", { active: true }));
  });

  it("badges a Creator whose proxy the relay holds bad", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({
          accounts: [
            { id: "acct-on", nickname: "Onna", has_session: true, is_active: true, proxy_down: true },
            { id: "acct-ok", nickname: "Okko", has_session: true, is_active: true, proxy_down: false },
            { id: "acct-fl", nickname: "Flor", has_session: true, is_active: true, proxy_down: true,
              proxy_bad_reason: "flapping" },
          ],
          active_account_id: "acct-on",
        });
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Onna");
    expect(screen.getAllByText("proxy unreachable")).toHaveLength(1);
    expect(screen.getAllByText("proxy refusing")).toHaveLength(1);
  });

  it("filters on Account status", async () => {
    serve();
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Offie");
    const status = screen.getByRole("combobox", { name: "Account status" });
    fireEvent.change(status, { target: { value: "Deactivated" } });
    expect(screen.queryAllByText("Onna")).toHaveLength(0);
    expect(screen.getAllByText("Offie").length).toBeGreaterThan(0);
    fireEvent.change(status, { target: { value: "Activated" } });
    expect(screen.queryAllByText("Offie")).toHaveLength(0);
  });
});

describe("AccountsTable — paging", () => {
  const ACCOUNTS = Array.from({ length: 25 }, (_, i) => ({
    id: `acct-${i + 1}`, nickname: `Model ${String(i + 1).padStart(2, "0")}`, has_session: true, is_active: true,
  }));
  const currentPage = () =>
    within(screen.getByRole("navigation", { name: "Pagination" }))
      .getAllByRole("button").find((b) => b.getAttribute("aria-current") === "page")?.textContent;
  const toPage2 = () => {
    fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
    expect(currentPage()).toBe("2");
  };

  it("goes back to page 1 when a filter or the page size changes", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts: ACCOUNTS, active_account_id: "acct-1" });
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Model 01");

    toPage2();
    expect(screen.getAllByText("Model 11").length).toBeGreaterThan(0);
    fireEvent.change(screen.getByRole("combobox", { name: "Account status" }), { target: { value: "Activated" } });
    expect(currentPage()).toBe("1");
    expect(screen.getAllByText("Model 01").length).toBeGreaterThan(0);

    toPage2();
    fireEvent.click(screen.getByRole("combobox", { name: "Per page" }));
    fireEvent.click(screen.getByRole("option", { name: "20" }));
    expect(currentPage()).toBe("1");
    expect(screen.getAllByText("Model 20").length).toBeGreaterThan(0);
  });
});

describe("connectivity", () => {
  type H = Parameters<typeof connectivity>[1];
  const LIVE = { id: "a", has_session: true, is_active: true } as AccountMeta;
  const LOADED = { loaded: true, error: null };
  it.each<[string, AccountMeta, H, { loaded: boolean; error: Error | null }, { label: string; tone: string; title?: string }]>([
    ["loaded, ok", LIVE, { account_id: "a", ok: true, name: "Bella" }, LOADED, { label: "Connected", tone: "ok", title: "Bella" }],
    ["loaded, timed out", LIVE, { account_id: "a", ok: false, timed_out: true, message: "slow" }, LOADED,
      { label: "Pending connection", tone: "muted", title: "slow" }],
    ["loaded, no session", LIVE, { account_id: "a", ok: false, error: "no_session" }, LOADED, { label: "Not connected", tone: "muted" }],
    ["loaded, down", LIVE, { account_id: "a", ok: false, error: "401" }, LOADED, { label: "Disconnected", tone: "err", title: "401" }],
    ["loaded, Fansly down", { ...LIVE, platform: "fansly" }, { account_id: "a", ok: false, error: "401" }, LOADED,
      { label: "Disconnected", tone: "err", title: FANSLY_T.rebind }],
    ["health read failed", LIVE, undefined, { loaded: false, error: new Error("boom") }, { label: "—", tone: "muted", title: "boom" }],
    ["health still loading", LIVE, undefined, { loaded: false, error: null }, { label: "Pending connection", tone: "muted" }],
    ["no health row", LIVE, undefined, LOADED, { label: "—", tone: "muted", title: "no health answer for this Creator" }],
    ["deactivated (not probed), even with an ok probe", { ...LIVE, is_active: false }, { account_id: "a", ok: true, name: "B" }, LOADED,
      { label: "—", tone: "muted", title: "deactivated: not probed" }],
    ["no session outranks the probe", { ...LIVE, has_session: false }, { account_id: "a", ok: true }, LOADED,
      { label: "Not connected", tone: "muted" }],
    ["a dead session outranks a failed read", { ...LIVE, session_dead_at: "t" }, undefined, { loaded: false, error: new Error("x") },
      { label: "Disconnected", tone: "err" }],
    ["loaded, an unregistered Platform down names the error, not the Fansly rebind", { ...LIVE, platform: "mym" },
      { account_id: "a", ok: false, error: "401" }, LOADED, { label: "Disconnected", tone: "err", title: "401" }],
    ["a dead Fansly session names the rebind", { ...LIVE, platform: "fansly", session_dead_at: "t" }, { account_id: "a", ok: true },
      LOADED, { label: "Disconnected", tone: "err", title: FANSLY_T.rebind }],
  ])("%s", (_name, a, h, read, want) => {
    expect(connectivity(a, h, read)).toMatchObject(want);
  });
});

describe("AccountsTable — Finish setup", () => {
  it("an unfinished Creator shows Finish setup; it opens Edit, and Save clears it", async () => {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({ accounts: [
          { id: "acct-u", nickname: "Cheyenne", has_session: true, is_active: true },
          { id: "acct-f", nickname: "Done", has_session: true, is_active: true },
        ], active_account_id: null });
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      if (path === "/admin/proxies") return Promise.resolve({ proxies: [] });
      if (path === "/admin/settings/account") return Promise.resolve({ tab: "account", config: { creators: { profiles: {
        "acct-u": { name: "Cheyenne", gender: "Female", unfinished: true }, "acct-f": { name: "Done", gender: "Female" },
      } } } });
      return Promise.resolve({});
    });
    relayPut.mockImplementation((_p: string, body: unknown) => Promise.resolve({ tab: "account", config: body }));
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    const finish = await screen.findAllByRole("button", { name: "Finish setup" });
    expect(finish).toHaveLength(1);
    fireEvent.click(finish[0]);
    const dlg = await screen.findByRole("dialog", { name: "Edit account details" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalled());
    const body = relayPut.mock.calls.find(([p]) => p === "/admin/settings/account")![1] as { creators: { profiles: Record<string, object> } };
    expect(body.creators.profiles["acct-u"]).not.toHaveProperty("unfinished", true);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Finish setup" })).not.toBeInTheDocument());
  });
});

describe("AccountsTable modals — Escape", () => {
  function serve() {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") {
        return Promise.resolve({ accounts: [{ id: "acct-on", nickname: "Onna", has_session: true, is_active: true }], active_account_id: null });
      }
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [{ account_id: "acct-on", ok: true, name: "Onna" }] });
      if (path === "/admin/proxies") return Promise.resolve({ proxies: [] });
      return Promise.resolve({});
    });
  }
  const esc = () => fireEvent.keyDown(document, { key: "Escape" });

  it("Change proxy over Edit account details: Escape closes Change proxy only", async () => {
    serve();
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await screen.findByRole("dialog", { name: "Edit account details" });
    const change = screen.getByRole("button", { name: "Change" });
    await waitFor(() => expect(change).toBeEnabled());
    fireEvent.click(change);
    await screen.findByRole("dialog", { name: "Change proxy" });
    esc();
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Change proxy" })).not.toBeInTheDocument());
    expect(screen.getByRole("dialog", { name: "Edit account details" })).toBeInTheDocument();
    esc();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("Escape on the Delete modal's step 2 closes it and deletes nothing", async () => {
    serve();
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await screen.findAllByText("Onna");
    pick("Onna", "Delete");
    fireEvent.click(screen.getByRole("button", { name: "Delete creator" }));
    expect(screen.getByRole("button", { name: "Submit" })).toBeInTheDocument();
    esc();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(relayDelete).not.toHaveBeenCalled();
  });
});

describe("AddCreatorModal — Done on the linked step", () => {
  it("a double-click saves the account details once, then closes", async () => {
    const held: (() => void)[] = [];
    const release = () => { while (held.length) held.shift()!(); };
    relayGet.mockImplementation((p: string) => p === "/admin/settings/account"
      ? Promise.resolve({ tab: "account", config: { language: "en" } })
      : p === "/admin/proxies" ? Promise.resolve({ proxies: [], pool: { size: 0, account_ids: [] }, accounts: [] })
        : Promise.resolve({}));
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-new", user_id: 7, session_file: "s.json", x_of_rev: "rev-1" } : {}));
    relayPut.mockImplementation((_p: string, body: unknown) =>
      new Promise((r) => held.push(() => r({ tab: "account", config: body }))));
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} />, { wrapper });
    const d = () => screen.getByRole("dialog");
    const btn = (n: string) => within(d()).getByRole("button", { name: n });
    expect(btn("Next")).toBeDisabled();
    fireEvent.change(within(d()).getByLabelText("Creator name"), { target: { value: "Bella" } });
    expect(btn("Next")).toBeDisabled();
    fireEvent.change(within(d()).getByLabelText("Gender"), { target: { value: "Female" } });
    fireEvent.click(btn("Next"));
    expect(within(d()).getByRole("radio", { name: "OnlyFans" })).toBeChecked();
    fireEvent.click(btn("Back"));
    expect(within(d()).getByLabelText("Creator name")).toHaveValue("Bella");
    fireEvent.click(btn("Next"));
    fireEvent.click(btn("Next"));
    fireEvent.click(within(d()).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d()).getByLabelText("Copied cURL"), { target: { value: "curl 'https://onlyfans.com/api2/v2/x' -b 'sess=1' -A 'UA'" } });
    fireEvent.click(btn("Link account"));
    await within(d()).findByText("Account details");
    const done = btn("Done");
    act(() => { done.click(); done.click(); });
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    await act(async () => { release(); });
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(relayPut.mock.calls.filter(([p]) => p === "/admin/settings/account")).toHaveLength(2);
    expect(relayPatch).toHaveBeenCalledWith("/admin/accounts/acct-new", { nickname: "Bella" });
    expect(relayPut).toHaveBeenCalledWith("/admin/settings/account", expect.objectContaining({
      creators: expect.objectContaining({ profiles: expect.objectContaining({ "acct-new": expect.objectContaining({ name: "Bella", gender: "Female" }) }) }),
    }));
    expect(btn("Saving…")).toBeDisabled();
    await act(async () => { release(); });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });
});

describe("AddCreatorModal — the linked step prefills from the OF profile", () => {
  async function link(me: () => Promise<unknown>) {
    relayGet.mockImplementation((p: string) => p === "/api/of/v2/users/me" ? me()
      : p === "/admin/proxies" ? Promise.resolve({ proxies: [], pool: { size: 0, account_ids: [] }, accounts: [] })
        : Promise.resolve({}));
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "990000102", user_id: 7, session_file: "s.json", x_of_rev: "rev-1" } : {}));
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} draft={{ id: "draft-blank", name: "", gender: "", created_at: "2026-11-09T00:00:00Z" }} />, { wrapper });
    const d = screen.getByRole("dialog");
    fireEvent.click(within(d).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d).getByLabelText("Copied cURL"), { target: { value: "curl 'https://onlyfans.com/api2/v2/x' -b 'sess=1' -A 'UA'" } });
    fireEvent.click(within(d).getByRole("button", { name: "Link account" }));
    await within(d).findByText("Account details");
    return d;
  }
  const AV = "https://public.onlyfans.com/files/m/mia.jpg";

  it("photo, name, @username, id, and the Nickname prefilled with the OF name", async () => {
    const d = await link(() => Promise.resolve({ id: 990000102, name: "Mia Rose", username: "miarose", avatar: AV }));
    await waitFor(() => expect(within(d).getByLabelText("Nickname")).toHaveValue("Mia Rose"));
    const img = d.querySelector('img[src^="/img?"]')!;
    expect(new URLSearchParams(img.getAttribute("src")!.slice(5)).get("u")).toBe(AV);
    expect(within(d).getByText("@miarose")).toBeInTheDocument();
    expect(within(d).getByText("ID 990000102")).toBeInTheDocument();
  });

  it("no photo: the name's initials; no display name: the username fills the Nickname", async () => {
    const d = await link(() => Promise.resolve({ id: 990000102, name: "", username: "miarose" }));
    await waitFor(() => expect(within(d).getByLabelText("Nickname")).toHaveValue("miarose"));
    expect(within(d).getByText("Mi")).toBeInTheDocument();
  });

  it("a nickname typed before the read lands is kept", async () => {
    let answer: (v: unknown) => void = () => {};
    const d = await link(() => new Promise((r) => { answer = r; }));
    fireEvent.change(within(d).getByLabelText("Nickname"), { target: { value: "Mimi" } });
    await act(async () => { answer({ id: 990000102, name: "Mia Rose", username: "miarose" }); });
    await within(d).findByText("@miarose");
    expect(within(d).getByLabelText("Nickname")).toHaveValue("Mimi");
  });
});


describe("AccountsTable health identity reuse", () => {
  it("waits for health for Creators, preserves custom images and Watchers/Fansly paths", async () => {
    let finishHealth!: (value: unknown) => void;
    const health = new Promise((resolve) => { finishHealth = resolve; });
    relayGet.mockImplementation((path: string, options?: { accountId?: string }) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts: [
        { id: "11", nickname: "Own", has_session: true },
        { id: "22", nickname: "Custom", has_session: true },
        { id: "33", nickname: "Watcher", has_session: true, role: "watcher" },
        { id: "44", nickname: "Fansly", has_session: true, platform: "fansly" },
      ] });
      if (path.startsWith("/health")) return health;
      if (path === "/admin/settings/account") return Promise.resolve({ config: { creators: { profiles: {
        "22": { avatar: "data:image/png;base64,custom" },
      } } } });
      if (path === "/api/of/v2/users/me") return Promise.resolve({ id: options?.accountId, avatar: "https://cdn/watcher.jpg" });
      return Promise.resolve({});
    });
    const view = render(<AccountsTable />, { wrapper });
    await screen.findByRole("button", { name: "More actions for Own" });
    await waitFor(() => expect(relayGet.mock.calls.filter(([p]) => p === "/api/of/v2/users/me")).toHaveLength(1));
    expect(relayGet.mock.calls.find(([p]) => p === "/api/of/v2/users/me")?.[1]).toMatchObject({ accountId: "33" });
    await act(async () => finishHealth({ ok: true, accounts: [
      { account_id: "11", ok: true, profile: { id: 11, avatar: "https://cdn/own.jpg" } },
      { account_id: "22", ok: true, profile: { id: 22, avatar: "https://cdn/not-custom.jpg" } },
    ] }));
    await waitFor(() => expect(Array.from(view.container.querySelectorAll("img")).some((img) => img.src.includes("own.jpg"))).toBe(true));
    expect(view.container.querySelector('img[src="data:image/png;base64,custom"]')).not.toBeNull();
    expect(Array.from(view.container.querySelectorAll("img")).some((img) => img.src.includes("not-custom"))).toBe(false);
    expect(relayGet.mock.calls.filter(([p]) => p === "/api/of/v2/users/me")).toHaveLength(1);
    expect(client.getQueryData(["of-profile", "11"])).toBeUndefined();
  });

  it("falls back only after a failed health read settles", async () => {
    let failHealth!: (error: Error) => void;
    const health = new Promise((_resolve, reject) => { failHealth = reject; });
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts: [{ id: "11", nickname: "Own", has_session: true }] });
      if (path.startsWith("/health")) return health;
      if (path === "/api/of/v2/users/me") return Promise.resolve({ id: 11, avatar: "https://cdn/fallback.jpg" });
      return Promise.resolve({});
    });
    const view = render(<AccountsTable />, { wrapper });
    await screen.findByRole("button", { name: "More actions for Own" });
    expect(relayGet.mock.calls.filter(([p]) => p === "/api/of/v2/users/me")).toHaveLength(0);
    await act(async () => failHealth(new Error("health unavailable")));
    await waitFor(() => expect(Array.from(view.container.querySelectorAll("img")).some((img) => img.src.includes("fallback.jpg"))).toBe(true));
    expect(relayGet.mock.calls.filter(([p]) => p === "/api/of/v2/users/me")).toHaveLength(1);
  });
});


describe("Creators avatar recovery across actual session relinking", () => {
  it.each(["pending", "exhausted"])("resets %s recovery on every relink, but not ordinary health refresh", async (state) => {
    const same = { id: 11, avatar: "https://cdn/same.jpg" };
    const health = { ok: true, accounts: [{ account_id: "11", ok: true, profile: same }] };
    let healthCalls = 0;
    let finishHealth!: (value: unknown) => void;
    const recoveries: Array<{ resolve: (value: unknown) => void; signal: AbortSignal }> = [];
    relayGet.mockImplementation((path: string, _options: unknown, signal: AbortSignal) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts: [{ id: "11", nickname: "Own", has_session: true }] });
      if (path.startsWith("/health")) {
        healthCalls++;
        return healthCalls === 1 ? Promise.resolve(health) : new Promise((resolve) => { finishHealth = resolve; });
      }
      if (path === "/api/of/v2/users/me") return new Promise((resolve) => { recoveries.push({ resolve, signal }); });
      return Promise.resolve({});
    });
    relayPost.mockResolvedValue({ account_id: "11", user_id: 11, session_file: "same.json" });
    const view = render(<><AccountsTable /><PasteCurlCard extInstalled /></>, { wrapper });
    const image = () => view.container.querySelector("table img")!;
    await waitFor(() => expect(image()).not.toBeNull());
    fireEvent.error(image());
    await waitFor(() => expect(recoveries).toHaveLength(1));
    if (state === "exhausted") await act(async () => recoveries[0].resolve(same));
    act(() => { void client.invalidateQueries({ queryKey: ["health-all"] }); });
    await waitFor(() => expect(healthCalls).toBe(2));
    expect(client.getQueryData(["health-all"])).toEqual(health);
    expect(recoveries[0].signal.aborted).toBe(false);
    expect(image()).toBeNull();
    await act(async () => finishHealth(health));
    expect(image()).toBeNull();
    for (let link = 0; link < 3; link++) {
      const old = recoveries[link];
      fireEvent.change(screen.getByLabelText("Copied cURL"), { target: { value: "curl 'https://onlyfans.com/api2/v2/x' -b 'sess=1' -A 'UA'" } });
      fireEvent.submit(screen.getByLabelText("Copied cURL").closest("form")!);
      await waitFor(() => expect(relayPost).toHaveBeenCalledTimes(link + 1));
      await waitFor(() => expect(healthCalls).toBe(link + 3));
      expect(client.getQueryData(["health-all"])).toEqual(health);
      await act(async () => old.resolve({ id: 11, avatar: "https://cdn/OLD-SESSION.jpg" }));
      await waitFor(() => expect(image()).toHaveAttribute("src", expect.stringContaining("same.jpg")));
      expect(old.signal.aborted).toBe(true);
      await act(async () => finishHealth(health));
      fireEvent.error(image());
      await waitFor(() => expect(recoveries).toHaveLength(link + 2));
      if (state === "exhausted") await act(async () => recoveries[link + 1].resolve(same));
    }
  });
});

describe("AddCreatorModal — sign-in and link guards", () => {
  const CURL = "curl 'https://onlyfans.com/api2/v2/x' -b 'sess=1' -A 'UA'";
  const d = () => screen.getByRole("dialog");
  const btn = (n: string) => within(d()).getByRole("button", { name: n });
  const route = (over: Record<string, () => Promise<unknown>> = {}) => relayGet.mockImplementation((p: string) =>
    over[p]?.() ?? (p === "/admin/proxies" ? Promise.resolve({ proxies: [], pool: { size: 0, account_ids: [] } })
      : p === "/admin/settings/account" ? Promise.resolve({ tab: "account", config: { language: "en" } })
        : Promise.resolve({})));
  const throughDetails = () => {
    fireEvent.change(within(d()).getByLabelText("Creator name"), { target: { value: "Bella" } });
    fireEvent.change(within(d()).getByLabelText("Gender"), { target: { value: "Female" } });
    fireEvent.click(btn("Next"));
    fireEvent.click(btn("Next"));
  };
  const paste = async () => {
    fireEvent.click(within(d()).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d()).getByLabelText("Copied cURL"), { target: { value: CURL } });
    fireEvent.click(btn("Link account"));
    await within(d()).findByText("Account details");
  };

  it("Back is hidden while a Browser login runs, and closing stops the job", async () => {
    route({ "/admin/login/remote/job1": () => Promise.resolve({ id: "job1", state: "challenge", message: "", live_view_url: null }) });
    relayPost.mockResolvedValue({ id: "job1", state: "starting", message: "" });
    const { unmount } = render(<AddCreatorModal extInstalled={null} onClose={() => {}} />, { wrapper });
    throughDetails();
    expect(btn("Back")).toBeInTheDocument();
    fireEvent.change(within(d()).getByLabelText("OnlyFans email"), { target: { value: "a@b.c" } });
    fireEvent.change(within(d()).getByLabelText("OnlyFans password"), { target: { value: "pw" } });
    fireEvent.click(btn("Start browser login"));
    await within(d()).findByRole("button", { name: "Stop login" });
    expect(within(d()).queryByRole("button", { name: "Back" })).toBeNull();
    unmount();
    expect(relayPost).toHaveBeenLastCalledWith("/admin/login/remote/job1/cancel", undefined, { cellAccountId: undefined });
  });

  it("Back is hidden while the Extension's capture waits on Retry / Continue, and back once it links", async () => {
    route({ "/admin/proxies": () => Promise.resolve({ proxies: [], pool: { size: 2, account_ids: [] } }) });
    relayPost.mockImplementation((p: string) => p === "/admin/proxy-pool/assign" ? Promise.reject(new Error("pool 500"))
      : Promise.resolve(p === "/admin/session/bootstrap" ? { account_id: "acct-e", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} />, { wrapper });
    throughDetails();
    fireEvent.click(within(d()).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d()).getByLabelText("Copied cURL"), { target: { value: CURL } });
    fireEvent.click(btn("Link account"));
    await within(d()).findByText(/proxy attach failed/);
    expect(within(d()).queryByRole("button", { name: "Back" })).toBeNull();
    fireEvent.click(btn("Continue"));
    await within(d()).findByText("Account details");
  });

  it("Link account stays off through the attach step: a second press sends no second capture", async () => {
    route({ "/admin/proxies": () => Promise.resolve({ proxies: [], pool: { size: 2, account_ids: [] } }) });
    relayPost.mockImplementation((p: string) => p === "/admin/proxy-pool/assign" ? new Promise(() => {})
      : Promise.resolve(p === "/admin/session/bootstrap" ? { account_id: "acct-e", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} />, { wrapper });
    throughDetails();
    fireEvent.click(within(d()).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d()).getByLabelText("Copied cURL"), { target: { value: CURL } });
    fireEvent.click(btn("Link account"));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/proxy-pool/assign", { account_id: "acct-e" }, { cellAccountId: "acct-e" }));
    const link = btn("Linking…");
    expect(link).toBeDisabled();
    fireEvent.submit(link.closest("form") ?? document.getElementById("extension-login-form")!);
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/session/bootstrap")).toHaveLength(1);
  });

  it("a draft's account takes the draft's details as soon as it links (closing leaves one row)", async () => {
    route();
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-d", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    relayPut.mockImplementation((_p: string, body: unknown) => Promise.resolve({ tab: "account", config: body }));
    const draft = { id: "d1", name: "Nova", gender: "Female" as const, created_at: "2026-11-01T00:00:00Z" };
    relayGet.mockImplementation((p: string) => p === "/admin/settings/account"
      ? Promise.resolve({ tab: "account", config: { creators: { drafts: [draft] } } })
      : p === "/admin/proxies" ? Promise.resolve({ proxies: [], pool: { size: 0, account_ids: [] } }) : Promise.resolve({}));
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} draft={draft} />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/settings/account"));
    await paste();
    await waitFor(() => expect(relayPut).toHaveBeenCalledWith("/admin/settings/account", {
      creators: { profiles: { "acct-d": { name: "Nova", gender: "Female", avatar: undefined, unfinished: true } }, drafts: [] },
    }));
  });

  it("Done waits for the link-time draft write: replies released newest first, the cache ends on Done's details, no draft", async () => {
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-d", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    relayPatch.mockResolvedValue({});
    const held: (() => void)[] = [];
    relayPut.mockImplementation((_p: string, body: unknown) =>
      new Promise((r) => held.push(() => r({ tab: "account", config: body }))));
    const releaseNewestFirst = async () => {
      while (held.length) await act(async () => { held.pop()!(); });
    };
    const draft = { id: "d1", name: "Nova", gender: "Female" as const, created_at: "2026-11-01T00:00:00Z" };
    route({ "/admin/settings/account": () => Promise.resolve({ tab: "account", config: { creators: { drafts: [draft] } } }) });
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} draft={draft} />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/settings/account"));
    await paste();
    await waitFor(() => expect(held).toHaveLength(1));
    fireEvent.change(within(d()).getByLabelText("Internal notes (Optional)"), { target: { value: "from Done" } });
    fireEvent.click(btn("Done"));
    await act(async () => {});
    expect(relayPut).toHaveBeenCalledTimes(1);
    await releaseNewestFirst();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(2));
    await releaseNewestFirst();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const blob = client.getQueryData<{ config: { creators: { profiles: Record<string, { notes?: string; name?: string }>; drafts: unknown[] } } }>(
      ["settings-blob", "account"]);
    expect(blob?.config.creators.profiles["acct-d"]).toMatchObject({ name: "Nova", notes: "from Done" });
    expect(blob?.config.creators.drafts).toEqual([]);
  });

  it("a draft linking an account that already has Creator details retires only the draft at link time (details kept)", async () => {
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-d", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    relayPut.mockImplementation((_p: string, body: unknown) => Promise.resolve({ tab: "account", config: body }));
    const draft = { id: "d1", name: "Nova", gender: "Female" as const, created_at: "2026-11-01T00:00:00Z" };
    const old = { name: "Old", gender: "Female", tag: "VIP" };
    route({ "/admin/settings/account": () => Promise.resolve({ tab: "account", config: { creators: {
      drafts: [draft], profiles: { "acct-d": old } } } }) });
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} draft={draft} />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/settings/account"));
    await paste();
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    expect(relayPut).toHaveBeenCalledWith("/admin/settings/account", { creators: { drafts: [], profiles: { "acct-d": old } } });
  });

  it("the modal can't close while the Extension's attach runs (no ×, no Escape, Cancel off), and can once it settles", async () => {
    route({ "/admin/proxies": () => Promise.resolve({ proxies: [], pool: { size: 2, account_ids: [] } }) });
    let bind: (v: unknown) => void = () => {};
    relayPost.mockImplementation((p: string) => p === "/admin/proxy-pool/assign" ? new Promise((r) => { bind = r; })
      : Promise.resolve(p === "/admin/session/bootstrap" ? { account_id: "acct-e", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} />, { wrapper });
    throughDetails();
    fireEvent.click(within(d()).getByRole("radio", { name: /^Extension/ }));
    fireEvent.change(within(d()).getByLabelText("Copied cURL"), { target: { value: CURL } });
    fireEvent.click(btn("Link account"));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/proxy-pool/assign", { account_id: "acct-e" }, { cellAccountId: "acct-e" }));
    expect(within(d()).queryByRole("button", { name: "Close" })).toBeNull();
    expect(btn("Cancel")).toBeDisabled();
    fireEvent.click(btn("Cancel"));
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => { bind({}); });
    await within(d()).findByText("Account details");
    expect(btn("Close")).toBeEnabled();
  });

  it("the modal can't close while the linked step's proxy Connect runs", async () => {
    route();
    relayPost.mockImplementation((p: string) => p === "/admin/proxies" ? new Promise(() => {})
      : Promise.resolve(p === "/admin/session/bootstrap" ? { account_id: "acct-p", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} />, { wrapper });
    throughDetails();
    await paste();
    expect(btn("Close")).toBeEnabled();
    fireEvent.click(btn("Click here to add your proxy"));
    fireEvent.change(within(d()).getByLabelText("IP address or hostname"), { target: { value: "proxy.example" } });
    fireEvent.change(within(d()).getByLabelText("Port"), { target: { value: "8080" } });
    await waitFor(() => expect(btn("Connect proxy")).toBeEnabled());
    fireEvent.click(btn("Connect proxy"));
    await within(d()).findByRole("button", { name: "Checking proxy…" });
    expect(within(d()).queryByRole("button", { name: "Close" })).toBeNull();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });

  it("the Extension's attach leaves a custom proxy the account is already on (fresh read): no pool bind, no reload", async () => {
    route({ "/admin/proxies": () => Promise.resolve({ proxies: [{ label: "mine", assigned_account_ids: ["acct-b"] }], pool: { size: 3, account_ids: [] } }) });
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-b", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    render(<AddCreatorModal extInstalled={null} onClose={() => {}} />, { wrapper });
    throughDetails();
    await paste();
    const posts = relayPost.mock.calls.map(([p]) => p);
    expect(posts).not.toContain("/admin/proxy-pool/assign");
    expect(posts.filter((p) => String(p).startsWith("/admin/reload-session"))).toHaveLength(0);
  });

  it("closing after the account links keeps the Creator, marked unfinished", async () => {
    route();
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-u", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    relayPut.mockImplementation((_p: string, body: unknown) => Promise.resolve({ tab: "account", config: body }));
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/settings/account"));
    throughDetails();
    await paste();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
    await waitFor(() => expect(relayPut).toHaveBeenCalledWith("/admin/settings/account", {
      language: "en", creators: { profiles: { "acct-u": { name: "Bella", gender: "Female", avatar: undefined, unfinished: true } }, drafts: [] },
    }));
  });

  it("Done refuses to save while the settings are not loaded: the modal stays open", async () => {
    route({ "/admin/settings/account": () => new Promise(() => {}) });
    relayPost.mockImplementation((p: string) => Promise.resolve(p === "/admin/session/bootstrap"
      ? { account_id: "acct-n", user_id: 7, session_file: "s.json", x_of_rev: "r" } : {}));
    const onClose = vi.fn();
    render(<AddCreatorModal extInstalled={null} onClose={onClose} />, { wrapper });
    throughDetails();
    await paste();
    fireEvent.click(btn("Done"));
    await waitFor(() => expect(btn("Done")).toBeEnabled());
    expect(onClose).not.toHaveBeenCalled();
    expect(relayPatch).not.toHaveBeenCalled();
    expect(relayPut).not.toHaveBeenCalled();
  });
});

describe("AccountsTable — the Translation switch", () => {
  function serve(accounts: object[], watchers: object[] = []) {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts, active_account_id: null, watchers });
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      return Promise.resolve({});
    });
  }
  const sw = (name: string) => screen.getByRole("switch", { name: `Translation for ${name}` });

  it("shows one switch per Creator row, off unless the row says on, none on a watcher row", async () => {
    serve(
      [{ id: "acct-off", nickname: "Off" }, { id: "acct-on", nickname: "On", translate: true }],
      [{ id: "acct-w", nickname: "Watcher", role: "watcher", has_session: true }],
    );
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await waitFor(() => expect(sw("Off")).toBeInTheDocument());
    expect(sw("Off")).toHaveAttribute("aria-checked", "false");
    expect(sw("On")).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("switch", { name: "Translation for Watcher" })).toBeNull();
    expect(screen.getAllByRole("switch")).toHaveLength(2);
  });

  it("flips the Creator's switch through PATCH, then refreshes the accounts and the Applied reads", async () => {
    const row: { id: string; nickname: string; translate?: boolean } = { id: "acct-a", nickname: "Alpha" };
    serve([row]);
    relayPatch.mockImplementation((_path: string, body: { translate: boolean }) => {
      row.translate = body.translate;
      return Promise.resolve({ ok: true });
    });
    client.setQueryData([...APPLIED_SETTINGS_KEY, "p1", "acct-a"], { messaging: { ai_translation: false } });
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await waitFor(() => expect(sw("Alpha")).toBeEnabled());
    fireEvent.click(sw("Alpha"));
    await waitFor(() => expect(relayPatch).toHaveBeenCalledWith("/admin/accounts/acct-a", { translate: true }));
    await waitFor(() => expect(client.getQueryState([...APPLIED_SETTINGS_KEY, "p1", "acct-a"])?.isInvalidated).toBe(true));
    await waitFor(() => expect(sw("Alpha")).toHaveAttribute("aria-checked", "true"));
  });

  it("is read-only for a chatter session", async () => {
    chatterSession = true;
    serve([{ id: "acct-a", nickname: "Alpha", translate: true }]);
    render(<AccountsTable onLink={vi.fn()} />, { wrapper });
    await waitFor(() => expect(sw("Alpha")).toBeDisabled());
    expect(sw("Alpha")).toHaveAttribute("aria-checked", "true");
    fireEvent.click(sw("Alpha"));
    expect(relayPatch).not.toHaveBeenCalled();
  });
});

describe("AccountsTable — row action menu portal, flip, scroll-close, and sticky hover", () => {
  function serve(accounts: object[], drafts: object[] = []) {
    relayGet.mockImplementation((path: string) => {
      if (path === "/admin/accounts") return Promise.resolve({ accounts, active_account_id: null });
      if (path.startsWith("/health")) return Promise.resolve({ ok: true, accounts: [] });
      if (path === "/admin/settings/account") return Promise.resolve({ tab: "account", config: { creators: { profiles: {}, drafts } } });
      return Promise.resolve({});
    });
  }

  it("portals RowMenu and DraftRow menus to document.body, flips near bottom, and closes on scroll, Escape, and outside click", async () => {
    serve(
      [{ id: "acct-1", nickname: "Alpha" }],
      [{ id: "d1", name: "Draft One", gender: "" }],
    );
    const { container } = render(<AccountsTable />, { wrapper });
    const rowBtn = await screen.findByRole("button", { name: "More actions for Alpha" });
    const draftBtn = await screen.findByRole("button", { name: "More actions for Draft One" });

    vi.spyOn(rowBtn, "getBoundingClientRect").mockReturnValue({
      top: 760, bottom: 788, left: 860, right: 888, width: 28, height: 28, x: 860, y: 760, toJSON: () => ({}),
    });
    vi.stubGlobal("innerHeight", 800);
    vi.stubGlobal("innerWidth", 1000);

    fireEvent.click(rowBtn);
    const rowMenu = screen.getByRole("menu", { name: "Actions for Alpha" });
    expect(rowMenu.parentElement).toBe(document.body);
    expect(container.contains(rowMenu)).toBe(false);
    expect(rowMenu).toHaveAttribute("data-side", "top");
    expect(rowMenu.style.bottom).toBe("44px");

    fireEvent.scroll(window);
    expect(screen.queryByRole("menu", { name: "Actions for Alpha" })).toBeNull();

    fireEvent.click(rowBtn);
    expect(screen.getByRole("menu", { name: "Actions for Alpha" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Actions for Alpha" })).toBeNull();

    fireEvent.click(draftBtn);
    const draftMenu = screen.getByRole("menu", { name: "Actions for Draft One" });
    expect(draftMenu.parentElement).toBe(document.body);
    expect(container.contains(draftMenu)).toBe(false);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("menu", { name: "Actions for Draft One" })).toBeNull();

    const row = rowBtn.closest("tr")!;
    const actionCell = rowBtn.closest("td")!;
    expect(row.className).toContain("group");
    expect(row.className).toContain("hover:bg-");
    expect(actionCell.className).toContain("sticky");
    expect(actionCell.className).toContain("z-10");
    expect(actionCell.className).toContain("group-hover:bg-");
  });
});
