import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

const url = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  return {
    subscribe: (cb: () => void) => { listeners.add(cb); return () => listeners.delete(cb); },
    go: (to: string) => { window.history.replaceState({}, "", to); listeners.forEach((cb) => cb()); },
  };
});
const replace = vi.fn((to: string) => url.go(to));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useRouter: () => ({ replace, push: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() }),
    usePathname: () => "/creators/leaks",
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(url.subscribe, () => window.location.search)),
  };
});

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

let flags: { fansly_manager: boolean; leak_tracker: boolean } | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
let scopeAccount: string | null = null;
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: scopeAccount }) }));
const ACCOUNTS = [{ id: "acc-a", nickname: "Creator A" }, { id: "acc-b", nickname: "Creator B" }, { id: "acc-c", nickname: "Creator C" }];
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => ACCOUNTS }));
vi.mock("@/hooks/useEmployeeKey", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useEmployeeKey")>()),
  useEmployeeKey: () => null,
}));

import Page from "@/app/creators/leaks/page";
import { LeakCreatorViews, useGoogleSearch } from "@/components/leaks/LeakCreatorViews";
import { useRefreshCheck } from "@/components/leaks/leakRead";
import { Carousel } from "@/components/leaks/LeakPreviewTiles";
import { previewTiles, RETRY_MS } from "@/components/leaks/leakPreview";
import { setBlurMode } from "@/hooks/useBlurMode";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { type Answer, asAll, CREATOR_LEAKS, drill, MERGED, NO_LEAKS, realShapeLeaks, row, serve, setup } from "./leakPageHarness";

const relayGet = relay.get as unknown as Mock;

beforeEach(() => {
  flags = { fansly_manager: false, leak_tracker: true };
  relayGet.mockReset();
  replace.mockClear();
  scopeAccount = null;
  window.history.replaceState({}, "", "/creators/leaks");
});
afterEach(() => cleanup());

