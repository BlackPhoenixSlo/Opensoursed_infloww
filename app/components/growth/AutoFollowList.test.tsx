import { followBackNote } from "@/components/growth/AutoFollowList";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => ACCOUNTS,
  useAccounts: () => ({ data: ACCOUNTS, isLoading: false }),
}));

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(),
      delete: vi.fn(), uploadFile: vi.fn(),
    },
  };
});

vi.mock("@/lib/appliedSettings", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/appliedSettings")>(),
  useReportTimeZone: () => "Pacific/Kiritimati",
}));

import AutoFollowList, { AutoFollowDetails, AutoFollowPage, formatFollowedAt } from "@/components/growth/AutoFollowList";
import { relay, type AccountMeta } from "@/lib/relay";
import { toLocalIso } from "@/lib/dateRange";
import { browserTimeZone } from "@/lib/shiftsClock";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

const ACCOUNTS = [
  { id: "a1", nickname: "Alice", has_session: true },
  { id: "a2", nickname: "Bella", has_session: true },
] as unknown as AccountMeta[];

const STATS = {
  rows: [
    { account_id: "a1", on: true, total: 42, today: 3, yesterday: 5, d7: 11, d30: 30,
      last_followed_at: "2026-10-18T09:05:00" },
    { account_id: "a2", on: false, total: 0, today: 0, yesterday: 0, d7: 0, d30: 0,
      last_followed_at: null },
  ],
};

const RECORDS = {
  total: 1,
  rows: [{ fan_id: 777, name: "Rob", username: "rob1", avatar_url: null,
    total_spend_cents: 12345, expires_at: null, followed_at: "2026-10-17T20:00:00",
    follow_count: 2 }],
};

let client: QueryClient;

beforeEach(() => {
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  relayGet.mockReset(); relayPost.mockReset();
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p.startsWith("/admin/auto-follow/stats")) return Promise.resolve(STATS);
    if (p.startsWith("/admin/auto-follow/records")) return Promise.resolve(RECORDS);
    return Promise.resolve({});
  });
  relayPost.mockResolvedValue({ action: "parked" });
});
afterEach(() => cleanup());

function mount(accounts: AccountMeta[] = ACCOUNTS) {
  render(<QueryClientProvider client={client}><AutoFollowList accounts={accounts} /></QueryClientProvider>);
}

function choose(combobox: HTMLElement, option: string) {
  fireEvent.click(combobox);
  fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: option }));
}

