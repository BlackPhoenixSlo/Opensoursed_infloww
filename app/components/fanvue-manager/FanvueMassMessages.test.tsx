import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type MassQueueResp, type PageParams, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import { relay, RelayError } from "@/lib/relay";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { MASS_INITIAL, MASS_PAGE, MASS_STATE, buildMassQuery, massState } from "./massMessagesView";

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

const flags: FeatureFlags = { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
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

let overrides: FixtureOverrides = {};
let massImpl: ((p?: PageParams) => Promise<MassQueueResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(massImpl ? { massMessages: massImpl } : {}) };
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
  spied = null;
  massImpl = null;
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

const URL_ = "/fanvue-manager/mass-messages";
const texts = () => screen.getAllByRole("listitem").map((li) => within(li).getByText(/^(Good morning! New week|Sunset set from the beach|Going live tonight|Thank you for an amazing|Flash sale|Synthetic)/).textContent);
const row = (text: RegExp) => screen.getByText(text).closest("li")!;
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");
const rows = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({
  id: String(700000000509000 + from + i), text: `Synthetic ${from + i}`,
  scheduledDate: new Date(Date.UTC(2026, 10, 10, 0, 0) - (from + i) * 3_600_000).toISOString(), price: 0, mediaCount: 0, userLists: [],
}));

