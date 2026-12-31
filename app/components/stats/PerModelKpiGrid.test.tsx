import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/contexts/UserContext", async (orig) => {
  const value = () => ({ user: { user_id: "owner-1", username: "owner" }, loading: false });
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: value, useOptionalUser: value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = () => ({ chatter: null });
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: value, useOptionalChatter: value };
});

import { perModelKey, prefetchPerModelCards } from "@/hooks/useStats";
import PerModelKpiGrid, { countsAsOf, ofReadState } from "@/components/stats/PerModelKpiGrid";
import type { AccountMeta } from "@/lib/relay";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { forgetScreenBundles, resetScreenBundles } from "@/lib/screenBundle";
import { jsonRes, renderWithProviders } from "@/test-utils";

const kinds = (tip: number) => ({ ppv: 0, post: 0, tip, subscription: 0, rebill: 0, custom: 0 });
const row = (id: string, cents: number, currency: string | null = "USD") => ({
  account_id: id, display_name: `Creator ${id}`, currency, total_revenue_cents: cents, pending_revenue_cents: 0,
  pending_clears_by: null, revenue_by_kind: kinds(cents), pending_by_kind: kinds(0), new_subs_count: 0,
  messages_sent: 3, ppv_conversions: 1,
});
const ACCOUNTS: AccountMeta[] = [
  { id: "live", has_session: true, is_active: true, proxy_down: false },
  { id: "nosession", has_session: false, is_active: true, proxy_down: false, color: "#ff0088" },
  { id: "dead", has_session: true, session_dead_at: "2026-10-28T09:00:00Z", is_active: true, proxy_down: false },
];

let fetchMock: ReturnType<typeof vi.fn>;
let accounts: () => Promise<Response>;

