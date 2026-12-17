import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
let session: { user: object | null; chatter: object | null } = { user: { username: "owner" }, chatter: null };
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }), useOptionalUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [], useAccounts: () => ({ isSuccess: true }) }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));

import { renderWithProviders } from "@/test-utils";
import { relay } from "@/lib/relay";
import { HeaderBell } from "@/components/shell/TopBar";
import { ConsentBanner } from "@/components/shell/ConsentBanner";
import { consentFixHref } from "@/components/AgencyNotifications";
import { useAgencyList } from "@/components/agencyNotificationsQuery";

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

describe("a pinned consent row and its banner", () => {
  it("pins the rows on top with nothing to dismiss, each opening its fix, and Mark all read leaves them", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/agency-notifications")
      ? Promise.resolve({ unread: 2, notifications: LIST.notifications.slice(1), pinned: [CONSENT, CONSENT2] })
      : route(path));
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
