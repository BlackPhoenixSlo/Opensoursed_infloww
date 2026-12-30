import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
let session: { user: object | null; chatter: object | null } = { user: { username: "owner" }, chatter: null };
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }), useOptionalUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [], useAccounts: () => ({ isSuccess: true }) }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { relay } from "@/lib/relay";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { HeaderBell } from "@/components/shell/TopBar";
import { ConsentBanner } from "@/components/shell/ConsentBanner";
import { OfConsentCard } from "@/components/settings/OfConsentCard";
import { consentFixHref } from "@/components/AgencyNotifications";
import { AGENCY_NOTIFICATIONS_KEY, useAgencyList } from "@/components/agencyNotificationsQuery";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const put = relay.put as unknown as Mock;

const LIST = {
  unread: 1,
  pinned: [],
  notifications: [
    { id: 7, kind: "employee_deactivated", text: "Ana was deactivated", account_id: null, employee_id: 3,
      data: null, created_at: "2026-10-20T10:00:00Z", read: false },
    { id: 6, kind: "role_changed", text: "Bo's role changed from Chatter to Manager", account_id: null,
      employee_id: 4, data: null, created_at: "2026-10-19T10:00:00Z", read: true },
  ],
};

function route(path: string) {
  if (path.startsWith("/admin/agency-notifications")) return Promise.resolve(LIST);
  if (path === "/admin/settings/preferences") return Promise.resolve({ tab: "preferences", config: { notifications: { clock_in_missed: false } } });
  return Promise.reject(new Error(`unexpected GET ${path}`));
}

afterEach(() => {
  cleanup();
  get.mockReset(); post.mockReset(); put.mockReset();
  session = { user: { username: "owner" }, chatter: null };
});

const openBell = async () => fireEvent.click(await screen.findByRole("button", { name: "Notifications" }));

const CONSENT = { id: 11, kind: "consent_required", account_id: "15891843", employee_id: null, read: false,
  text: "Ava: OnlyFans needs a signed consent form (NC law). Media mass messages and PPVs fail until the creator signs at onlyfans.com/my/consent-form.",
  data: { name: "Ava", state: "NC" }, created_at: "2026-11-07T21:25:00Z" };

const CONSENT2 = { ...CONSENT, id: 12, account_id: "222", text: "Bea: OnlyFans needs a signed consent form (AL law).",
  data: { name: "Bea", state: "AL" } };

const consentView = (accountId: string, autoAccept: boolean) => ({
  account_id: accountId, auto_accept: autoAccept, required: true, changed: null,
});