beforeEach(() => {
  accounts = async () => jsonRes({ accounts: ACCOUNTS, active_account_id: null });
  fetchMock = vi.fn(async (url: string) => {
    const u = new URL(String(url), "http://localhost");
    if (u.pathname === "/admin/stats/per-model") {
      return jsonRes({ per_model: [row("live", 1200), row("nosession", 3400), row("dead", 5600), row("gone", 780, "EUR")] });
    }
    if (u.pathname === "/admin/accounts") return accounts();
    if (u.pathname === "/api/of/v2/users/me") return jsonRes({ id: "live", name: "Live One", username: "liveone", subscribePrice: 0,
      avatarThumbs: { c50: "https://public.onlyfans.com/files/live-c50.jpg" } });
    if (u.pathname === "/api/of/v2/subscriptions/count/all") return jsonRes({ subscribers: { active: 42, all: 50, expired: 8 } });
    if (u.pathname === "/api/of/v2/subscriptions/subscribers/chart") return jsonRes({ subscribers: 7 });
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  resetScreenBundles();
});

const ofReads = () => fetchMock.mock.calls
  .map(([url, init]) => [new URL(String(url), "http://localhost").pathname,
    new Headers((init as RequestInit | undefined)?.headers).get("X-Account-Id")] as const)
  .filter(([path]) => path.startsWith("/api/of/"));

const card = (id: string) =>
  screen.getByText(id, { exact: false, selector: "div.text-\\[10px\\]" }).closest<HTMLElement>("div.p-4")!;

describe("PerModelKpiGrid on a Creator with no live OnlyFans session", () => {
  it("reads OF for the live Creator only, and labels the others from the accounts read", async () => {
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Live One");
    await waitFor(() => expect(within(card("live")).getByText("42")).toBeInTheDocument());

    const sent = ofReads();
    expect(new Set(sent.map(([, id]) => id))).toEqual(new Set(["live"]));
    expect(sent.map(([path]) => path).sort()).toEqual([
      "/api/of/v2/subscriptions/count/all", "/api/of/v2/subscriptions/subscribers/chart", "/api/of/v2/users/me",
    ]);

    const off = within(card("nosession"));
    expect(off.getByText("Not connected")).toBeInTheDocument();
    expect(off.getAllByText("$34").length).toBeGreaterThan(0);
    expect(off.getByText("free")).toBeInTheDocument();
    expect(off.queryByText("…")).toBeNull();
    expect(within(card("dead")).getByText("Disconnected")).toBeInTheDocument();
    expect(within(card("gone")).getByText("Not connected")).toBeInTheDocument();
    expect(within(card("live")).queryByText(/connected/i)).toBeNull();
  });

  it("a non-USD Creator's card reads in its own currency", async () => {
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Live One");
    const gone = within(card("gone"));
    expect(gone.getAllByText("€7.80")).toHaveLength(2);
    expect(gone.queryByText(/\$/)).toBeNull();
  });

  it("keeps OnlyFans KPIs when a roster refetch fails", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { queryKey } = ownerAccountsQuery("owner-1");
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />, client);
    await waitFor(() => expect(within(card("live")).getByText("7")).toBeInTheDocument());

    accounts = async () => jsonRes({ detail: "roster unavailable" }, 503);
    await act(async () => {
      await client.refetchQueries({ queryKey });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(client.getQueryState(queryKey)?.status).toBe("error");
    expect(within(card("live")).getByText("7")).toBeInTheDocument();
    expect(within(card("nosession")).getByText("Not connected")).toBeInTheDocument();
  });

  it("shows the live Creator's OF logo and the others' coloured initial, with no OF read for the others", async () => {
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Live One");
    const logo = await waitFor(() => {
      const img = card("live").querySelector<HTMLImageElement>("[data-model-avatar] img");
      expect(img).not.toBeNull();
      return img!;
    });
    expect(logo.getAttribute("src")).toContain("live-c50.jpg");
    const initial = card("nosession").querySelector<HTMLElement>("[data-model-avatar] > span")!;
    expect(initial).toHaveTextContent("C");
    expect(initial).toHaveStyle({ background: "#ff0088" });
    expect(new Set(ofReads().map(([, id]) => id))).toEqual(new Set(["live"]));
  });

  it("sends no OF read before the accounts read answers", async () => {
    let answer!: () => void;
    accounts = () => new Promise((done) => { answer = () => done(jsonRes({ accounts: ACCOUNTS, active_account_id: null })); });
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Creator nosession");
    expect(ofReads()).toHaveLength(0);
    answer();
    await screen.findByText("Live One");
    expect(new Set(ofReads().map(([, id]) => id))).toEqual(new Set(["live"]));
  });
});

describe("PerModelKpiGrid on a Fansly Creator, which lacks the subscribers chart", () => {
  const FROM = "2026-10-26T07:00:00.000Z";
  const TO = "2026-11-02T07:59:59.999Z";
  const MIXED: AccountMeta[] = [
    { id: "live", has_session: true, is_active: true, proxy_down: false },
    { id: "flfree", platform: "fansly", has_session: true, is_active: true, proxy_down: false },
    { id: "flpaid", platform: "fansly", has_session: true, is_active: true, proxy_down: false },
  ];
  const profiles: Record<string, object> = {
    live: { id: "live", name: "Live One", subscribePrice: 0 },
    flfree: { id: "flfree", name: "Fansly Free", subscribePrice: 0 },
    flpaid: { id: "flpaid", name: "Fansly Paid", subscribePrice: 9.99 },
  };
  const kpi = (id: string, label: string) =>
    within(card(id)).getByText(label).closest("div")!.querySelector("dd")!.textContent;

  beforeEach(() => {
    forgetScreenBundles();
    accounts = async () => jsonRes({ accounts: MIXED, active_account_id: null });
    const base = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const u = new URL(String(url), "http://localhost");
      const id = new Headers(init?.headers).get("X-Account-Id") ?? "";
      if (u.pathname === "/admin/screens/dashboard") {
        return jsonRes({ answers: ["live", "flfree", "flpaid"].map((a) => ({ accountId: a, read: "newFans", body: { subscribers: 9 } })) });
      }
      if (u.pathname === "/admin/stats/per-model") {
        return jsonRes({ per_model: [row("live", 1200), row("flfree", 3400), { ...row("flpaid", 3400), new_subs_count: 4 }] });
      }
      if (u.pathname === "/api/of/v2/users/me") return jsonRes(profiles[id]);
      return base(url, init);
    });
  });

  it("hides the chart and its cached value if the roster request fails", async () => {
    accounts = async () => jsonRes({ detail: "roster unavailable" }, 503);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    client.setQueryData(["of-new-fans", "flfree", FROM, TO], 99);
    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />, client);
    await screen.findByText("Fansly Free");

    expect(kpi("flfree", "New fans (30d)")).toBe("—");
    expect(ofReads().filter(([path]) => path.endsWith("/subscribers/chart"))).toEqual([]);
  });

  it("settles the free card's New fans and LTV to — over a stale cached 0 and a warm bundle value, with no chart read; the paid card keeps New subs and LTV", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    client.setQueryData(["of-new-fans", "flfree", FROM, TO], 0);
    client.setQueryData(["of-new-fans", "flpaid", FROM, TO], 0);
    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />, client);
    await screen.findByText("Fansly Free");
    await screen.findByText("Fansly Paid");
    await waitFor(() => expect(kpi("live", "New fans (30d)")).toBe("7"));
    await waitFor(() => expect(within(card("flfree")).getByText("free")).toBeInTheDocument());

    expect(kpi("flfree", "New fans (30d)")).toBe("—");
    expect(kpi("flfree", "LTV")).toBe("—");
    expect(kpi("flpaid", "New subs")).toBe("4");
    expect(kpi("flpaid", "LTV")).toBe("$8.50");
    expect(ofReads().filter(([path, id]) => path === "/api/of/v2/subscriptions/subscribers/chart" && id !== "live")).toEqual([]);
  });
});

