import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type MassQueueResp, type PageParams, type ReadName, type SchedulesResp } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { TZ } from "@/hooks/useScheduledMessages";
import { renderWithProviders } from "@/test-utils";

import { buildQueueQuery, dayQuery, massPaging, QUEUE_MASS_PAGES, queueInitial, type QueueQuery } from "./queueView";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")) };
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});

const flags: FeatureFlags = withFlags({ fansly_manager: true, fanvue_manager: true });
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

const acct = (id: string, nickname: string): AccountMeta =>
  ({ id, nickname, platform: "fanvue", has_session: true, is_active: true, proxy_down: false });
const accounts = [acct("fv-a", "Creator A")];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts } }),
  useActiveAccounts: () => accounts,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

let overrides: FixtureOverrides = {};
let massImpl: ((p?: PageParams) => Promise<MassQueueResp>) | null = null;
let schedImpl: (() => Promise<SchedulesResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(massImpl ? { massMessages: massImpl } : {}), ...(schedImpl ? { schedules: schedImpl } : {}) };
    spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

const stubDesktop = (desktop: boolean) =>
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: desktop && q === "(min-width: 1024px)", media: q, addEventListener() {}, removeEventListener() {},
  }));

let fetchSpy: Mock;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-11-17T12:00:00Z"));
  overrides = {};
  massImpl = null;
  schedImpl = null;
  spied = null;
  nav.replace.mockClear();
  fetchSpy = vi.fn(() => Promise.reject(new Error("a Manager page called fetch")));
  vi.stubGlobal("fetch", fetchSpy);
  stubDesktop(true);
});
afterEach(() => {
  expect(fetchSpy).not.toHaveBeenCalled();
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function openRoute(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const NOV = buildQueueQuery(queueInitial("2026-11"), TZ)!;
const firstMass = (q: QueueQuery) => massPaging(q.massMessages!, []).next;
const dayLink = (label: RegExp) => screen.getByRole("link", { name: label });
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");

describe("Queue month", () => {
  it("uses the calendar's mass rows without opening the mass queue", async () => {
    const fixtures = fixtureFanvueReads();
    schedImpl = async () => ({
      ...await fixtures.schedules(),
      massQueue: { list: (await fixtures.massMessages()).list, partial: false },
    });
    await openRoute("/fanvue-manager/queue?creator=fv-a");
    expect(await screen.findByRole("link", { name: /November 16, 2026, 2 scheduled/ })).toBeInTheDocument();
    expect(reads().schedules.mock.calls).toEqual([[NOV.schedules]]);
    expect(reads().massMessages).not.toHaveBeenCalled();
  });

  it("opens on this month: reads match buildQuery and days count posts plus mass messages", async () => {
    await openRoute("/fanvue-manager/queue?creator=fv-a");
    expect(await screen.findByRole("link", { name: /November 16, 2026, 2 scheduled/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "November 2026" })).toBeInTheDocument();
    expect(reads().schedules.mock.calls).toEqual([[NOV.schedules]]);
    expect(reads().massMessages.mock.calls).toEqual([[firstMass(NOV)]]);
    expect(screen.queryByText(/some may be missing/)).toBeNull();
    expect(dayLink(/November 17, 2026, 2 scheduled/)).toHaveAttribute("href", "/fanvue-manager/queue/2026-11-17?creator=fv-a");
    expect(dayLink(/November 19, 2026, 1 scheduled/)).toHaveTextContent("Post");
    expect(dayLink(/November 20, 2026, 0 scheduled/)).toBeInTheDocument();
    expect(dayLink(/October 26, 2026/)).toHaveAttribute("href", "/fanvue-manager/queue/2026-10-26?creator=fv-a");
    noRefresh(reads().schedules);
  });

  it("next and previous month write the URL and read the new month's buildQuery", async () => {
    await openRoute("/fanvue-manager/queue?creator=fv-a");
    await screen.findByRole("link", { name: /November 16, 2026, 2 scheduled/ });
    await userEvent.click(screen.getByRole("button", { name: "Next month" }));
    expect(nav.replace).toHaveBeenLastCalledWith("/fanvue-manager/queue?creator=fv-a&month=2026-12", { scroll: false });
    const dec = buildQueueQuery(queueInitial("2026-12"), TZ)!;
    await waitFor(() => expect(reads().schedules).toHaveBeenLastCalledWith(dec.schedules));
    expect(await screen.findByText("Nothing scheduled in December 2026.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Previous month" }));
    await userEvent.click(screen.getByRole("button", { name: "Previous month" }));
    const oct = buildQueueQuery(queueInitial("2026-10"), TZ)!;
    await waitFor(() => expect(reads().schedules).toHaveBeenLastCalledWith(oct.schedules));
    expect(screen.getByRole("heading", { name: "October 2026" })).toBeInTheDocument();
  });

  it("Posts drops the mass read and shows only posts; Messages shows only messages", async () => {
    await openRoute("/fanvue-manager/queue?month=2026-11");
    await screen.findByRole("link", { name: /November 16, 2026, 2 scheduled/ });
    await userEvent.click(screen.getByRole("radio", { name: "Posts" }));
    expect(nav.replace).toHaveBeenLastCalledWith("/fanvue-manager/queue?month=2026-11&filter=posts", { scroll: false });
    expect(await screen.findByRole("link", { name: /November 16, 2026, 0 scheduled/ })).toBeInTheDocument();
    expect(dayLink(/November 17, 2026, 1 scheduled/)).toBeInTheDocument();
    const posts = buildQueueQuery({ ...queueInitial("2026-11"), filter: "posts" }, TZ)!;
    expect(posts.massMessages).toBeNull();
    expect(reads().schedules.mock.calls).toEqual([[posts.schedules]]);
    expect(reads().massMessages).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("radio", { name: "Messages" }));
    expect(await screen.findByRole("link", { name: /November 17, 2026, 1 scheduled/ })).not.toHaveTextContent("Post");
    expect(dayLink(/November 19, 2026, 0 scheduled/)).toBeInTheDocument();
  });

  it("a linked month and filter open as linked", async () => {
    await openRoute("/fanvue-manager/queue?month=2026-11&filter=messages");
    expect(await screen.findByRole("link", { name: /November 18, 2026, 2 scheduled/ })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Messages" })).toHaveAttribute("aria-checked", "true");
  });

  it("the first supported month blanks the spillover days before year 1000", async () => {
    await openRoute("/fanvue-manager/queue?month=1000-01");
    expect(await screen.findByRole("heading", { name: "January 1000" })).toBeInTheDocument();
    await screen.findByRole("link", { name: /January 1, 1000/ });
    const links = screen.getAllByRole("link").filter((a) => a.getAttribute("href")?.startsWith("/fanvue-manager/queue/"));
    expect(links.map((a) => a.getAttribute("href")!.slice(-10)).every((d) => d >= "1000-01-01")).toBe(true);
    expect(links).toHaveLength(33);
    expect(document.querySelectorAll("[aria-hidden].min-h-24")).toHaveLength(2);
  });

  it("on a phone shows a day list instead of the grid", async () => {
    stubDesktop(false);
    await openRoute("/fanvue-manager/queue?month=2026-11");
    const list = await screen.findByRole("list");
    expect(within(list).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
      ["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19"].map((d) => `/fanvue-manager/queue/${d}`));
    expect(within(list).getAllByRole("link")[0]).toHaveTextContent("Weekend plans? I've got a little something for you later...");
    expect(screen.queryByText("Mon")).toBeNull();
  });
});

describe("Queue month: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { schedules: state };
    return openRoute("/fanvue-manager/queue?month=2026-11");
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().schedules).toHaveBeenCalled());
    expect(document.querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("an empty month still shows the grid with its empty line", async () => {
    overrides = { schedules: "empty", massMessages: "empty" };
    await openRoute("/fanvue-manager/queue?month=2026-11");
    expect(await screen.findByText("Nothing scheduled in November 2026.")).toBeInTheDocument();
    expect(dayLink(/November 16, 2026, 0 scheduled/)).toBeInTheDocument();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await screen.findByText("Couldn't load the queue.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().schedules).toHaveBeenCalledTimes(2));
    const [a, b] = reads().schedules.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().schedules);
  });

  it("a read the Official API lacks greys month and filter with its reason", async () => {
    await openWith({ lacks: "queue_gap" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:queue_gap"] > p' })).toBeInTheDocument();
    expect(screen.getByRole("radiogroup")).not.toHaveAttribute("aria-describedby");
    for (const el of [screen.getByRole("button", { name: "Next month" }), ...screen.getAllByRole("radio")]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("data-oi-reason", "platform_lacks:queue_gap");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    await userEvent.click(screen.getByRole("button", { name: "Next month" }));
    expect(nav.replace).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.getByText("Reconnect Fanvue")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });

  it("the shim's not-built answer (501 platform_lacks:<method>) greys the page with that reason", async () => {
    overrides = { schedules: { lacks: "schedules" }, massMessages: { lacks: "scheduled_messages" } };
    await openRoute("/fanvue-manager/queue?month=2026-11");
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:schedules"] > p' })).toBeInTheDocument();
    for (const el of [screen.getByRole("button", { name: "Previous month" }), screen.getByRole("radio", { name: "Posts" })]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    expect(screen.queryByRole("link", { name: /November 16, 2026/ })).toBeNull();
    expect(screen.queryByText("Couldn't load the queue.")).toBeNull();
  });
});

describe("Queue month: mass paging", () => {
  it("follows hasMore up to the cap and says the month may be partial", async () => {
    massImpl = async (p) => ({
      hasMore: true,
      list: [{ id: String(700000000509000 + (p?.offset ?? 0)), text: `Synthetic ${p?.offset}`, scheduledDate: "2026-11-20T12:00:00Z", price: 0, mediaCount: 0 }],
    });
    await openRoute("/fanvue-manager/queue?month=2026-11");
    expect(await screen.findByText("Fanvue has more scheduled items than could be loaded, so some may be missing.")).toBeInTheDocument();
    expect(reads().massMessages).toHaveBeenCalledTimes(QUEUE_MASS_PAGES);
    expect(reads().massMessages.mock.calls.map(([p]) => p.offset)).toEqual([0, 50, 100, 150, 200]);
    expect(dayLink(/November 20, 2026, 5 scheduled/)).toBeInTheDocument();
  });

  it("rows outside the month do not stop the paging", async () => {
    massImpl = async (p) => ({
      hasMore: (p?.offset ?? 0) < 100,
      list: [{ id: String(700000000509100 + (p?.offset ?? 0)), text: "Synthetic", scheduledDate: p?.offset ? "2026-11-21T12:00:00Z" : "2025-01-01T12:00:00Z", price: 0, mediaCount: 0 }],
    });
    await openRoute("/fanvue-manager/queue?month=2026-11");
    expect(await screen.findByRole("link", { name: /November 21, 2026, 2 scheduled/ })).toBeInTheDocument();
    expect(reads().massMessages).toHaveBeenCalledTimes(3);
    expect(screen.queryByText(/some may be missing/)).toBeNull();
  });

  it("schedules reporting more (the read has no offset to page) shows the notice on month and day", async () => {
    schedImpl = async () => ({ list: [], hasMore: true });
    await openRoute("/fanvue-manager/queue?month=2026-11");
    expect(await screen.findByText(/some may be missing/)).toBeInTheDocument();
    expect(reads().schedules).toHaveBeenCalledTimes(1);
    cleanup();
    spied = null;
    await openRoute("/fanvue-manager/queue/2026-11-17");
    expect(await screen.findByText(/some may be missing/)).toBeInTheDocument();
  });

  it("stops when the read has no more", async () => {
    massImpl = async (p) => ({ hasMore: (p?.offset ?? 0) < 50, list: [] });
    await openRoute("/fanvue-manager/queue?month=2026-11");
    await screen.findByRole("link", { name: /November 17, 2026/ });
    await waitFor(() => expect(reads().massMessages).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/some may be missing/)).toBeNull();
  });
});

describe("Queue day", () => {
  it("a past day lists what went out, reads match the day query, edit and delete are greyed", async () => {
    await openRoute("/fanvue-manager/queue/2026-11-16?creator=fv-a");
    expect(await screen.findByText("Weekend plans? I've got a little something for you later...")).toBeInTheDocument();
    expect(screen.getByText("Good morning! New week, new set dropping tonight. Who's ready?")).toBeInTheDocument();
    expect(screen.queryByText("Golden hour is my favorite hour")).toBeNull();
    const q = dayQuery("2026-11-16", TZ)!;
    expect(reads().schedules.mock.calls).toEqual([[q.schedules]]);
    expect(reads().massMessages.mock.calls).toEqual([[firstMass(q)]]);
    expect(screen.getAllByText("Went out", { selector: "span" }).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("link", { name: "← Queue" })).toHaveAttribute("href", "/fanvue-manager/queue?month=2026-11&creator=fv-a");
    const edits = screen.getAllByRole("button", { name: /^Edit/ });
    expect(edits).toHaveLength(2);
    for (const b of [...edits, ...screen.getAllByRole("button", { name: /^Delete/ })]) {
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b).toHaveAttribute("data-oi-reason", "not wired: read-only for now");
      expect(b).toHaveAccessibleDescription("Read-only for now");
    }
    await userEvent.click(edits[0]);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
    expect(reads().schedules).toHaveBeenCalledTimes(1);
  });

  it("a future day shows items as scheduled with the mass price", async () => {
    await openRoute("/fanvue-manager/queue/2026-11-18");
    expect(await screen.findByText("Did you get a chance to open what I sent you? I made it with you in mind")).toBeInTheDocument();
    expect(screen.getAllByText("Scheduled", { selector: "span" }).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("Went out", { selector: "span" })).toBeNull();
  });

  it("mass price shows on its day", async () => {
    await openRoute("/fanvue-manager/queue/2026-11-17");
    expect(await screen.findByText("Sunset set from the beach, only for my VIPs")).toBeInTheDocument();
    expect(screen.getByText(/1 media · \$18/)).toBeInTheDocument();
  });

  it.each(["2026-02-30", "2026-11-7", "tomorrow"])("a bad day %s is a 404", async (d) => {
    await expect(openRoute(`/fanvue-manager/queue/${d}`)).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it.each<[string, FixtureState, string, string | null]>([
    ["empty", "empty", "Nothing scheduled on this day.", null],
    ["error", "error", "Couldn't load this day.", null],
    ["lacks", { lacks: "queue_gap" }, "Fanvue's official API doesn't offer this", "platform_lacks:queue_gap"],
  ])("%s state", async (_n, state, text, reason) => {
    overrides = { schedules: state, massMessages: state };
    await openRoute("/fanvue-manager/queue/2026-11-16");
    const shown = await screen.findByText(text, { selector: "p" });
    expect(shown.closest("[data-oi-reason]")?.getAttribute("data-oi-reason") ?? null).toBe(reason);
    expect(screen.queryByRole("button", { name: /^Edit/ })).toBeNull();
  });
});