describe("/creators/leaks Google previews", () => {
  const MEDIA_LEAK = CREATOR_LEAKS.find((l: { preview: unknown }) => l.preview);
  const OTHER = { ...MEDIA_LEAK, leak_id: "lk_0006", title: "someone else entirely", url: "https://pics.example-leaks.test/other",
    preview: { vertical: "images", seen_at: "2026-11-26T04:00:00Z" } };
  const TWO = [...CREATOR_LEAKS, OTHER];
  const SHOWN = [MEDIA_LEAK, OTHER];
  const PREVIEW = "/admin/leaks/watches/acc-a?preview=1";
  const thumb = (id: string, account = "acc-a") => `/admin/leaks/watches/${account}/leaks/${id}/thumb`;
  const grid = (name = "Creator A") => screen.findByRole("list", { name: `${name} Google previews` }, { timeout: 4000 });
  const tile = (list: HTMLElement, id: string) => list.querySelector(`[data-tile="${id}"]`) as HTMLElement;
  const unblur = (t: HTMLElement) => within(t).queryByRole("button", { name: /^(Reveal|Hide) preview: / });
  const googleTab = () => screen.getByRole("tab", { name: /^Google Images/ });
  const blurred = (t: HTMLElement) => t.querySelector("img")!.className.includes("blur-md");
  const google = (routes: Record<string, Answer> = {}, s = setup({ key: "set" })) => {
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a");
    serve(s, { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": drill(TWO), [PREVIEW]: drill(SHOWN), ...routes });
  };

  afterEach(() => act(() => setBlurMode("off")));

  it("a Creator opens on the Google view with no view param, newest seen first, each tile blurred under a Reveal button", async () => {
    google();
    const { container } = renderWithProviders(<Page />);
    const list = await grid();
    expect(within(list).getAllByRole("listitem").map((li) => li.dataset.tile)).toEqual(["lk_0005", "lk_0006"]);
    expect(googleTab().getAttribute("aria-selected")).toBe("true");
    expect(googleTab().textContent).toBe("Google Images2");
    const t = tile(list, "lk_0005");
    const img = t.querySelector("img")!;
    expect([img.getAttribute("src"), img.getAttribute("alt"), img.getAttribute("loading")]).toEqual([thumb("lk_0005"), "Google preview", "eager"]);
    expect(blurred(t)).toBe(true);
    expect(unblur(t)!.getAttribute("aria-pressed")).toBe("false");
    expect(unblur(t)!.getAttribute("aria-label")).toBe(`Reveal preview: ${MEDIA_LEAK.title}`);
    expect(relayGet).toHaveBeenCalledWith(PREVIEW, { accountId: null });
    expect(t.getAttribute("title")).toBe("Seen in Google Images · 27 Nov");
    expect(t.querySelector('[data-pill="live"]')).toBeTruthy();
    const link = within(t).getByRole("link");
    expect([link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel")])
      .toEqual([MEDIA_LEAK.url, "_blank", "noreferrer noopener"]);
    expect(link.textContent).toContain("example-leaks.test");
    expect(img.closest("a")).toBeNull();
    expect(container.querySelector("[data-leak]")).toBeNull();
  });

  it("a click unblurs only that tile, a second click blurs it, and the image never navigates", async () => {
    google();
    renderWithProviders(<Page />);
    const list = await grid();
    const [a, b] = [tile(list, "lk_0005"), tile(list, "lk_0006")];
    const calls = replace.mock.calls.length;
    fireEvent.click(unblur(a)!);
    expect([blurred(a), blurred(b)]).toEqual([false, true]);
    expect(unblur(a)!.getAttribute("aria-pressed")).toBe("true");
    expect(unblur(a)!.getAttribute("aria-label")).toBe(`Hide preview: ${MEDIA_LEAK.title}`);
    expect(unblur(b)!.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(unblur(a)!);
    expect(blurred(a)).toBe(true);
    expect(replace.mock.calls.length).toBe(calls);
  });

  it("a wrong-person tile still says the image may be unrelated, in its accessible name too", async () => {
    google();
    renderWithProviders(<Page />);
    const list = await grid();
    expect(within(list).getByRole("listitem", { name: "someone else entirely · Google preview · image may be unrelated" })).toBeTruthy();
    expect(screen.getByText("Google preview · image may be unrelated")).toBeTruthy();
  });

  it("SFW on draws a placeholder with no image and no button, and turning it off starts blurred again", async () => {
    google();
    const { container } = renderWithProviders(<Page />);
    let list = await grid();
    fireEvent.click(unblur(tile(list, "lk_0005"))!);
    act(() => setBlurMode("hover"));
    list = await grid();
    expect(container.querySelector("img")).toBeNull();
    expect(within(list).queryAllByRole("button")).toEqual([]);
    expect(list.querySelectorAll('[data-thumb="placeholder"]')).toHaveLength(2);
    act(() => setBlurMode("off"));
    list = await grid();
    await waitFor(() => expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([true, true]));
  });

  it("a Creator or Agency change blurs every tile again", async () => {
    google({ "/admin/leaks/watches/acc-c": drill(TWO), "/admin/leaks/watches/acc-c?preview=1": drill(SHOWN) });
    const { rerender } = renderWithProviders(<Page />);
    fireEvent.click(unblur(tile(await grid(), "lk_0005"))!);
    fireEvent.click(row("Creator C")!);
    let list = await grid("Creator C");
    expect(blurred(tile(list, "lk_0005"))).toBe(true);
    fireEvent.click(unblur(tile(list, "lk_0005"))!);
    expect(blurred(tile(list, "lk_0005"))).toBe(false);
    scopeAccount = "acc-b";
    rerender(<Page />);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-c?preview=1", { accountId: "acc-b" }));
    list = await grid("Creator C");
    expect(blurred(tile(list, "lk_0005"))).toBe(true);
    expect(tile(list, "lk_0005").querySelector("img")!.getAttribute("src")).toBe(`${thumb("lk_0005", "acc-c")}?account_id=acc-b`);
  });

  it("starts at most four thumbnail requests and releases slots on load and error", async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({ ...MEDIA_LEAK, leak_id: `thumb_${i}` }));
    google({ [PREVIEW]: drill(many) });
    renderWithProviders(<Page />);
    await grid();
    const requests = () => [...document.querySelectorAll("img[src]")];
    expect(requests()).toHaveLength(4);
    const [first, second] = requests();
    fireEvent.load(first);
    expect(requests()).toHaveLength(5);
    fireEvent.error(second);
    expect(requests().filter((img) => img !== first)).toHaveLength(4);
  });

  const carousel = (tiles: ReturnType<typeof previewTiles>) => (
    <Carousel label="Slots" caption="" tiles={tiles} revealedOf={() => false} sfwOn={false} scopeAccountId={null} />
  );
  const slide = (root: HTMLElement, id: string) => root.querySelector(`[data-carousel-tile="${id}"]`) as HTMLElement;

  it("effect replay still admits only four thumbnail requests", () => {
    const rows = Array.from({ length: 8 }, (_, i) => ({ ...MEDIA_LEAK, leak_id: `strict_${i}` }));
    const { container } = render(<StrictMode>{carousel(previewTiles(rows, "acc-a", new Date(), "UTC"))}</StrictMode>);
    expect(container.querySelectorAll("img[src]")).toHaveLength(4);
  });

  it("a tile that regains its preview waits for a new thumbnail slot", () => {
    const rows = Array.from({ length: 5 }, (_, i) => ({ ...MEDIA_LEAK, leak_id: `slot_${i}` }));
    const tiles = previewTiles(rows, "acc-a", new Date(), "UTC");
    const withFirstThumb = (show: boolean) => carousel([{ ...tiles[0], thumb: show }, ...tiles.slice(1)]);
    const { rerender, container } = renderWithProviders(withFirstThumb(true));
    const first = slide(container, "slot_0");
    fireEvent.load(first.querySelector("img")!);
    expect(container.querySelectorAll("img[src]")).toHaveLength(5);
    rerender(withFirstThumb(false));
    rerender(withFirstThumb(true));
    expect(first.querySelector("img[src]")).toBeNull();
    fireEvent.load(slide(container, "slot_1").querySelector("img")!);
    expect(first.querySelector("img")?.getAttribute("src")).toBe(thumb("slot_0"));
  });

  it("a failed thumb retries once, then reads Preview unavailable, keeps the pill and moves focus to the link", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      google();
      renderWithProviders(<Page />);
      const list = await grid();
      const t = tile(list, "lk_0005");
      const first = t.querySelector("img")!;
      fireEvent.error(first);
      expect(first.className).toContain("invisible");
      act(() => vi.advanceTimersByTime(RETRY_MS));
      const second = t.querySelector("img")!;
      expect([second === first, second.className.includes("invisible"), second.getAttribute("src")]).toEqual([false, false, thumb("lk_0005")]);
      unblur(t)!.focus();
      fireEvent.error(second);
      expect(t.querySelector("img")).toBeNull();
      expect(t.textContent).toContain("Preview unavailable");
      expect(t.querySelector('[data-pill="live"]')).toBeTruthy();
      expect(document.activeElement).toBe(within(t).getByRole("link"));
      expect(blurred(tile(list, "lk_0006"))).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("the card tabs flip Leaks and Google Images in the URL, with counts, and keep focus", async () => {
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": drill(TWO), [PREVIEW]: drill(SHOWN) });
    const { container } = renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    const leaksTab = screen.getByRole("tab", { name: /^Leaks/ });
    expect(leaksTab.getAttribute("aria-selected")).toBe("true");
    const panel = screen.getByRole("tabpanel", { name: /^Leaks/ });
    expect(leaksTab.getAttribute("aria-controls")).toBe(panel.id);
    expect(panel).toContainElement(screen.getByRole("table", { name: "Creator A Leaks" }));
    expect(screen.queryByText(/ found$/)).toBeNull();
    await waitFor(() => expect(googleTab().textContent).toBe("Google Images2"));
    expect(container.querySelector("img")).toBeNull();
    const tab = googleTab();
    tab.focus();
    fireEvent.click(tab);
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
    expect(screen.getByRole("tabpanel", { name: /^Google Images/ })).toContainElement(await grid());
    expect(document.activeElement).toBe(googleTab());
    fireEvent.click(screen.getByRole("tab", { name: /^Leaks/ }));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a&view=list", { scroll: false });
    await screen.findByRole("table", { name: "Creator A Leaks" });
  });

  it("focus moving into the carousel pauses it, so the focused tile stays put", async () => {
    google();
    renderWithProviders(<Page />);
    await grid();
    const carousel = screen.getByRole("list", { name: "Creator A Google Images today" });
    expect(screen.getByRole("button", { name: "Pause carousel" }).getAttribute("aria-pressed")).toBe("false");
    act(() => (carousel.querySelector("a, button") as HTMLElement).focus());
    expect(screen.getByRole("button", { name: "Play carousel" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("Reveal all clears every tile and the carousel, a tile can hide on its own, Hide all blurs all again", async () => {
    google();
    renderWithProviders(<Page />);
    const list = await grid();
    const carousel = screen.getByRole("list", { name: "Creator A Google Images today" });
    fireEvent.click(screen.getByRole("button", { name: "Reveal all" }));
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([false, false]);
    expect(carousel.querySelector("img")!.className).not.toContain("blur-md");
    fireEvent.click(unblur(tile(list, "lk_0006"))!);
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([false, true]);
    fireEvent.click(screen.getByRole("button", { name: "Hide all" }));
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([true, true]);
  });

  it("the Google search box opens Google Images in a new tab and the clear button empties it", async () => {
    google();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      renderWithProviders(<Page />);
      await grid();
      const box = screen.getByRole("textbox", { name: "Search Google Images" }) as HTMLInputElement;
      expect(box.value).toBe("creator a");
      fireEvent.click(screen.getByRole("button", { name: "Search on Google" }));
      expect(open).toHaveBeenCalledWith("https://www.google.com/search?tbm=isch&safe=off&q=creator%20a", "_blank", "noopener,noreferrer");
      fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
      expect(box.value).toBe("");
      fireEvent.click(screen.getByRole("button", { name: "Videos", pressed: false }));
      expect(screen.getByText("No results in this tab.")).toBeTruthy();
    } finally {
      open.mockRestore();
    }
  });

  it("leaving a Creator for All Models clears the view, so the next Creator opens on Google Images", async () => {
    google();
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    fireEvent.click(screen.getByTestId("of-all-creators-row"));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks", { scroll: false });
    fireEvent.click(row("Creator A")!);
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
    await grid();
    expect(googleTab().getAttribute("aria-selected")).toBe("true");
  });

  it("with no preview yet the Google view says so", async () => {
    google({ [PREVIEW]: drill([]) });
    renderWithProviders(<Page />);
    expect(await screen.findByText("No Google previews for this Creator yet.")).toBeTruthy();
  });

  it("an empty first preview page with more to come shows Load more, not the empty line, and page 2 fills the grid", async () => {
    google({ [PREVIEW]: drill([], "c2"), [`${PREVIEW}&cursor=c2`]: drill(SHOWN) });
    renderWithProviders(<Page />);
    const more = await screen.findByRole("button", { name: "Load more" }, { timeout: 4000 });
    expect(screen.queryByText("No Google previews for this Creator yet.")).toBeNull();
    fireEvent.click(more);
    const list = await grid();
    expect(within(list).getAllByRole("listitem").map((li) => li.dataset.tile)).toEqual(["lk_0005", "lk_0006"]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("names the failed Google previews read", async () => {
    const fail = () => { throw new Error("read failed"); };
    google({ "/admin/leaks/watches/acc-a": fail, [PREVIEW]: fail });
    function Views() {
      const { watch } = useRefreshCheck("acc-a", null);
      const search = useGoogleSearch("acc-a", null, "Creator A", true);
      return <LeakCreatorViews creatorId="acc-a" scopeAccountId={null} name="Creator A"
        previews view="google" onView={() => {}} watch={watch} counts={null} search={search} />;
    }
    renderWithProviders(<Views />);
    expect(await screen.findByText("Couldn't load the Google previews.")).toBeTruthy();
  });

  it("?view=list opens the Leaks tab, and previews off opens the list with no tabs even without it", async () => {
    google();
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    expect(screen.getByRole("tab", { name: /^Leaks/ }).getAttribute("aria-selected")).toBe("true");
    expect(googleTab().getAttribute("aria-selected")).toBe("false");
    cleanup();
    google({}, setup({ key: "set", previews: false }));
    renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByRole("list", { name: "Creator A Google previews" })).toBeNull();
  });

  it("previews off: no Google Images tab or Google page, the Leak list shows, and nothing asks for previews", async () => {
    const off = CREATOR_LEAKS.map((l: object) => ({ ...l, preview: null }));
    google({ "/admin/leaks/watches/acc-a": drill(off) }, setup({ key: "set", previews: false }));
    const { container } = renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByRole("img", { name: "Google" })).toBeNull();
    expect(screen.queryByText(/What Google Images shows/)).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    fireEvent.click(screen.getByTestId("of-all-creators-row"));
    await screen.findByRole("region", { name: "All Models" });
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("preview=1"))).toBe(false);
    expect(screen.queryByRole("region", { name: "Google Images today" })).toBeNull();
  });

  it("All Models shows the Google Images today carousel with Creator names, and a tile opens that Creator's Google view", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": asAll("leaks_preview_only"),
      "/admin/leaks/watches/acc-a": drill(TWO), [PREVIEW]: drill(SHOWN),
    });
    renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    const t = strip.querySelector('[data-carousel-tile="lk_0005"]') as HTMLElement;
    expect(blurred(t)).toBe(true);
    expect(t.querySelector("img")!.getAttribute("src")).toBe(thumb("lk_0005"));
    expect(t.textContent).toContain("Creator A");
    expect(strip.textContent).toMatch(/Latest \d+ results? across \d+ Creators?/);
    expect(strip.textContent).not.toMatch(/worst/i);
    fireEvent.click(within(strip).getByRole("button", { name: "Reveal all" }));
    expect(blurred(t)).toBe(false);
    fireEvent.click(within(t).getByRole("button", { name: /^Open Creator A's Google view/ }));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
    expect(blurred(tile(await grid(), "lk_0005"))).toBe(true);
  });

  it("shows an unavailable state for a null strip read", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": { ...NO_LEAKS, leaks: null },
    });
    renderWithProviders(<Page />);
    expect(await screen.findByText("Google previews unavailable.")).toBeTruthy();
  });

  it("labels stale strip previews", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": { ...asAll("leaks_preview_only"), stale: true },
    });
    renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    expect(await within(strip).findByText("Showing the last good copy.")).toBeTruthy();
  });

  it("the strip hides when empty, and SFW on draws it with no image", async () => {
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": NO_LEAKS });
    renderWithProviders(<Page />);
    await screen.findByRole("region", { name: "All Models" });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/leaks/all?preview=1", { accountId: null }));
    expect(screen.queryByRole("region", { name: "Google Images today" })).toBeNull();
    cleanup();
    act(() => setBlurMode("constant"));
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": asAll("leaks_preview_only") });
    const { container } = renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    expect(strip.querySelector('[data-thumb="placeholder"]')).toBeTruthy();
    expect(within(strip).queryByRole("button", { name: "Reveal all" })).toBeNull();
    expect(container.querySelector("img")).toBeNull();
  });

  it("Gone shows before and after sliders for gone Leaks only while removal tracks takedowns, with no notice count", async () => {
    const GONE = { ...MEDIA_LEAK, leak_id: "lk_0009", leak_site: "forumleaks.example", pill: "gone", preview: null,
      events: [{ at: "2026-11-18T04:00:00Z", type: "status", data: { from: "live", to: "gone" } }] };
    const track = (counts: Record<string, number>) => ({
      ...drill([...TWO, GONE]),
      removal: { status: "active", view: "track", notices_updated_at: "2026-11-27T00:00:00Z", stale: false, counts, offer_snoozed_until: null },
      offer: null,
    });
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": track({ noticed: 3, gone_after_notice: 2 }), [PREVIEW]: drill(SHOWN) });
    renderWithProviders(<Page />);
    const card = await screen.findByRole("region", { name: "Gone" });
    expect(card.textContent).not.toContain("after notice");
    expect(Array.from(card.querySelectorAll("[data-gone-leak]")).map((el) => (el as HTMLElement).dataset.goneLeak)).toEqual(["lk_0009"]);
    expect(card.textContent).toContain("Gone 18 Nov");
    expect(within(card).getByRole("slider", { name: "Before and after: forumleaks.example" })).toBeTruthy();
    cleanup();
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": track({ noticed: 3, gone_after_notice: 0 }), [PREVIEW]: drill(SHOWN) });
    renderWithProviders(<Page />);
    await screen.findByRole("table", { name: "Creator A Leaks" });
    expect(screen.queryByRole("region", { name: "Gone" })).toBeNull();
  });
});

describe("/creators/leaks first screen: what fans see", () => {
  const REAL = realShapeLeaks();
  const PREVIEWS = REAL.filter((l) => l.preview);
  const PREVIEW = "/admin/leaks/watches/acc-a?preview=1";
  const OFFER = { contact_url: "https://removal.example/contact", angle: "visible", n: 8 };
  const offered = (leaks: unknown[]) => ({
    ...drill(leaks),
    removal: { status: "none", view: "offer", notices_updated_at: null, stale: false, counts: null, offer_snoozed_until: null },
    offer: OFFER,
  });
  const OFFER_READ = { offer: OFFER, preview_leak: null, video: { duration_s: 57, has_poster: true, cues: null },
    scenes: { google: [], google_images: [], mega: [], forum: [], x: [] }, last_checked_at: null, counts: null };
  const open = (routes: Record<string, Answer> = {}) => {
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a");
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": drill(REAL), [PREVIEW]: drill(PREVIEWS), ...routes });
  };
  const card = () => screen.findByRole("region", { name: "What fans see on Google" }, { timeout: 4000 });
  const tiles = (c: HTMLElement) => [...c.querySelectorAll<HTMLElement>("[data-hero-tile]")];

  beforeEach(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-28T12:00:00Z") }));
  afterEach(() => {
    vi.useRealTimers();
    act(() => setBlurMode("off"));
  });

  it("real-shape data: number line, 8 real previews one per domain with Live first, +N more, no legend when all Live, and Top sites under the card", async () => {
    open();
    const { container } = renderWithProviders(<Page />);
    const c = await card();
    expect(container.querySelector("[data-number-line]")!.textContent).toBe("78Leaks+1 new· 8 live now");
    expect(container.querySelector('dl[aria-label="Counts"]')).toBeNull();
    const shown = tiles(c);
    expect(shown).toHaveLength(8);
    for (let i = 0; i < 20 && c.querySelectorAll("img").length < 8; i++) document.querySelectorAll("img[src]").forEach((img) => fireEvent.load(img));
    expect(shown.every((t) => t.querySelector('[data-thumb="placeholder"]') === null && t.querySelector("img[src]"))).toBe(true);
    const sites = shown.map((t) => t.getAttribute("aria-label")!.split(" · ")[0]);
    expect(new Set(sites).size).toBe(8);
    expect(new Set(sites.slice(0, 6)).size).toBe(6);
    expect(shown[0].getAttribute("aria-label")).toMatch(/ · Live · /);
    expect(shown.slice(6).every((t) => t.className.includes("max-md:hidden"))).toBe(true);
    expect(within(c).getByRole("button", { name: "+27 more" }).className).toContain("md:hidden");
    expect(within(c).getByRole("button", { name: "+25 more" }).className).toContain("max-md:hidden");
    expect(within(c).queryByRole("button", { name: /Reveal all/ })).toBeNull();
    expect(shown.every((t) => t.getAttribute("aria-label")!.includes(" · Live · "))).toBe(true);
    expect(c.querySelector("[data-legend]")).toBeNull();
    expect(c.textContent).not.toContain("leaked");
    const top = screen.getByRole("region", { name: "Top sites" });
    expect(c.compareDocumentPosition(top) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect([...top.querySelectorAll("[data-site]")].map((li) => li.textContent)).toHaveLength(5);
    expect(top.textContent).toContain("top 5 of 12");
    expect(top.compareDocumentPosition(screen.getByRole("tab", { name: /^Google Images/ })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("a tap unblurs only that tile, and +N more opens the Google Images tab", async () => {
    open();
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    renderWithProviders(<Page />);
    const c = await card();
    const [a, b] = tiles(c);
    const blurred = (t: HTMLElement) => t.querySelector("img")!.className.includes("blur-md");
    expect([blurred(a), blurred(b)]).toEqual([true, true]);
    fireEvent.click(within(a).getByRole("button", { name: /^Reveal preview: / }));
    expect([blurred(a), blurred(b)]).toEqual([false, true]);
    fireEvent.click(within(c).getByRole("button", { name: "+25 more" }));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
  });

  it("a tile unblurred in the card stays unblurred in the Google Images tab", async () => {
    open();
    renderWithProviders(<Page />);
    const c = await card();
    const [a] = tiles(c);
    fireEvent.click(within(a).getByRole("button", { name: /^Reveal preview: / }));
    const list = await screen.findByRole("list", { name: "Creator A Google previews" }, { timeout: 4000 });
    const same = list.querySelector<HTMLElement>(`[data-tile="${a.dataset.heroTile}"]`)!;
    expect(within(same).getByRole("button", { name: /^Hide preview: / })).toBeTruthy();
  });

  it("+N more reads N+ when the server has more previews", async () => {
    open({ [PREVIEW]: drill(PREVIEWS, "cursor-2") });
    renderWithProviders(<Page />);
    const c = await card();
    expect(within(c).getByRole("button", { name: "+25+ more" })).toBeTruthy();
    expect(within(c).getByRole("button", { name: "+27+ more" })).toBeTruthy();
  });

  it("a Team Leader in the offer view with no offer keeps the inactive Removal card and gets no CTA", async () => {
    open({ "/admin/leaks/watches/acc-a": { ...offered(REAL), offer: null } });
    renderWithProviders(<Page />);
    await card();
    const removalCard = screen.getByRole("region", { name: "Removal" });
    expect(within(removalCard).getByRole("heading", { name: "Removal is not active for Creator" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Contact us to start removal" })).toBeNull();
  });

  it("a snoozed offer keeps the Removal card and gets no CTA", async () => {
    const snoozed = offered(REAL);
    open({ "/admin/leaks/watches/acc-a": { ...snoozed, removal: { ...snoozed.removal, offer_snoozed_until: "2026-12-04T12:00:00Z" } } });
    renderWithProviders(<Page />);
    await card();
    expect(screen.getByRole("region", { name: "Removal" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Contact us to start removal" })).toBeNull();
  });

  it("SFW on keeps placeholders with no image and no unblur button", async () => {
    act(() => setBlurMode("constant"));
    open();
    renderWithProviders(<Page />);
    const c = await card();
    expect(c.querySelector("img")).toBeNull();
    expect(c.querySelectorAll('[data-thumb="placeholder"]')).toHaveLength(8);
    expect(within(c).queryAllByRole("button", { name: /preview: / })).toEqual([]);
    expect(c.textContent).not.toContain("Tap a picture");
  });

  it("with fewer than 3 previews Top sites is the hero and there is no card", async () => {
    open({ [PREVIEW]: drill(PREVIEWS.slice(0, 2)) });
    const { container } = renderWithProviders(<Page />);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith(PREVIEW, { accountId: null }));
    const top = await screen.findByRole("region", { name: "Top sites" });
    expect(container.querySelector("[data-hero]")!.firstElementChild!.contains(top)).toBe(true);
    expect(screen.queryByRole("region", { name: "What fans see on Google" })).toBeNull();
  });

  it("the offer video docks beside the card with no autoplay, the CTA sits under the card, Open larger opens the contact popup", async () => {
    open({ "/admin/leaks/watches/acc-a": offered(REAL), "/admin/leaks/watches/acc-a/offer": OFFER_READ });
    renderWithProviders(<Page />);
    const c = await card();
    const dock = await screen.findByRole("complementary", { name: "How removal works" });
    const video = dock.querySelector("video")!;
    expect(video.autoplay).toBe(false);
    expect(dock.textContent).toContain("0:57");
    const cta = screen.getByRole("button", { name: "Contact us to start removal" });
    expect(c.compareDocumentPosition(cta) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(cta.compareDocumentPosition(screen.getByRole("region", { name: "Top sites" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Removal" })).toBeNull();
    fireEvent.click(within(dock).getByRole("button", { name: "Open larger" }));
    const dialog = await screen.findByRole("dialog", { name: "Start removal for Creator A" });
    expect(within(dialog).getByRole("link", { name: "Message the Removal team" }).getAttribute("href")).toBe(OFFER.contact_url);
    expect(relayGet.mock.calls.filter(([path]) => path === "/admin/leaks/watches/acc-a/offer")).toHaveLength(1);
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("on a phone the video is an inline row under the CTA that opens the popup", async () => {
    const saved = Object.getOwnPropertyDescriptor(window, "matchMedia");
    window.matchMedia = ((q: string) => ({
      matches: q.includes("max-width"), media: q, onchange: null, addEventListener: () => {}, removeEventListener: () => {},
      addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia;
    try {
      open({ "/admin/leaks/watches/acc-a": offered(REAL), "/admin/leaks/watches/acc-a/offer": OFFER_READ });
      const { container } = renderWithProviders(<Page />);
      await card();
      const rowBtn = await screen.findByRole("button", { name: /^How removal works/ });
      expect(screen.queryByRole("complementary", { name: "How removal works" })).toBeNull();
      expect(container.querySelector("[data-hero] video")).toBeNull();
      const cta = screen.getByRole("button", { name: "Contact us to start removal" });
      expect(cta.compareDocumentPosition(rowBtn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      fireEvent.click(rowBtn);
      expect(await screen.findByRole("dialog", { name: "Start removal for Creator A" })).toBeTruthy();
    } finally {
      if (saved) Object.defineProperty(window, "matchMedia", saved);
      else delete (window as { matchMedia?: unknown }).matchMedia;
    }
  });
});