describe("PerModelKpiGrid's card copy", () => {
  it("labels its revenue gross, and New subs / LTV say what is counted (sub starts, free and trial on the roster too)", async () => {
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => new URL(String(url), "http://localhost").pathname === "/admin/stats/per-model"
      ? jsonRes({ per_model: [{ ...row("nosession", 3400), revenue_by_kind: { ...kinds(0), subscription: 3400 }, new_subs_count: 4 }] })
      : base(url));
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Creator nosession");
    const c = within(card("nosession"));
    expect(c.getByText("total revenue · gross")).toBeInTheDocument();
    const newSubs = c.getByText("New subs").closest("div")!.getAttribute("title")!;
    expect(newSubs).not.toMatch(/NOT counted|PAID/);
    expect(newSubs).toMatch(/free and trial/);
    expect(c.getByText("LTV").closest("div")!.getAttribute("title")).not.toMatch(/PAID/);
  });
});

describe("PerModelKpiGrid's New subs → spent row (AE only)", () => {
  const win = (of_subs: number, spent: number) => ({
    of_subs, source: "of_chart", seen: of_subs, deleted: 0, new_fans: of_subs, returning: 0, spent, usd: 0, partial: false });
  it("shows spent / OF new subs per window, collecting where data is short, and nothing without the key", async () => {
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => new URL(String(url), "http://localhost").pathname === "/admin/stats/per-model"
      ? jsonRes({ per_model: [
        { ...row("nosession", 3400), new_subs_spent: { covered_since: "2026-12-15T10:00:00", "24h": win(128, 10), "48h": null, "7d": null, "30d": win(1415, 141) } },
        row("dead", 5600)] })
      : base(url));
    renderWithProviders(<PerModelKpiGrid from="2026-10-26T07:00:00.000Z" to="2026-11-02T07:59:59.999Z" />);
    await screen.findByText("Creator nosession");
    const box = card("nosession").querySelector<HTMLElement>("[data-new-subs-spent]")!;
    const c = within(box);
    expect(c.getByText("10/128")).toBeInTheDocument();
    expect(c.getByText("7.8%")).toBeInTheDocument();
    expect(c.getByText("141/1,415")).toBeInTheDocument();
    expect(c.getAllByText("collecting")).toHaveLength(2);
    expect(c.getByText("30d").closest("div")!.getAttribute("title")).toMatch(/OF new subs: 1,415/);
    expect(card("dead").querySelector("[data-new-subs-spent]")).toBeNull();
  });
});

describe("countsAsOf", () => {
  const now = Date.parse("2026-12-17T12:00:00Z");
  it.each([
    ["fresh reads", "2026-12-17T11:45:00Z", "2026-12-17T11:50:00Z", null],
    ["no reads", null, null, null],
    ["active read 3h old", "2026-12-17T09:00:00Z", "2026-12-17T11:50:00Z", "3 h ago"],
    ["new-fans read 41 min old", "2026-12-17T11:59:00Z", "2026-12-17T11:19:00Z", "41 min ago"],
  ])("%s", (_name, active_at, new_fans_at, want) => {
    expect(countsAsOf({ active_at, new_fans_at }, now)).toBe(want);
  });
});