describe("AutoFollowList", () => {
  it("lists each creator with Infloww's columns and counts", async () => {
    mount();
    await waitFor(() => expect(screen.getByText("42")).toBeTruthy());
    for (const h of ["Creator name", "Total follows", "Today", "Yesterday", "7 days",
      "30 days", "Last followed", "Action"]) {
      expect(screen.getByRole("columnheader", { name: h })).toBeTruthy();
    }
    const row = within(screen.getByTestId("af-row-a1"));
    for (const v of ["3", "5", "11", "30"]) expect(row.getByText(v)).toBeTruthy();
    expect(row.getByTitle(formatFollowedAt("2026-10-18T09:05:00")).textContent).toMatch(/ ago$/);
    expect(screen.getByText("Automatically follow fans whose subscriptions have expired")).toBeTruthy();
  });

  it("keeps every column on a phone: the table scrolls sideways under the shadowed, pinned switch", async () => {
    mount();
    await waitFor(() => expect(screen.getByText("42")).toBeTruthy());
    for (const h of ["Yesterday", "7 days", "30 days", "Last followed"]) {
      expect(screen.getByRole("columnheader", { name: h }).className, h).not.toMatch(/(^| )hidden( |$)/);
    }
    const row = screen.getByTestId("af-row-a1");
    expect([...row.querySelectorAll("td")].some((td) => /(^| )hidden( |$)/.test(td.className))).toBe(false);
    const scroller = screen.getByRole("table").parentElement!;
    expect(scroller.classList.contains("overflow-auto")).toBe(true);
    expect(scroller.classList.contains("max-h-[calc(100dvh-280px)]")).toBe(true);
    const thead = screen.getByRole("table").querySelector("thead")!;
    expect(thead.classList.contains("sticky")).toBe(true);
    expect(thead.classList.contains("top-0")).toBe(true);
    const pinned = [screen.getByRole("columnheader", { name: "Action" }), row.querySelector("td:last-child")!];
    for (const el of pinned) expect(el.className).toMatch(/sticky.*after:shadow-\[|after:shadow-\[.*sticky/);
  });

  it("pads the desktop page bottom so the last row's switch scrolls clear of the Help launcher", async () => {
    mount();
    await waitFor(() => expect(screen.getByText("42")).toBeTruthy());
    expect(screen.getByRole("table").closest(".space-y-4")?.className).toContain("md:pb-24");
  });

  it("formats the follow time as MMMM DD, YYYY hh:mm A", () => {
    expect(formatFollowedAt(null)).toBe("-");
    expect(formatFollowedAt("2026-10-18T09:05:00")).toMatch(/^[A-Z][a-z]+ \d\d, \d{4} \d\d:\d\d (AM|PM)$/);
  });

  it("the switch flips the account's auto_follow kind, without opening details", async () => {
    mount();
    const sw = await screen.findByRole("switch", { name: "Auto-follow Alice" });
    await waitFor(() => expect(sw.getAttribute("aria-checked")).toBe("true"));
    fireEvent.click(sw);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/automation-rules/switch", { account_id: "a1", kind: "auto_follow", enable: false }, { cellAccountId: "a1" }));
    expect(screen.queryByText("Details")).toBeNull();
  });

  it("filters by creator and by on/off under Infloww's labels, and Reset clears both", async () => {
    mount();
    await screen.findByTestId("af-row-a2");
    expect(screen.getByText("Creator:")).toBeTruthy();
    expect(screen.getByText("Auto-follow:")).toBeTruthy();
    const creatorBox = screen.getByRole("combobox", { name: "Creator" });
    expect(creatorBox.textContent).toContain("Search Creator name");
    fireEvent.click(creatorBox);
    expect(screen.getByPlaceholderText("Search Creator name")).toBeTruthy();
    fireEvent.click(creatorBox);
    choose(screen.getByRole("combobox", { name: "Auto-follow" }), "On");
    expect(screen.queryByTestId("af-row-a2")).toBeNull();
    expect(screen.getByTestId("af-row-a1")).toBeTruthy();
    choose(creatorBox, "Bella");
    expect(screen.getByText("No data")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByTestId("af-row-a1")).toBeTruthy();
    expect(screen.getByTestId("af-row-a2")).toBeTruthy();
    expect(creatorBox.textContent).toContain("Search Creator name");
    expect(screen.getByRole("combobox", { name: "Auto-follow" }).textContent).toContain("All");
  });

  it("with no creators draws the page and the table's empty state", async () => {
    mount([]);
    expect(screen.getByText("Automatically follow fans whose subscriptions have expired")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Creator name" })).toBeTruthy();
    expect(screen.queryByText("No data")).toBeNull();
    expect(await screen.findByText("No data")).toBeTruthy();
  });

  it("while the Creators load the table shows placeholder rows, not No data", () => {
    render(<QueryClientProvider client={client}><AutoFollowList accounts={[]} accountsLoading /></QueryClientProvider>);
    expect(screen.queryByText("No data")).toBeNull();
    expect(document.querySelectorAll("tbody [data-loading]").length).toBeGreaterThan(0);
  });

  it("greys a Fanvue Creator's row and switch with Fanvue's reason, and touches the Relay for nothing", async () => {
    mount([...ACCOUNTS, { id: "fv", nickname: "Nova", has_session: true, platform: "fanvue" } as AccountMeta]);
    const sw = await screen.findByRole("switch", { name: "Auto-follow Nova" });
    await waitFor(() => expect(screen.getByText("42")).toBeTruthy());
    const row = screen.getByTestId("af-row-fv");
    expect(sw.getAttribute("aria-disabled")).toBe("true");
    expect(sw.getAttribute("title")).toBe("Fanvue has no follow");
    expect(sw.getAttribute("data-oi-reason")).toBe("Fanvue has no follow");
    expect(row.getAttribute("aria-disabled")).toBe("true");
    expect(row.getAttribute("title")).toBe("Fanvue has no follow");
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(sw);
    expect(screen.getByRole("status").textContent).toBe("Fanvue has no follow");
    expect(sw.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(row);
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText("Details")).toBeNull();
    expect(relayPost).not.toHaveBeenCalled();
    expect(relayGet.mock.calls.filter((c) => /\/users\/(?!me$)|auto-follow\/records/.test(String(c[0])))).toEqual([]);

    const live = screen.getByRole("switch", { name: "Auto-follow Alice" });
    expect(live.hasAttribute("disabled")).toBe(false);
    expect(live.hasAttribute("aria-disabled")).toBe(false);
    expect(live.closest("[title]")).toBeNull();
    expect(screen.getByTestId("af-row-a1").hasAttribute("aria-disabled")).toBe(false);
  });

  it("lets a Fanvue Creator's already-on switch turn off, and only off", async () => {
    const stats = { rows: [{ ...STATS.rows[1], account_id: "fv", on: true }] };
    relayGet.mockImplementation((path: string) =>
      Promise.resolve(String(path).startsWith("/admin/auto-follow/stats") ? stats : {}));
    mount([{ id: "fv", nickname: "Nova", has_session: true, platform: "fanvue" } as AccountMeta]);
    const sw = await screen.findByRole("switch", { name: "Auto-follow Nova" });
    await waitFor(() => expect(sw.hasAttribute("disabled")).toBe(false));
    const row = screen.getByTestId("af-row-fv");
    expect(row.getAttribute("title")).toBe("Fanvue has no follow");
    expect(row.hasAttribute("aria-disabled")).toBe(false);
    fireEvent.click(row);
    expect(screen.queryByText("Details")).toBeNull();
    fireEvent.click(sw);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/automation-rules/switch", { account_id: "fv", kind: "auto_follow", enable: false }, { cellAccountId: "fv" }));
  });

  it("keeps a Fansly Creator's row and switch live", async () => {
    mount([{ id: "fs", nickname: "Fay", has_session: true, platform: "fansly" } as AccountMeta]);
    const sw = await screen.findByRole("switch", { name: "Auto-follow Fay" });
    await waitFor(() => expect(sw.hasAttribute("disabled")).toBe(false));
    fireEvent.click(sw);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/automation-rules/switch", { account_id: "fs", kind: "auto_follow", enable: true }, { cellAccountId: "fs" }));
  });

  it("a row click opens the details view with creator card, period tabs, icon chat link, and footer count", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("af-row-a1"));
    await waitFor(() => expect(screen.getByText("Rob")).toBeTruthy());
    expect(screen.getByText("Details")).toBeTruthy();
    expect(screen.getByText("Alice")).toBeTruthy();
    expect(screen.getByText("Last auto-follow:")).toBeTruthy();
    expect(screen.getByText(formatFollowedAt("2026-10-18T09:05:00"))).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Follow history" })).toBeTruthy();
    const tabs = screen.getByRole("radiogroup", { name: "Follow history period" });
    for (const label of ["Total", "Today", "Yesterday", "7 days", "30 days"]) {
      expect(within(tabs).getByRole("radio", { name: label })).toBeTruthy();
    }
    expect(within(tabs).getByRole("radio", { name: "Total" }).getAttribute("aria-checked")).toBe("true");
    for (const h of ["Fans name", "Total spend", "Expiry date", "Follow date", "Actions"]) {
      expect(screen.getByRole("columnheader", { name: new RegExp(h) })).toBeTruthy();
    }
    expect(screen.getByText("$123")).toBeTruthy();
    const chatLink = screen.getByRole("link", { name: "Chat with Rob" });
    expect(chatLink.getAttribute("href")).toBe("/messages-pro/a1/777");
    expect(chatLink.textContent).toBe("");
    expect(chatLink.querySelector("svg")).toBeTruthy();
    expect(screen.getByText("Followed: 1 fans")).toBeTruthy();

    const first = String(relayGet.mock.calls.find((c) => String(c[0]).startsWith("/admin/auto-follow/records"))![0]);
    expect(first).toContain("account_id=a1");
    expect(first).toContain("sort=followed_at");

    fireEvent.click(within(tabs).getByRole("radio", { name: "7 days" }));
    await waitFor(() => expect(relayGet.mock.calls.some((c) =>
      String(c[0]).startsWith("/admin/auto-follow/records") &&
      String(c[0]).includes("start=") && String(c[0]).includes("end="))).toBe(true));
    const startInput = screen.getByLabelText("Start date") as HTMLInputElement;
    const endInput = screen.getByLabelText("End date") as HTMLInputElement;
    expect(startInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(endInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);

    fireEvent.click(within(tabs).getByRole("radio", { name: "Total" }));
    expect(startInput.value).toBe("");
    expect(endInput.value).toBe("");

    fireEvent.change(startInput, { target: { value: "2026-10-01" } });
    expect(within(tabs).getByRole("radio", { name: "Total" }).getAttribute("aria-checked")).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: /Total spend/ }));
    await waitFor(() => expect(relayGet.mock.calls.some((c) =>
      String(c[0]).includes("sort=spend") && String(c[0]).includes("order=desc"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "Auto-Follow" }));
    expect(await screen.findByTestId("af-row-a1")).toBeTruthy();
  });

  it("shows a dash for Last auto-follow when the creator has no follow history", async () => {
    relayGet.mockImplementation((path: string) => {
      const p = String(path);
      if (p.startsWith("/admin/auto-follow/stats")) return Promise.resolve(STATS);
      if (p.startsWith("/admin/auto-follow/records")) return Promise.resolve({ total: 0, rows: [] });
      return Promise.resolve({});
    });
    render(
      <QueryClientProvider client={client}>
        <AutoFollowDetails account={ACCOUNTS[1]} stats={STATS.rows[1]} onBack={() => {}} />
      </QueryClientProvider>,
    );
    expect(screen.getByText("Bella")).toBeTruthy();
    expect(screen.getByText("Last auto-follow:")).toBeTruthy();
    expect(screen.getByText("-")).toBeTruthy();
    expect(await screen.findByText("Followed: 0 fans")).toBeTruthy();
  });

  it("Details reads its period in the browser's zone, like the list's Today/Yesterday, not the report zone", async () => {
    render(
      <QueryClientProvider client={client}>
        <AutoFollowDetails account={ACCOUNTS[0]} stats={STATS.rows[0]} onBack={() => {}} />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-10-01" } });
    const want = new URLSearchParams({ start: toLocalIso("2026-10-01", false, browserTimeZone())! }).toString();
    await waitFor(() => expect(relayGet.mock.calls.some((c) => String(c[0]).includes(want))).toBe(true));
  });

  it("AutoFollowPage renders Auto-Follow as its page header title", () => {
    render(<QueryClientProvider client={client}><AutoFollowPage /></QueryClientProvider>);
    expect(screen.getByRole("heading", { name: "Auto-Follow" })).toBeTruthy();
  });

  it("renders PartialCells and shows em-dash + disabled switch for rows missing from partial stats", async () => {
    relayGet.mockImplementation((path: string) => {
      if (String(path).startsWith("/admin/auto-follow/stats")) {
        return Promise.resolve({ rows: [STATS.rows[0]], failedCells: ["s03"] });
      }
      return Promise.resolve({});
    });
    mount();
    expect(await screen.findByText(/Partial data · s03 unavailable/)).toBeTruthy();
    const row2 = screen.getByTestId("af-row-a2");
    expect(within(row2).getAllByText("—")).toHaveLength(5);
    expect(within(row2).getByRole("switch", { name: "Auto-follow Bella" })).toBeDisabled();
  });
});

describe("Auto-follow copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["follow back note", followBackNote, "onlyfans", "To also follow fans who just subscribed, turn on \"Auto follow back my fans\" in OnlyFans (Settings → Fans and following). Counts here are only the fans Auto-follow followed."],
    ["follow back note", followBackNote, "privacy", "To also follow fans who just subscribed, turn on \"Auto follow back my fans\" in privacy.com.br (Settings → Fans and following). Counts here are only the fans Auto-follow followed."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