describe("Mass messages", () => {
  it("lists newest first with counts; the read matches buildQuery", async () => {
    await openRoute(URL_);
    expect(await screen.findByText("Going live tonight at 9, come hang out with me")).toBeInTheDocument();
    expect(texts()).toEqual(["Going live tonight at 9, come hang out with me", "Sunset set from the beach, only for my VIPs", "Good morning! New week, new set dropping tonight. Who's ready?", "Thank you for an amazing weekend, here's a little gift", "Flash sale ends at midnight"]);
    expect(screen.getByText("5 shown · 2 sent · 2 scheduled · 1 unsent")).toBeInTheDocument();
    expect(screen.getByText(/1 media · 1 list · \$18/)).toBeInTheDocument();
    const thanks = row(/^Thank you for an amazing/);
    expect(within(thanks).getByText("Sent")).toBeInTheDocument();
    expect(within(thanks).getByText("Nov 15, 2026", { exact: false })).toBeInTheDocument();
    expect(within(thanks).getByText("0 media · 1 list · Free · Sent to 128")).toBeInTheDocument();
    expect(reads().massMessages.mock.calls).toEqual(buildMassQuery(MASS_STATE)!.map((p) => [p]));
    expect(screen.queryByText(/Filters apply to the/)).toBeNull();
    noRefresh(reads().massMessages);
  });

  it("Sent and Scheduled filter, Oldest sorts, and none of it reads again", async () => {
    await openRoute(URL_);
    await screen.findByText("Going live tonight at 9, come hang out with me");
    await userEvent.click(screen.getByRole("radio", { name: "Sent" }));
    expect(texts()).toEqual(["Good morning! New week, new set dropping tonight. Who's ready?", "Thank you for an amazing weekend, here's a little gift", "Flash sale ends at midnight"]);
    await userEvent.click(screen.getByRole("radio", { name: "Scheduled" }));
    expect(texts()).toEqual(["Going live tonight at 9, come hang out with me", "Sunset set from the beach, only for my VIPs"]);
    await userEvent.click(screen.getByRole("radio", { name: "Oldest" }));
    expect(texts()).toEqual(["Sunset set from the beach, only for my VIPs", "Going live tonight at 9, come hang out with me"]);
    expect(reads().massMessages.mock.calls).toEqual(buildMassQuery({ view: { ...MASS_INITIAL, filter: "scheduled", sort: "oldest" }, loaded: 1 })!.map((p) => [p]));
  });

  it("a date range narrows the list; a refused range shows why and sends no read", async () => {
    await openRoute(URL_);
    await screen.findByText("Going live tonight at 9, come hang out with me");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-17" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Pick both a start and an end date.");
    expect(screen.queryByRole("listitem")).toBeNull();
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-11-17" } });
    expect(await screen.findByText("Sunset set from the beach, only for my VIPs")).toBeInTheDocument();
    expect(texts()).toEqual(["Sunset set from the beach, only for my VIPs"]);
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-18" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The end date can't be before the start date.");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2024-11-18" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Selected time frame cannot be more than a year");
    expect(buildMassQuery({ view: { ...MASS_INITIAL, range: { from: "2024-11-18", to: "2026-11-17" } }, loaded: 1 })).toBeNull();
    expect(reads().massMessages).toHaveBeenCalledTimes(1);
  });

  it("Load more reads the next page from buildQuery; filter, sort and range keep the loaded pages", async () => {
    massImpl = async (p) => ({ list: rows(p?.offset ? 3 : MASS_PAGE, p?.offset ?? 0), hasMore: !p?.offset });
    await openRoute(URL_);
    await screen.findByText("Synthetic 0");
    expect(screen.getAllByRole("listitem")).toHaveLength(MASS_PAGE);
    expect(screen.getByText(/Filters apply to the 20 loaded\. Load more for the rest\./)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Synthetic 22")).toBeInTheDocument();
    const loaded = massState(MASS_STATE, { type: "more", cursor: MASS_PAGE });
    expect(reads().massMessages.mock.calls).toEqual(buildMassQuery(loaded)!.map((p) => [p]));
    expect(screen.getAllByRole("listitem")).toHaveLength(MASS_PAGE + 3);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(screen.queryByText(/Filters apply to the/)).toBeNull();
    await userEvent.click(screen.getByRole("radio", { name: "Oldest" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(MASS_PAGE + 3);
    expect(texts()[0]).toBe("Synthetic 22");
    await userEvent.click(screen.getByRole("radio", { name: "Sent" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(MASS_PAGE + 3);
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-01" } });
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-11-30" } });
    expect(await screen.findByText("Synthetic 22")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(MASS_PAGE + 3);
    expect(reads().massMessages).toHaveBeenCalledTimes(2);
  });

  it("Load more after a filter change reads the page past the loaded ones", async () => {
    massImpl = async (p) => ((p?.offset ?? 0) < 2 * MASS_PAGE
      ? { list: rows(MASS_PAGE, p?.offset ?? 0), hasMore: true }
      : { list: rows(3, p!.offset!), hasMore: false });
    await openRoute(URL_);
    await screen.findByText("Synthetic 0");
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Synthetic 39")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Oldest" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(2 * MASS_PAGE);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Synthetic 42")).toBeInTheDocument();
    expect(reads().massMessages.mock.calls.map(([p]) => p.offset)).toEqual([0, 20, 40]);
    expect(screen.getAllByRole("listitem")).toHaveLength(2 * MASS_PAGE + 3);
    expect(texts()[0]).toBe("Synthetic 42");
  });

  it("New mass message is greyed Not wired, described, and does nothing; Unsend shows only where the relay says it can", async () => {
    await openRoute(URL_);
    await screen.findByText("Going live tonight at 9, come hang out with me");
    const send = screen.getByRole("button", { name: /^New mass message/ });
    expect(send).toHaveAttribute("aria-disabled", "true");
    expect(send).toHaveAttribute("data-oi-reason", "not wired: read-only for now");
    expect(send).toHaveAccessibleDescription("Read-only for now");
    await userEvent.click(send);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
    const unsend = screen.getAllByRole("button", { name: /^Unsend/ });
    expect(unsend).toHaveLength(1);
    expect(unsend[0]).not.toHaveAttribute("aria-disabled");
    expect(row(/^Thank you for an amazing/)).toContainElement(unsend[0]);
    for (const [text, badge] of [[/^Going live tonight/, "Scheduled"], [/^Good morning! New week/, "Sent"], [/^Flash sale/, "Unsent"]] as const) {
      expect(within(row(text)).getByText(badge)).toBeInTheDocument();
      expect(within(row(text)).queryByRole("button", { name: /^Unsend/ })).toBeNull();
    }
    expect(within(row(/^Flash sale/)).queryByText("Sent")).toBeNull();
    expect(reads().massMessages).toHaveBeenCalledTimes(1);
  });

  describe("Unsend", () => {
    const spies: { mockRestore(): void }[] = [];
    const del = () => {
      const m = vi.spyOn(relay, "delete");
      spies.push(m);
      return m;
    };
    afterEach(() => {
      for (const m of spies.splice(0)) m.mockRestore();
    });
    const unsendSent = () => within(row(/^Thank you for an amazing/)).getByRole("button", { name: /^Unsend/ });

    it("asks first; cancel sends nothing, confirm DELETEs the queue id and reads the list again", async () => {
      const d = del().mockResolvedValue({});
      const base = fixtureFanvueReads().massMessages;
      massImpl = async (p) => {
        const r = await base(p);
        return d.mock.calls.length ? { ...r, list: r.list.map((m) => (m.id === "700000000500204" ? { ...m, isCanceled: true, canUnsend: false } : m)) } : r;
      };
      const confirm = vi.fn(() => false);
      vi.stubGlobal("confirm", confirm);
      await openRoute(URL_);
      await screen.findByText("Going live tonight at 9, come hang out with me");
      await userEvent.click(unsendSent());
      expect(confirm).toHaveBeenCalledWith("Unsend this mass message? Fans who got it won't see it anymore.");
      expect(d).not.toHaveBeenCalled();
      confirm.mockReturnValue(true);
      await userEvent.click(unsendSent());
      await waitFor(() => expect(d.mock.calls).toEqual([["/api/of/v2/messages/queue/700000000500204", { accountId: "fv-a" }]]));
      expect(await screen.findByRole("status")).toHaveTextContent("Mass message unsent");
      await waitFor(() => expect(reads().massMessages).toHaveBeenCalledTimes(2));
      expect(await within(row(/^Thank you for an amazing/)).findByText("Unsent")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Unsend/ })).toBeNull();
    });

    it("a refused unsend shows plain text, not the code, and reads nothing", async () => {
      del().mockRejectedValue(new RelayError(501, { detail: "platform_lacks:mass_unsend" }, "platform_lacks:mass_unsend"));
      vi.stubGlobal("confirm", () => true);
      await openRoute(URL_);
      await screen.findByText("Going live tonight at 9, come hang out with me");
      await userEvent.click(unsendSent());
      expect(await screen.findByRole("status")).toHaveTextContent("Fanvue doesn't support this");
      expect(screen.getByRole("status")).not.toHaveTextContent(/platform_lacks/);
      expect(reads().massMessages).toHaveBeenCalledTimes(1);
    });
  });

  it("on a phone the rows stack and the range picker spans the width", async () => {
    stubDesktop(false);
    await openRoute(URL_);
    expect(await screen.findByText("Going live tonight at 9, come hang out with me")).toBeInTheDocument();
    expect(screen.getByLabelText("Start date").parentElement).toHaveClass("max-lg:w-full");
  });
});

describe("Mass messages: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { massMessages: state };
    return openRoute(URL_);
  };
  const section = () => screen.getByRole("region", { name: "Mass messages" });

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().massMessages).toHaveBeenCalled());
    expect(section().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(section()).findByText("No mass messages yet.")).toBeInTheDocument();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await screen.findByText("Couldn't load mass messages.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().massMessages).toHaveBeenCalledTimes(2));
    const [a, b] = reads().massMessages.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().massMessages);
  });

  it("a read the Official API lacks greys the list, filter, sort and range with its reason", async () => {
    await openWith({ lacks: "mass_gap" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:mass_gap"] > p' })).toBeInTheDocument();
    for (const g of screen.getAllByRole("radiogroup")) expect(g).not.toHaveAttribute("aria-describedby");
    const greyed = [section(), ...screen.getAllByRole("radio"), screen.getByRole("button", { name: /^Date range/ })];
    expect(greyed).toHaveLength(7);
    for (const el of greyed) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("data-oi-reason", "platform_lacks:mass_gap");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    await userEvent.click(screen.getByRole("radio", { name: "Sent" }));
    expect(screen.getByRole("radio", { name: "All" })).toHaveAttribute("aria-checked", "true");
    expect(reads().massMessages).toHaveBeenCalledTimes(1);
  });

  it("the shim's not-built answer for /messages/queue (501 platform_lacks:scheduled_messages) greys the page", async () => {
    await openWith({ lacks: "scheduled_messages" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:scheduled_messages"] > p' })).toBeInTheDocument();
    for (const el of [section(), screen.getByRole("radio", { name: "Sent" }), screen.getByRole("radio", { name: "Oldest" })]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    expect(screen.queryByText("Couldn't load mass messages.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});