describe("ofReadState", () => {
  const pending = { isPending: true, isError: false };
  const done = { isPending: false, isError: false };
  const offline = (a: AccountMeta | undefined) => {
    const s = ofReadState(a, done);
    return s && { live: s.live, label: s.conn?.label ?? null, tone: s.conn?.tone ?? null };
  };
  it("waits for the accounts read, then follows has_session, session_dead_at and is_active", () => {
    expect(ofReadState(undefined, pending)).toBeNull();
    expect(offline(ACCOUNTS[0])).toEqual({ live: true, label: null, tone: null });
    expect(offline(ACCOUNTS[1])).toEqual({ live: false, label: "Not connected", tone: "muted" });
    expect(offline(ACCOUNTS[2])).toEqual({ live: false, label: "Disconnected", tone: "err" });
    expect(offline({ id: "off", has_session: true, is_active: false, proxy_down: false })).toEqual({ live: false, label: "—", tone: "muted" });
  });
  it("labels a Creator the answered list lacks Not connected; a failed list reads OF as before", () => {
    expect(offline(undefined)).toEqual({ live: false, label: "Not connected", tone: "muted" });
    expect(ofReadState(undefined, { isPending: false, isError: true })).toEqual({ live: true, conn: null });
    expect(ofReadState(ACCOUNTS[1], { isPending: true, isError: true })).toEqual({ live: true, conn: null });
  });
});

describe("PerModelKpiGrid T1 golden output across platforms", () => {
  const FROM = "2026-10-26T07:00:00.000Z";
  const TO = "2026-11-02T07:59:59.999Z";
  const PLATFORMS: AccountMeta[] = [
    { id: "of-free", platform: "onlyfans", has_session: true, is_active: true, proxy_down: false },
    { id: "of-paid", platform: "onlyfans", has_session: true, is_active: true, proxy_down: false },
    { id: "of-zero", platform: "onlyfans", has_session: true, is_active: true, proxy_down: false },
    { id: "fl-free", platform: "fansly", has_session: true, is_active: true, proxy_down: false },
    { id: "fv-free", platform: "fanvue", has_session: true, is_active: true, proxy_down: false },
    { id: "pv-free", platform: "privacy", has_session: true, is_active: true, proxy_down: false },
  ];
  const PROFILES: Record<string, object> = {
    "of-free": { id: "of-free", name: "OF Free", username: "offree", subscribePrice: 0 },
    "of-paid": { id: "of-paid", name: "OF Paid", username: "ofpaid", subscribePrice: 12.99 },
    "of-zero": { id: "of-zero", name: "OF Zero", username: "ofzero", subscribePrice: 0 },
    "fl-free": { id: "fl-free", name: "Fansly Free", username: "flfree", subscribePrice: 0 },
    "fv-free": { id: "fv-free", name: "Fanvue Free", username: "fvfree", subscribePrice: 0 },
    "pv-free": { id: "pv-free", name: "Privacy Free", username: "pvfree", subscribePrice: 0 },
  };
  const COUNTS: Record<string, number> = {
    "of-free": 100, "of-paid": 200, "of-zero": 0, "fl-free": 50, "fv-free": 80, "pv-free": 40,
  };
  const CHARTS: Record<string, number> = { "of-free": 10, "of-paid": 25, "of-zero": 0, "fv-free": 8 };
  const kpi = (id: string, label: string) =>
    within(card(id)).getByText(label).closest("div")!.querySelector("dd")!.textContent;

  it("matches golden KPI values and zero-vs-unavailable semantics on all platforms", async () => {
    forgetScreenBundles();
    accounts = async () => jsonRes({ accounts: PLATFORMS, active_account_id: null });
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const u = new URL(String(url), "http://localhost");
      const id = new Headers(init?.headers).get("X-Account-Id") ?? "";
      if (u.pathname === "/admin/stats/per-model") {
        return jsonRes({
          per_model: [
            row("of-free", 5000),
            { ...row("of-paid", 10000), new_subs_count: 5 },
            row("of-zero", 0),
            row("fl-free", 2500),
            row("fv-free", 4000),
            row("pv-free", 2000),
          ],
        });
      }
      if (u.pathname === "/admin/accounts") return accounts();
      if (u.pathname === "/api/of/v2/users/me") return jsonRes(PROFILES[id]);
      if (u.pathname === "/api/of/v2/subscriptions/count/all") return jsonRes({ subscribers: { active: COUNTS[id] } });
      if (u.pathname === "/api/of/v2/subscriptions/subscribers/chart") return jsonRes({ subscribers: CHARTS[id] ?? 0 });
      return jsonRes({ detail: "unmocked" }, 404);
    });

    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />);
    await screen.findByText("OF Free");
    await waitFor(() => expect(kpi("fv-free", "New fans (30d)")).toBe("8"));
    await waitFor(() => expect(kpi("of-zero", "Fans")).toBe("0"));

    expect([kpi("of-free", "Fans"), kpi("of-free", "New fans (30d)"), kpi("of-free", "LTV"), kpi("of-free", "ARPU")])
      .toEqual(["100", "10", "$5", "$0.50"]);
    expect([kpi("of-paid", "Fans"), kpi("of-paid", "New subs"), kpi("of-paid", "LTV"), kpi("of-paid", "ARPU")])
      .toEqual(["200", "5", "$20", "$0.50"]);
    expect([kpi("of-zero", "Fans"), kpi("of-zero", "New fans (30d)"), kpi("of-zero", "LTV"), kpi("of-zero", "ARPU")])
      .toEqual(["0", "0", "—", "—"]);
    expect([kpi("fl-free", "Fans"), kpi("fl-free", "New fans (30d)"), kpi("fl-free", "LTV"), kpi("fl-free", "ARPU")])
      .toEqual(["50", "—", "—", "$0.50"]);
    expect([kpi("fv-free", "Fans"), kpi("fv-free", "New fans (30d)"), kpi("fv-free", "LTV"), kpi("fv-free", "ARPU")])
      .toEqual(["80", "8", "$5", "$0.50"]);
    expect([kpi("pv-free", "Fans"), kpi("pv-free", "New fans (30d)"), kpi("pv-free", "LTV"), kpi("pv-free", "ARPU")])
      .toEqual(["40", "—", "—", "$0.50"]);
    expect(ofReads().filter(([path, id]) => path === "/api/of/v2/subscriptions/subscribers/chart" && (id === "fl-free" || id === "pv-free"))).toEqual([]);
  });
});

