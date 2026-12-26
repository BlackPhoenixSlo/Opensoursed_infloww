import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type ReadName, type TrackingLinksResp } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import trackingLinks from "@/lib/fanvue/fixtures/trackingLinks.json";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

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
let trackImpl: (() => Promise<TrackingLinksResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(trackImpl ? { trackingLinks: trackImpl } : {}) };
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
  trackImpl = null;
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
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(Object.fromEntries(u.searchParams)) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const UNAVAILABLE = "Fanvue didn't send tracking links for this creator, so they can't be shown here.";
const URL_ = "/fanvue-manager/tracking-links";
const section = () => screen.getByRole("region", { name: "Tracking links" });
const names = () => within(section()).getAllByRole("listitem").map((li) => within(li).getByText(/^(Instagram bio|TikTok bio|Reddit promo)$/).textContent);
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");

describe("Tracking links", () => {
  it("lists newest first with totals under a Creator settings back link; one read, no refresh", async () => {
    await openRoute("/fanvue-manager/tracking-links?creator=fv-a");
    expect(await screen.findByText("Instagram bio")).toBeInTheDocument();
    expect(names()).toEqual(["Instagram bio", "TikTok bio", "Reddit promo"]);
    expect(screen.getByText("3 shown · 2,058 clicks · 65 subscribers · — earned")).toBeInTheDocument();
    const first = within(section()).getAllByRole("listitem")[0];
    expect(within(first).getByText("Created Oct 26, 2026")).toBeInTheDocument();
    expect(within(first).getByText("3.2%")).toBeInTheDocument();
    expect(within(first).getByText("Earnings").nextElementSibling).toHaveTextContent(/^—$/);
    expect(within(section()).queryByText(/\$0\b/)).toBeNull();
    expect(screen.getByRole("link", { name: "← Creator settings" })).toHaveAttribute("href", "/fanvue-manager/settings/creator?creator=fv-a");
    expect(reads().trackingLinks.mock.calls).toEqual([[]]);
    noRefresh(reads().trackingLinks);
  });

  it("each sort reorders the loaded links without reading again", async () => {
    trackImpl = async () => ({
      ...trackingLinks, of_available: true,
      links: trackingLinks.links.map((l, i) => ({ ...l, source: "fanvue" as const, clicks: [10, 50, 30][i], subscribers: [1, 2, 9][i], earnings_cents: [500, 100, 300][i] })),
    });
    await openRoute(URL_);
    await screen.findByText("Instagram bio");
    expect(screen.getByText("3 shown · 90 clicks · 12 subscribers · $9 earned")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Clicks" }));
    expect(names()).toEqual(["TikTok bio", "Reddit promo", "Instagram bio"]);
    await userEvent.click(screen.getByRole("radio", { name: "Subscribers" }));
    expect(names()).toEqual(["Reddit promo", "TikTok bio", "Instagram bio"]);
    await userEvent.click(screen.getByRole("radio", { name: "Earnings" }));
    expect(names()).toEqual(["Instagram bio", "Reddit promo", "TikTok bio"]);
    await userEvent.click(screen.getByRole("radio", { name: "Newest" }));
    expect(names()).toEqual(["Instagram bio", "TikTok bio", "Reddit promo"]);
    expect(reads().trackingLinks).toHaveBeenCalledTimes(1);
  });

  it("on a phone the sort chips tighten horizontal padding", async () => {
    stubDesktop(false);
    await openRoute(URL_);
    await screen.findByText("Instagram bio");
    expect(screen.getByRole("radiogroup", { name: "Sort" })).toHaveClass("flex-wrap", "[&>button]:max-sm:px-2.5");
  });

  it("a date range narrows by created day; a refused range shows why and sends no read", async () => {
    const { queryClient } = await openRoute(URL_);
    await screen.findByText("Instagram bio");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-10-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Pick both a start and an end date.");
    expect(screen.queryByRole("region", { name: "Tracking links" })).toBeNull();
    await act(() => queryClient.invalidateQueries());
    expect(reads().trackingLinks).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-10-31" } });
    expect(await screen.findByText("TikTok bio")).toBeInTheDocument();
    expect(names()).toEqual(["Instagram bio", "TikTok bio"]);
    expect(screen.getByText("2 shown · 1,847 clicks · 59 subscribers · — earned")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-12-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The end date can't be before the start date.");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2024-10-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Selected time frame cannot be more than a year");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-01" } });
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-11-30" } });
    expect(await screen.findByText("No tracking links match these filters.")).toBeInTheDocument();
    expect(reads().trackingLinks.mock.calls).toEqual([[], []]);
    noRefresh(reads().trackingLinks);
  });

  it("Details opens a dialog for that link; Close and Escape shut it", async () => {
    await openRoute(URL_);
    await screen.findByText("Instagram bio");
    await userEvent.click(screen.getByRole("button", { name: "Details: TikTok bio" }));
    const dialog = screen.getByRole("dialog", { name: "TikTok bio" });
    expect(within(dialog).getByText("fv-1002")).toBeInTheDocument();
    expect(within(dialog).queryByRole("link")).toBeNull();
    for (const [label, value] of [["Created", "Oct 6, 2026"], ["Clicks", "563"], ["Subscribers", "18"], ["Conversion", "3.2%"], ["Earnings", "—"], ["Earnings per subscriber", "—"]]) {
      expect(within(dialog).getByText(label).nextElementSibling).toHaveTextContent(value);
    }
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Details: TikTok bio" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Details: Reddit promo" }));
    expect(screen.getByRole("dialog", { name: "Reddit promo" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Details: Reddit promo" })).toHaveFocus();
    expect(reads().trackingLinks).toHaveBeenCalledTimes(1);
  });

  it("Create link and Edit are greyed Not wired, described, and do nothing", async () => {
    await openRoute(URL_);
    await screen.findByText("Instagram bio");
    const buttons = [screen.getByRole("button", { name: /^Create link/ }), ...screen.getAllByRole("button", { name: /^Edit: / })];
    expect(buttons).toHaveLength(4);
    for (const b of buttons) {
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b).toHaveAttribute("data-oi-reason", "not wired: read-only for now");
      expect(b).toHaveAccessibleDescription("Read-only for now");
    }
    await userEvent.click(buttons[1]);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only for now");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(reads().trackingLinks).toHaveBeenCalledTimes(1);
  });

  it("an of_available:false answer shows its reason, not zero links, and Retry reads again", async () => {
    trackImpl = async () => ({ links: [], username: null, url_verified: false, of_available: false });
    await openRoute(URL_);
    expect(await within(section()).findByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText("No tracking links yet.")).toBeNull();
    expect(screen.queryByText(/shown ·/)).toBeNull();
    expect(screen.queryByRole("listitem")).toBeNull();
    await userEvent.click(within(section()).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().trackingLinks).toHaveBeenCalledTimes(2));
    expect(reads().trackingLinks.mock.calls).toEqual([[], []]);
    noRefresh(reads().trackingLinks);
  });

  it("/settings/creator/tracking-links redirects here keeping ?creator=", async () => {
    await expect(openRoute("/fanvue-manager/settings/creator/tracking-links?creator=fv-a")).rejects.toThrow(
      "NEXT_REDIRECT /fanvue-manager/tracking-links?creator=fv-a",
    );
  });
});

describe("Tracking links: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { trackingLinks: state };
    return openRoute(URL_);
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().trackingLinks).toHaveBeenCalled());
    expect(section().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(section()).findByText("No tracking links yet.")).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).toBeNull();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await screen.findByText("Couldn't load tracking links.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().trackingLinks).toHaveBeenCalledTimes(2));
    const [a, b] = reads().trackingLinks.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().trackingLinks);
  });

  it("a read the Official API lacks greys the list, sort and range with its reason", async () => {
    await openWith({ lacks: "tracking_gap" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:tracking_gap"] > p' })).toBeInTheDocument();
    const greyed = [section(), ...screen.getAllByRole("radio"), screen.getByRole("button", { name: /^Date range/ })];
    expect(greyed).toHaveLength(6);
    for (const el of greyed) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("data-oi-reason", "platform_lacks:tracking_gap");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    await userEvent.click(screen.getByRole("radio", { name: "Clicks" }));
    expect(screen.getByRole("radio", { name: "Newest" })).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByText("Couldn't load tracking links.")).toBeNull();
    expect(reads().trackingLinks).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});