describe("a pinned consent row and its banner", () => {
  it("pins the rows on top with nothing to dismiss, each opening its fix, and Mark all read leaves them", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/agency-notifications")) {
        return Promise.resolve({ unread: 2, notifications: LIST.notifications.slice(1), pinned: [CONSENT, CONSENT2] });
      }
      if (path.startsWith("/admin/of-consent/")) {
        return Promise.resolve(consentView(path.slice("/admin/of-consent/".length), false));
      }
      return route(path);
    });
    renderWithProviders(<><ConsentBanner /><HeaderBell /></>);
    const banner = await screen.findByRole("alert");
    expect(banner).toHaveTextContent("Ava, Bea");
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByRole("tab", { name: /Agency/ })).toHaveAttribute("aria-selected", "true");
    const rows = await screen.findAllByTestId("agency-pinned");
    expect(rows).toHaveLength(2);
    for (const [row, n] of [[rows[0], CONSENT], [rows[1], CONSENT2]] as const) {
      expect(row).toHaveTextContent("clears itself once solved");
      expect(row.querySelector("button")).toBeNull();
      expect(row.querySelector("a")?.getAttribute("href") ?? null).toBe(consentFixHref(n.account_id));
    }
    expect(screen.getByRole("button", { name: "Mark all read" })).toBeDisabled();
    fireEvent.click(screen.getByText(CONSENT.text));
    expect(post).not.toHaveBeenCalled();
  });

  it("hides the top banner when all flagged creators have auto-accept enabled, keeping the bell notices", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/agency-notifications")) {
        return Promise.resolve({ unread: 2, notifications: LIST.notifications.slice(1), pinned: [CONSENT, CONSENT2] });
      }
      if (path.startsWith("/admin/of-consent/")) {
        return Promise.resolve(consentView(path.slice("/admin/of-consent/".length), true));
      }
      return route(path);
    });
    renderWithProviders(<><ConsentBanner /><HeaderBell /></>);
    expect(await screen.findByTestId("bell-count")).toHaveTextContent("2");
    await waitFor(() => {
      expect(get).toHaveBeenCalledWith("/admin/of-consent/15891843");
      expect(get).toHaveBeenCalledWith("/admin/of-consent/222");
    });
    expect(document.querySelector("[data-consent-banner]")).toBeNull();
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(false);
    await openBell();
    expect(await screen.findAllByTestId("agency-pinned")).toHaveLength(2);
  });

  it("shows only creators with auto-accept off, hides again once enabled, and re-shows if turned off", async () => {
    const autoAccept: Record<string, boolean> = { "15891843": true, "222": false };
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/agency-notifications")) {
        return Promise.resolve({ unread: 2, notifications: [], pinned: [CONSENT, CONSENT2] });
      }
      if (path.startsWith("/admin/of-consent/")) {
        const id = path.slice("/admin/of-consent/".length);
        return Promise.resolve(consentView(id, autoAccept[id] ?? true));
      }
      return route(path);
    });
    put.mockImplementation((path: string, body: { auto_accept: boolean }) => {
      const id = path.slice("/admin/of-consent/".length);
      autoAccept[id] = body.auto_accept;
      return Promise.resolve(consentView(id, body.auto_accept));
    });
    const qc = makeTestQueryClient();
    qc.setQueryData(ownerAccountsQuery(undefined).queryKey, {
      accounts: [{ id: "15891843", platform: "onlyfans" }, { id: "222", platform: "onlyfans" }],
    });
    renderWithProviders(<><ConsentBanner /><OfConsentCard accountId="222" /></>, qc);
    await waitFor(() => expect(document.querySelector("[data-consent-banner]")).not.toBeNull());
    const banner = document.querySelector("[data-consent-banner]")!;
    expect(banner).toHaveTextContent("Bea");
    expect(banner).not.toHaveTextContent("Ava");
    expect(screen.getByRole("link", { name: "View" })).toHaveAttribute("href", consentFixHref("222"));
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(true);

    const box = await screen.findByRole("checkbox", { name: "Auto-accept OnlyFans consent" });
    fireEvent.click(box);
    await waitFor(() => expect(document.querySelector("[data-consent-banner]")).toBeNull());
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(false);

    fireEvent.click(box);
    await waitFor(() => expect(document.querySelector("[data-consent-banner]")).not.toBeNull());
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(true);

    fireEvent.click(box);
    await waitFor(() => expect(document.querySelector("[data-consent-banner]")).toBeNull());
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(false);
  });

  it("shows when /admin/of-consent fails, without retrying permanent 501 errors", async () => {
    const err501 = Object.assign(new Error("relay 501"), { status: 501 });
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/agency-notifications")) {
        return Promise.resolve({ unread: 1, notifications: [], pinned: [CONSENT] });
      }
      if (path === "/admin/of-consent/15891843") return Promise.reject(err501);
      return route(path);
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, retryDelay: 10 } } });
    render(<QueryClientProvider client={qc}><ConsentBanner /></QueryClientProvider>);
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/of-consent/15891843"));
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
    expect(get.mock.calls.filter(([p]) => p === "/admin/of-consent/15891843")).toHaveLength(1);
    expect(screen.getByRole("alert")).toHaveTextContent("Ava");
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(true);

    get.mockImplementation(() => new Promise(() => {}));
    await act(async () => { void qc.invalidateQueries({ queryKey: ["of-consent"] }); await new Promise((r) => setTimeout(r, 20)); });
    expect(qc.isFetching({ queryKey: ["of-consent"] })).toBe(1);
    expect(screen.getByRole("alert")).toHaveTextContent("Ava");
  });

  it("stays hidden while the first auto-accept read is in flight, then shows once it says off", async () => {
    let answer = (_: unknown) => {};
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/agency-notifications")) {
        return Promise.resolve({ unread: 1, notifications: [], pinned: [CONSENT] });
      }
      if (path === "/admin/of-consent/15891843") return new Promise((resolve) => { answer = resolve; });
      return route(path);
    });
    renderWithProviders(<ConsentBanner />);
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/of-consent/15891843"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.documentElement.hasAttribute("data-root-consent")).toBe(false);
    await act(async () => answer(consentView("15891843", false)));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ava");
  });

  it("shows a row with no account, with nothing to read and View opening the bell", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/agency-notifications")
      ? Promise.resolve({ unread: 1, notifications: [], pinned: [{ ...CONSENT, account_id: null }] })
      : route(path));
    renderWithProviders(<ConsentBanner />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Ava");
    expect(screen.getByRole("button", { name: "View" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "View" })).toBeNull();
    expect(get.mock.calls.filter(([p]) => p.startsWith("/admin/of-consent/"))).toEqual([]);
  });

  it("shows when the auto-accept read is paused offline", () => {
    get.mockImplementation(route);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(AGENCY_NOTIFICATIONS_KEY, { unread: 1, notifications: [], pinned: [CONSENT] });
    onlineManager.setOnline(false);
    try {
      renderWithProviders(<ConsentBanner />, qc);
      expect(screen.getByRole("alert")).toHaveTextContent("Ava");
      expect(get).not.toHaveBeenCalled();
    } finally {
      cleanup();
      onlineManager.setOnline(true);
    }
  });

  it("shows no banner without pinned rows, nor for a chatter", async () => {
    get.mockImplementation(route);
    renderWithProviders(<ConsentBanner />);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    session = { user: null, chatter: { chatter_id: 1 } };
    get.mockReset();
    renderWithProviders(<ConsentBanner />);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(get).not.toHaveBeenCalled();
  });
});