describe("PerModelKpiGrid T6/T8 snapshot rendering and manual refresh", () => {
  const FROM = "2026-10-26T07:00:00.000Z";
  const TO = "2026-11-02T07:59:59.999Z";
  const kpi = (id: string, label: string) =>
    within(card(id)).getByText(label).closest("div")!.querySelector("dd")!.textContent;

  it("renders DB snapshots with zero browser OF calls and supports manual refresh=true", async () => {
    const requested: string[] = [];
    let refreshed = false;
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url), "http://localhost");
      requested.push(u.pathname + u.search);
      if (u.pathname === "/admin/accounts") return accounts();
      if (u.pathname === "/admin/stats/per-model") {
        if (u.searchParams.get("refresh") === "true") refreshed = true;
        return jsonRes({
          per_model: [{
            ...row("live", 5000),
            card: {
              profile: { id: "live", name: "Live Snap", username: "livesnap", subscribePrice: 0 },
              active_fans: refreshed ? 125 : 100,
              new_fans: refreshed ? 12 : 10,
              profile_at: "2026-12-17T10:00:00Z",
              active_at: "2026-12-17T10:00:00Z",
              new_fans_at: "2026-12-17T10:00:00Z",
              coverage: "complete",
              refreshing: false,
            },
          }],
        });
      }
      return jsonRes({ detail: "unmocked" }, 404);
    });

    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />);
    await screen.findByText("Live Snap");
    expect([kpi("live", "Fans"), kpi("live", "New fans (30d)"), kpi("live", "LTV"), kpi("live", "ARPU")])
      .toEqual(["100", "10", "$5", "$0.50"]);
    expect(ofReads()).toEqual([]);
    expect(requested.some((p) => p.includes("cards=true"))).toBe(true);
    expect(requested.some((p) => p.startsWith("/admin/screens/dashboard"))).toBe(false);

    const btn = screen.getByRole("button", { name: "Refresh model cards" });
    await act(async () => {
      btn.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    await waitFor(() => expect(kpi("live", "Fans")).toBe("125"));
    expect(kpi("live", "New fans (30d)")).toBe("12");
    expect(requested.some((p) => p.includes("refresh=true"))).toBe(true);
    expect(ofReads()).toEqual([]);
  });

  it("schedules a bounded 3s DB recheck when any card reports refreshing=true", async () => {
    const timeouts: number[] = [];
    const origSetTimeout = globalThis.setTimeout;
    const spy = vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: TimerHandler, ms?: number, ...args: unknown[]) => {
      if (typeof ms === "number" && ms >= 1000) timeouts.push(ms);
      return origSetTimeout(fn, ms, ...args);
    }) as typeof setTimeout);
    try {
      fetchMock.mockImplementation(async (url: string) => {
        const u = new URL(String(url), "http://localhost");
        if (u.pathname === "/admin/accounts") return accounts();
        if (u.pathname === "/admin/stats/per-model") {
          return jsonRes({
            per_model: [{
              ...row("live", 5000),
              card: {
                profile: { id: "live", name: "Live Snap", username: "livesnap", subscribePrice: 0 },
                active_fans: null,
                new_fans: null,
                profile_at: null,
                active_at: null,
                new_fans_at: null,
                coverage: "missing",
                refreshing: true,
              },
            }],
          });
        }
        return jsonRes({ detail: "unmocked" }, 404);
      });
      renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />);
      await screen.findByText("Live Snap");
      await waitFor(() => expect(timeouts).toContain(3000));
      expect(ofReads()).toEqual([]);
    } finally {
      spy.mockRestore();
    }
  });

  it("shows PartialCells even when per_model is empty due to a failed Cell", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url), "http://localhost");
      if (u.pathname === "/admin/accounts") return accounts();
      if (u.pathname === "/admin/stats/per-model") return jsonRes({ per_model: [], failedCells: ["s03"] });
      return jsonRes({ detail: "unmocked" }, 404);
    });
    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />);
    expect(await screen.findByText(/Partial data · s03 unavailable/)).toBeInTheDocument();
    expect(screen.getByText("No model activity in this window.")).toBeInTheDocument();
  });

  it("reuses fresh prefetched per-model card data on mount without a duplicate request", async () => {
    let perModelCalls = 0;
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url), "http://localhost");
      if (u.pathname === "/admin/accounts") return accounts();
      if (u.pathname === "/admin/stats/per-model") {
        perModelCalls += 1;
        return jsonRes({
          per_model: [{
            ...row("live", 5000),
            card: {
              profile: { id: "live", name: "Live Snap", username: "livesnap", subscribePrice: 0 },
              active_fans: 100, new_fans: 10,
              profile_at: "2026-12-17T10:00:00Z", active_at: "2026-12-17T10:00:00Z", new_fans_at: "2026-12-17T10:00:00Z",
              coverage: "complete", refreshing: false,
            },
          }],
        });
      }
      return jsonRes({ detail: "unmocked" }, 404);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    prefetchPerModelCards(qc, FROM, TO);
    await waitFor(() => expect(qc.getQueryData(perModelKey(FROM, TO, { cards: true }))).toBeDefined());

    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />, qc);
    expect(await screen.findByText("Live Snap")).toBeInTheDocument();
    expect(perModelCalls).toBe(1);
  });

  it.each([["recovers", true], ["stays partial", false]])("re-reads a partial prefetched answer once on mount: the failed Cell %s", async (_name, recovers) => {
    let perModelCalls = 0;
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url), "http://localhost");
      if (u.pathname === "/admin/accounts") return accounts();
      if (u.pathname === "/admin/stats/per-model") {
        perModelCalls += 1;
        return perModelCalls > 1 && recovers
          ? jsonRes({ per_model: [row("nosession", 3400), row("dead", 5600)] })
          : jsonRes({ per_model: [row("nosession", 3400)], failedCells: ["s03"] });
      }
      return jsonRes({ detail: "unmocked" }, 404);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    prefetchPerModelCards(qc, FROM, TO);
    await waitFor(() => expect(qc.getQueryData(perModelKey(FROM, TO, { cards: true }))).toBeDefined());
    expect(perModelCalls).toBe(1);

    renderWithProviders(<PerModelKpiGrid from={FROM} to={TO} />, qc);
    await waitFor(() => expect(perModelCalls).toBe(2));
    if (recovers) {
      expect(await screen.findByText("Creator dead")).toBeInTheDocument();
      expect(screen.queryByText(/Partial data/)).toBeNull();
    }
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(perModelCalls).toBe(2);
    if (!recovers) expect(screen.getByText(/Partial data · s03 unavailable/)).toBeInTheDocument();
  });
});