describe("AgencyNotifications in the top bar's one bell", () => {
  it("adds the unread count to the bell, opens on Agency, and reads one row or all of them", async () => {
    get.mockImplementation(route);
    post.mockResolvedValue({ unread: 0 });
    renderWithProviders(<HeaderBell />);
    expect(await screen.findByTestId("bell-count")).toHaveTextContent("1");
    expect(screen.queryByRole("button", { name: /Agency notifications/ })).toBeNull();
    await openBell();
    expect(screen.getByRole("tab", { name: /Agency/ })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(await screen.findByText("Ana was deactivated"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/agency-notifications/7/read"));
    fireEvent.click(screen.getByText("Bo's role changed from Chatter to Manager"));
    fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/agency-notifications/read-all"));
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("dismisses one row with its ✕ and every row up to the newest shown with Clear all", async () => {
    get.mockImplementation(route);
    post.mockResolvedValue({ unread: 0 });
    renderWithProviders(<HeaderBell />);
    await screen.findByTestId("bell-count");
    await openBell();
    await screen.findByText("Ana was deactivated");
    fireEvent.click(screen.getAllByRole("button", { name: "Dismiss" })[0]);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/agency-notifications/7/dismiss"));
    fireEvent.click(screen.getByRole("button", { name: "Clear all" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/agency-notifications/dismiss-all", { up_to_id: 7 }));
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("makes a row with a link (a 2FA relink) open it, and reads the row", async () => {
    const otp = { id: 9, kind: "session_dead", text: "Kim needs a 2FA code on OnlyFans: sign in to Kim's OnlyFans account again with Browserbase login to resume",
      account_id: "acct-k", employee_id: null, data: { reason: "otp_required", href: "/creators?relink=browserbase" },
      created_at: "2026-10-25T10:00:00Z", read: false };
    get.mockImplementation((path: string) => path.startsWith("/admin/agency-notifications")
      ? Promise.resolve({ unread: 2, notifications: [otp, ...LIST.notifications], pinned: [] }) : route(path));
    post.mockResolvedValue({ unread: 0 });
    renderWithProviders(<HeaderBell />);
    expect(await screen.findByTestId("bell-count")).toHaveTextContent("2");
    await openBell();
    const link = await screen.findByRole("link", { name: /needs a 2FA code/ });
    expect(link).toHaveAttribute("href", "/creators?relink=browserbase");
    expect(screen.getByRole("button", { name: /Ana was deactivated/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Ana was deactivated/ })).toBeNull();
    fireEvent.click(link);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/agency-notifications/9/read"));
    expect(screen.queryByRole("link", { name: /needs a 2FA code/ })).toBeNull();
  });

  it("keeps the OnlyFans feed on its own tab, with its \"See all\"", async () => {
    get.mockImplementation(route);
    renderWithProviders(<HeaderBell />);
    await screen.findByTestId("bell-count");
    await openBell();
    fireEvent.click(screen.getByRole("tab", { name: "OnlyFans" }));
    expect(screen.getByRole("link", { name: "See all" })).toHaveAttribute("href", "/notifications");
    expect(screen.queryByText("Ana was deactivated")).toBeNull();
  });

  it("saves a kind's switch, in the Settings tab, into the preferences blob, keeping the others", async () => {
    get.mockImplementation(route);
    put.mockResolvedValue({ ok: true });
    renderWithProviders(<HeaderBell />);
    await screen.findByTestId("bell-count");
    await openBell();
    expect(screen.queryByTestId("agency-kind-switches")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    const missed = await screen.findByRole("checkbox", { name: "Missed clock-ins" });
    await waitFor(() => expect(missed).not.toBeDisabled());
    expect(missed).not.toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "Unsent messages" }));
    await waitFor(() => expect(put).toHaveBeenCalled());
    const [path, body] = put.mock.calls[0];
    expect(path).toMatch(/^\/admin\/settings\/preferences/);
    expect(body).toEqual({ notifications: { clock_in_missed: false, message_unsent: false } });
  });

  it("gives a chatter the bell without an Agency tab, and reads nothing of it", async () => {
    session = { user: null, chatter: { id: 1 } };
    renderWithProviders(<HeaderBell />);
    await openBell();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["OnlyFans", "Settings"]);
    expect(get.mock.calls.some(([p]) => String(p).startsWith("/admin/agency-notifications"))).toBe(false);
  });
});

function DeadSessionProbe() {
  useAgencyList(true);
  return null;
}

describe("dead session polling", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("stops polling and does not retry once /admin/agency-notifications returns 401", async () => {
    vi.useFakeTimers();
    const err401 = Object.assign(new Error("relay 401"), { status: 401 });
    get.mockRejectedValue(err401);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, retryDelay: 1_000 } } });
    render(<QueryClientProvider client={qc}><DeadSessionProbe /></QueryClientProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(get).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(5 * 60_000); });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("keeps polling after a transient 500 error", async () => {
    vi.useFakeTimers();
    const err500 = Object.assign(new Error("relay 500"), { status: 500 });
    get.mockRejectedValue(err500);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><DeadSessionProbe /></QueryClientProvider>);
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(get).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(get.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});
