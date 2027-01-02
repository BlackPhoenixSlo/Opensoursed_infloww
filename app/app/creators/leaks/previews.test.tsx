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
import { AllModels } from "@/components/leaks/LeakTracker";
import { weekSums } from "@/components/leaks/leakView";
import { LeakCreatorViews } from "@/components/leaks/LeakCreatorViews";
import type { Leak } from "@/components/leaks/leakView";
import { leakKeys } from "@/components/leaks/leakKeys";
import { useRefreshCheck } from "@/components/leaks/leakRead";
import { CreatorRail } from "@/components/shell/CreatorRail";
import { Carousel } from "@/components/leaks/LeakPreviewTiles";
import { previewTiles, RETRY_MS } from "@/components/leaks/leakPreview";
import { setBlurMode } from "@/hooks/useBlurMode";
import { relay, RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { type Answer, asAll, CREATOR_LEAKS, drill, MERGED, NO_LEAKS, realShapeLeaks, row, serve, setup } from "./leakPageHarness";

const relayGet = relay.get as unknown as Mock;
const NOW = new Date("2026-11-28T12:00:00Z");
let reducedMotion = true;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  reducedMotion = true;
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reducedMotion && query.includes("prefers-reduced-motion"), media: query,
    addEventListener: () => {}, removeEventListener: () => {},
  }));
  flags = { fansly_manager: false, leak_tracker: true };
  relayGet.mockReset();
  replace.mockClear();
  scopeAccount = null;
  window.history.replaceState({}, "", "/creators/leaks");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("renders phone creator chips without an All creators action", () => {
  const onChange = vi.fn();
  renderWithProviders(<CreatorRail creators={{ accounts: ACCOUNTS.map((a) => ({ ...a, is_active: true, proxy_down: false })), value: "acc-a", onChange, phoneChips: true }}><div /></CreatorRail>);
  const chips = screen.getByRole("group", { name: "Creators" });
  expect(within(chips).queryByTestId("creator-chip-all")).toBeNull();
  fireEvent.click(within(chips).getByRole("button", { name: "Creator B" }));
  expect(onChange).toHaveBeenCalledWith("acc-b");
});

describe("/creators/leaks Google previews", () => {
  const MEDIA_LEAK = CREATOR_LEAKS.find((l: { preview: unknown }) => l.preview);
  const OTHER = { ...MEDIA_LEAK, leak_id: "lk_0006", title: "someone else entirely", url: "https://pics.example-leaks.test/other",
    preview: { vertical: "images", seen_at: "2026-11-26T04:00:00Z" } };
  const TWO = [...CREATOR_LEAKS, OTHER];
  const SHOWN = [MEDIA_LEAK, OTHER];
  const PREVIEW = "/admin/leaks/watches/acc-a?preview=1";
  const thumb = (id: string, account = "acc-a") => `/admin/leaks/watches/${account}/leaks/${id}/thumb`;
  const imagesTab = async () => fireEvent.click(await screen.findByRole("button", { name: "Images", pressed: false }, { timeout: 4000 }));
  const grid = async (name = "Creator A") => {
    if (!screen.queryByRole("button", { name: "Images", pressed: true })) await imagesTab();
    return screen.findByRole("list", { name: `${name} Google previews` }, { timeout: 4000 });
  };
  const tile = (list: HTMLElement, id: string) => list.querySelector(`[data-tile="${id}"]`) as HTMLElement;
  const unblur = (t: HTMLElement) => within(t).queryByRole("button", { name: /^(Reveal|Hide) preview: / });
  const googleTab = () => screen.getByRole("tab", { name: /^Google/ });
  const blurred = (t: HTMLElement) => t.querySelector("img")!.className.includes("blur-md");
  const google = (routes: Record<string, Answer> = {}, s = setup({ key: "set" })) => {
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a");
    serve(s, { "/admin/leaks/roster": MERGED, "/admin/leaks/watches/acc-a": drill(TWO), [PREVIEW]: drill(SHOWN), ...routes });
  };

  beforeEach(() => setBlurMode("hover"));
  afterEach(() => act(() => setBlurMode("off")));

  it("a Creator opens on the Google view with no view param, newest seen first, each tile blurred under a Reveal button", async () => {
    google();
    const { container } = renderWithProviders(<Page />);
    const list = await grid();
    expect(within(list).getAllByRole("listitem").map((li) => li.dataset.tile)).toEqual(["lk_0005", "lk_0006"]);
    expect(googleTab().getAttribute("aria-selected")).toBe("true");
    expect(googleTab().textContent).toBe("Google2");
    const t = tile(list, "lk_0005");
    const img = t.querySelector("img")!;
    expect([img.getAttribute("src"), img.getAttribute("alt"), img.getAttribute("loading")]).toEqual([thumb("lk_0005"), "Google preview", "eager"]);
    expect(blurred(t)).toBe(true);
    expect(unblur(t)!.getAttribute("aria-pressed")).toBe("false");
    expect(unblur(t)!.getAttribute("aria-label")).toBe(`Reveal preview: ${MEDIA_LEAK.title}`);
    expect(relayGet).toHaveBeenCalledWith(PREVIEW, { accountId: null });
    expect(t.getAttribute("title")).toBe("Seen in Google Images · 27 Nov");
    expect(t.querySelector('[data-pill="live"]')?.getAttribute("title")).toBe("Visible on Google");
    const [photo, caption] = within(t).getAllByRole("link");
    expect([photo.getAttribute("href"), photo.getAttribute("target"), photo.getAttribute("rel")])
      .toEqual([MEDIA_LEAK.url, "_blank", "noopener noreferrer nofollow"]);
    expect(img.closest("a")).toBe(photo);
    expect(unblur(t)!.closest("a")).toBeNull();
    expect([caption.getAttribute("href"), caption.textContent]).toEqual([MEDIA_LEAK.url, expect.stringContaining("example-leaks.test")]);
    expect(container.querySelector("[data-leak]")).toBeNull();
  });

  it("a click on Reveal unblurs only that tile, a second click blurs it, and Reveal never navigates", async () => {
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

  it("blur off shows every tile clear under a Hide button, and turning blur on blurs them all again", async () => {
    setBlurMode("off");
    google();
    renderWithProviders(<Page />);
    let list = await grid();
    const both = () => [blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))];
    expect(both()).toEqual([false, false]);
    expect(unblur(tile(list, "lk_0005"))!.getAttribute("aria-label")).toBe(`Hide preview: ${MEDIA_LEAK.title}`);
    expect(screen.getByRole("button", { name: "Hide all" })).toBeTruthy();
    fireEvent.click(unblur(tile(list, "lk_0005"))!);
    expect(both()).toEqual([true, false]);
    act(() => setBlurMode("hover"));
    list = await grid();
    await waitFor(() => expect(both()).toEqual([true, true]));
    expect(screen.getByRole("button", { name: "Reveal all" })).toBeTruthy();
    act(() => setBlurMode("off"));
    await waitFor(() => expect(both()).toEqual([false, false]));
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
    <Carousel label="Slots" caption="" tiles={tiles} revealedOf={() => false} scopeAccountId={null} onFlip={() => {}} />
  );
  const slide = (root: HTMLElement, id: string) => root.querySelector(`[data-carousel-tile="${id}"]`) as HTMLElement;

  it("closes the photo when the refreshed carousel drops its tile", () => {
    const tiles = previewTiles([{ ...MEDIA_LEAK, leak_id: "removed-on-refresh" }], "acc-a", new Date(), "UTC");
    const { rerender } = renderWithProviders(carousel(tiles));
    fireEvent.click(screen.getByRole("button", { name: /^View larger:/ }));
    expect(screen.getByRole("dialog")).toBeVisible();
    rerender(carousel([]));
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(carousel(tiles));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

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
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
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
      expect(document.activeElement).toBe(within(t).getAllByRole("link")[0]);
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
    await waitFor(() => expect(googleTab().textContent).toBe("Google2"));
    expect(container.querySelector("img")).toBeNull();
    const tab = googleTab();
    tab.focus();
    fireEvent.click(tab);
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
    expect(screen.getByRole("tabpanel", { name: /^Google/ })).toContainElement(await grid());
    expect(document.activeElement).toBe(googleTab());
    fireEvent.click(screen.getByRole("tab", { name: /^Leaks/ }));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a&view=list", { scroll: false });
    await screen.findByRole("table", { name: "Creator A Leaks" });
  });

  it("the Mega tab sits right of Google, keeps view=mega in the URL and lists only the leakshaven packs", async () => {
    const PACK = CREATOR_LEAKS.find((l: { kind: string }) => l.kind === "mega");
    google();
    renderWithProviders(<Page />);
    await grid();
    await waitFor(() => expect(screen.getAllByRole("tab").map((t) => t.textContent?.replace(/\d+\+?$/, ""))).toEqual(["Leaks", "Google", "Mega"]));
    expect(screen.getByRole("tab", { name: /^Mega/ }).textContent).toBe("Mega1");
    fireEvent.click(screen.getByRole("tab", { name: /^Mega/ }));
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a&view=mega", { scroll: false });
    const list = await screen.findByRole("list", { name: "Creator A Mega" });
    expect(within(list).getAllByRole("link").map((a) => [a.getAttribute("href"), a.getAttribute("target")])).toEqual([[PACK.url, "_blank"]]);
    expect(screen.getByRole("tabpanel", { name: /^Mega/ })).toContainElement(list);
  });

  it("keeps the Mega deep link while pending and paginates to packs with previews off", async () => {
    const pack = CREATOR_LEAKS.find((l: Leak) => l.kind === "mega");
    const other = CREATOR_LEAKS.filter((l: Leak) => l.kind !== "mega");
    let finish!: (value: ReturnType<typeof drill>) => void;
    const pending = new Promise<ReturnType<typeof drill>>((resolve) => { finish = resolve; });
    google({
      "/admin/leaks/watches/acc-a": () => pending,
      "/admin/leaks/watches/acc-a?cursor=more": drill([pack]),
    }, setup({ key: "set", previews: false }));
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=mega");
    renderWithProviders(<Page />);
    const tab = await screen.findByRole("tab", { name: /^Mega/ });
    expect(tab).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("tab", { name: /^Google/ })).toBeNull();
    finish(drill(other, "more"));
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
    const packs = await screen.findByRole("list", { name: "Creator A Mega" });
    expect(within(packs).getByRole("link")).toHaveAttribute("href", pack.url);
    expect(relayGet.mock.calls.some(([path]) => String(path).includes("preview=1"))).toBe(false);
  });

  it("keeps the requested Mega tab and shows the empty panel", async () => {
    const NONE = TWO.filter((l: { kind: string }) => l.kind !== "mega");
    google({ "/admin/leaks/watches/acc-a": drill(NONE) });
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=mega");
    renderWithProviders(<Page />);
    const empty = await screen.findByText("No Mega packs found yet.");
    expect(screen.getByRole("tabpanel", { name: /^Mega/ })).toContainElement(empty);
  });

  it("focus moving into the carousel pauses it, so the focused tile stays put", async () => {
    reducedMotion = false;
    google();
    renderWithProviders(<Page />);
    const carousel = await screen.findByRole("list", { name: "Creator A images" }, { timeout: 4000 });
    await waitFor(() => expect(carousel.querySelector("button")).toBeTruthy());
    expect(screen.getByRole("button", { name: "Pause carousel" }).getAttribute("aria-pressed")).toBe("false");
    act(() => (carousel.querySelector("a, button") as HTMLElement).focus());
    expect(screen.getByRole("button", { name: "Play carousel" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("Reveal all clears every tile and the carousel, a tile can hide on its own, Hide all blurs all again", async () => {
    google();
    renderWithProviders(<Page />);
    const carousel = await screen.findByRole("list", { name: "Creator A images" }, { timeout: 4000 });
    fireEvent.click(screen.getByRole("button", { name: "Reveal all" }));
    expect(carousel.querySelector("img")!.className).not.toContain("blur-md");
    const list = await grid();
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([false, false]);
    fireEvent.click(unblur(tile(list, "lk_0006"))!);
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([false, true]);
    fireEvent.click(screen.getByRole("button", { name: "Hide all" }));
    expect([blurred(tile(list, "lk_0005")), blurred(tile(list, "lk_0006"))]).toEqual([true, true]);
  });

  it("the search box starts on <username> nude, searches the open tab on Google, and the clear button empties it", async () => {
    google();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      renderWithProviders(<Page />);
      const box = await screen.findByRole("textbox", { name: "Search Google" }, { timeout: 4000 }) as HTMLInputElement;
      expect(box.value).toBe("miavale nude");
      fireEvent.click(screen.getByRole("button", { name: "Search on Google" }));
      expect(open).toHaveBeenLastCalledWith("https://www.google.com/search?safe=off&q=miavale%20nude", "_blank", "noopener,noreferrer");
      await grid();
      fireEvent.click(screen.getByRole("button", { name: "Search on Google" }));
      expect(open).toHaveBeenLastCalledWith("https://www.google.com/search?safe=off&tbm=isch&q=miavale%20nude", "_blank", "noopener,noreferrer");
      fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
      expect(box.value).toBe("");
      fireEvent.click(screen.getByRole("button", { name: "Videos", pressed: false }));
      expect(await screen.findByText("No video results for this Creator yet.")).toBeTruthy();
    } finally {
      open.mockRestore();
    }
  });

  it("All lists every Leak as a Google row whose title opens the Leak in a new tab, under the photo strip", async () => {
    google();
    renderWithProviders(<Page />);
    const rows = await screen.findByRole("list", { name: "Creator A web results" }, { timeout: 4000 });
    const page = TWO.find((l: { kind: string }) => l.kind === "page");
    const r = rows.querySelector(`[data-serp-row="${page.leak_id}"]`) as HTMLElement;
    const link = within(r).getByRole("link");
    expect([link.getAttribute("href"), link.getAttribute("target")]).toEqual([page.url, "_blank"]);
    expect(link.textContent).toContain(page.title);
    expect(link.textContent).toContain(new URL(page.url).hostname);
    const strip = screen.getByRole("list", { name: "Creator A images" });
    expect(strip.compareDocumentPosition(rows) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("All links to media left out of its carousel", async () => {
    const media = { ...MEDIA_LEAK, title: "Media without a preview", preview: null };
    google({ "/admin/leaks/watches/acc-a": drill([media]) });
    renderWithProviders(<Page />);
    const link = await screen.findByRole("link", { name: /Media without a preview/ });
    expect(link.getAttribute("href")).toBe(media.url);
  });

  it("Videos lists Leaks the service marks as video pages, each opening the Leak", async () => {
    const page = TWO.find((l: { kind: string }) => l.kind === "page");
    const video = { ...page, leak_id: "lk_vid", title: "clip", url: "https://tube.example/videos/clip", page_kind: "video" };
    google({ "/admin/leaks/watches/acc-a": drill([...TWO, video]) });
    renderWithProviders(<Page />);
    fireEvent.click(await screen.findByRole("button", { name: "Videos", pressed: false }, { timeout: 4000 }));
    const list = await screen.findByRole("list", { name: "Creator A video results" });
    expect([...list.querySelectorAll<HTMLElement>("[data-serp-video]")].map((li) => li.dataset.serpVideo)).toEqual(["lk_vid"]);
    expect(within(list).getByRole("link", { name: /^Play on / }).getAttribute("href")).toBe(video.url);
  });

  it("strip tiles land one by one with an N shown count", async () => {
    reducedMotion = false;
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    try {
      google();
      renderWithProviders(<Page />);
      const strip = await screen.findByRole("list", { name: "Creator A images" }, { timeout: 4000 });
      const count = () => strip.querySelectorAll("[data-carousel-tile]").length;
      await waitFor(() => expect(count()).toBe(1));
      expect(screen.getByText("1 shown")).toBeTruthy();
      act(() => vi.advanceTimersByTime(300));
      expect(count()).toBe(2);
      expect(screen.getByText("2 shown")).toBeTruthy();
    } finally {
      vi.useRealTimers();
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

  it("with no preview yet the All tab still lists every Leak and the Images tab says so", async () => {
    const withoutPreviews = TWO.map((l: Leak) => ({ ...l, preview: null }));
    google({ "/admin/leaks/watches/acc-a": drill(withoutPreviews), [PREVIEW]: drill([]) });
    renderWithProviders(<Page />);
    const rows = await screen.findByRole("list", { name: "Creator A web results" }, { timeout: 4000 });
    expect(rows.querySelectorAll("[data-serp-row]").length).toBe(withoutPreviews.length);
    expect(screen.queryByRole("list", { name: "Creator A images" })).toBeNull();
    await imagesTab();
    expect(screen.getByText("No image results for this Creator yet.")).toBeTruthy();
  });

  it("with no Leaks and no previews the Google view says so", async () => {
    google({ "/admin/leaks/watches/acc-a": drill([]), [PREVIEW]: drill([]) });
    renderWithProviders(<Page />);
    expect(await screen.findByText("No Leaks for this Creator yet.")).toBeTruthy();
  });

  it("an empty first preview page with more to come shows Load more, not the empty line, and page 2 fills the grid", async () => {
    google({ [PREVIEW]: drill([], "c2"), [`${PREVIEW}&cursor=c2`]: drill(SHOWN) });
    renderWithProviders(<Page />);
    await imagesTab();
    const more = await screen.findByRole("button", { name: "Load more" }, { timeout: 4000 });
    expect(screen.queryByText("No image results for this Creator yet.")).toBeNull();
    fireEvent.click(more);
    const list = await grid();
    expect(within(list).getAllByRole("listitem").map((li) => li.dataset.tile)).toEqual(["lk_0005", "lk_0006"]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("keeps All and Videos usable when the preview query fails", async () => {
    const video = { ...TWO.find((l: { kind: string }) => l.kind === "page"), leak_id: "lk_video", title: "Only in the Leak list", page_kind: "video" };
    google({ "/admin/leaks/watches/acc-a": drill([video]), [PREVIEW]: () => { throw new Error("preview read failed"); } });
    renderWithProviders(<Page />);
    await screen.findByRole("link", { name: /Only in the Leak list/ });
    await imagesTab();
    await screen.findByText("Couldn't load the Google previews.");
    fireEvent.click(screen.getByRole("button", { name: "Videos", pressed: false }));
    expect(within(await screen.findByRole("list", { name: "Creator A video results" })).getByRole("link", { name: "Only in the Leak list" })).toBeTruthy();
  });

  it("names the failed Google previews read", async () => {
    const fail = () => { throw new Error("read failed"); };
    google({ "/admin/leaks/watches/acc-a": fail, [PREVIEW]: fail });
    function Views() {
      const { watch } = useRefreshCheck("acc-a", null);
      return <LeakCreatorViews creatorId="acc-a" scopeAccountId={null} name="Creator A"
        previews view="google" onView={() => {}} watch={watch} counts={null} leakCount={null} />;
    }
    renderWithProviders(<Views />);
    await imagesTab();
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
    google({ "/admin/leaks/watches/acc-a": drill(TWO.filter((l: Leak) => l.kind !== "mega")) }, setup({ key: "set", previews: false }));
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
    expect(screen.queryByRole("tab", { name: /^Google/ })).toBeNull();
    expect(screen.queryByRole("img", { name: "Google" })).toBeNull();
    expect(screen.queryByText(/What Google Images shows/)).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    fireEvent.click(screen.getByTestId("of-all-creators-row"));
    await screen.findByRole("region", { name: "All Models" });
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("preview=1"))).toBe(false);
    expect(screen.queryByRole("region", { name: "Google Images today" })).toBeNull();
  });

  it("All Models shows the Google Images today carousel with Creator names, and a tile's pop-out opens that Creator's Google view", async () => {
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
    fireEvent.click(within(t).getByRole("button", { name: /^View larger: / }));
    const pop = screen.getByRole("dialog", { name: "Creator A" });
    fireEvent.click(within(pop).getByRole("button", { name: "Open Creator A's Google view" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(replace).toHaveBeenLastCalledWith("/creators/leaks?open=acc-a", { scroll: false });
    expect(blurred(tile(await grid(), "lk_0005"))).toBe(true);
  });

  it("a strip tile pops out big and blurred with its details; Reveal, arrows, ←/→ and Esc work and nothing navigates", async () => {
    const all = asAll("leaks_preview_only");
    const base = all.leaks.find((l: { preview: unknown; account_id?: string }) => l.preview && l.account_id);
    const more = ["lk_pop1", "lk_pop2"].map((leak_id) => ({ ...base, leak_id, title: leak_id }));
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": { ...all, leaks: [...all.leaks, ...more] } });
    renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    const slides = [...strip.querySelectorAll<HTMLElement>("[data-carousel-tile]")];
    expect(slides.length).toBeGreaterThan(1);
    const calls = replace.mock.calls.length;
    fireEvent.click(within(slides[0]).getByRole("button", { name: /^View larger: / }));
    let pop = screen.getByRole("dialog");
    const img = () => pop.querySelector("img")!;
    expect(img().getAttribute("src")).toBe(slides[0].querySelector("img")!.getAttribute("src"));
    expect(img().className).toContain("blur-2xl");
    expect(pop.querySelector("[data-pill]")).toBeTruthy();
    expect(pop.textContent).toContain("1 / ");
    const open = within(pop).getByRole("link", { name: "Open page" });
    expect([open.getAttribute("target"), open.getAttribute("rel")]).toEqual(["_blank", "noopener noreferrer"]);
    fireEvent.click(within(pop).getByRole("button", { name: /^Reveal preview: / }));
    expect(img().className).not.toContain("blur");
    expect(slides[0].querySelector("img")!.className).not.toContain("blur-md");
    fireEvent.click(within(pop).getByRole("button", { name: "Next photo" }));
    expect(img().getAttribute("src")).toBe(slides[1].querySelector("img")!.getAttribute("src"));
    expect(img().className).toContain("blur-2xl");
    fireEvent.keyDown(document, { key: "ArrowLeft" });
    expect(img().getAttribute("src")).toBe(slides[0].querySelector("img")!.getAttribute("src"));
    fireEvent.keyDown(document, { key: "ArrowLeft" });
    expect(pop.textContent).toContain(`${slides.length} / ${slides.length}`);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    act(() => setBlurMode("off"));
    fireEvent.click(within(strip.querySelector<HTMLElement>("[data-carousel-tile]")!).getByRole("button", { name: /^View larger: / }));
    pop = screen.getByRole("dialog");
    expect(img().className).not.toContain("blur");
    expect(within(pop).getByRole("button", { name: /^Hide preview: / })).toBeTruthy();
    expect(replace.mock.calls.length).toBe(calls);
  });

  it("a Creator's Google view carousel pops out too, with no Google view button, and its grid tiles still only flip", async () => {
    google();
    renderWithProviders(<Page />);
    const carousel = await screen.findByRole("list", { name: "Creator A images" }, { timeout: 4000 });
    fireEvent.click(within(carousel).getAllByRole("button", { name: /^View larger: / })[0]);
    const pop = screen.getByRole("dialog", { name: "Creator A" });
    expect(within(pop).queryByRole("button", { name: /Google view/ })).toBeNull();
    fireEvent.click(within(pop).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    const list = await grid();
    fireEvent.click(unblur(tile(list, "lk_0005"))!);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(blurred(tile(list, "lk_0005"))).toBe(false);
  });

  it("shows an unavailable state for a null strip read", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": { ...NO_LEAKS, leaks: null },
    });
    renderWithProviders(<Page />);
    expect(await screen.findByText("Google previews unavailable.")).toBeTruthy();
  });

  it("resets Reveal all on a strip scope change", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": asAll("leaks_preview_only"),
    });
    const view = (accountId: string | null) => <AllModels accountId={accountId} names={{ "acc-a": "Creator A" }}
      onPick={() => {}} onPreview={() => {}} previews counts={null} week={weekSums([])} summary={null} />;
    const { rerender } = renderWithProviders(view(null));
    fireEvent.click(await screen.findByRole("button", { name: "Reveal all" }));
    rerender(view("acc-a"));
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    expect(within(strip).getByRole("button", { name: "Reveal all" })).toHaveAttribute("aria-pressed", "false");
    expect(blurred(slide(strip, "lk_0005"))).toBe(true);
  });

  it("keeps mounted strip and pop-out images on an identical strip refresh", async () => {
    const rows = ["refetch-first", "refetch-second"].map((leak_id) => ({ ...MEDIA_LEAK, leak_id, account_id: "acc-a" }));
    const path = "/admin/leaks/all?preview=1";
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, [path]: () => drill(rows) });
    const { queryClient } = renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    const stripImages = () => rows.map(({ leak_id }) => slide(strip, leak_id)?.querySelector("img[src]"));
    const images = stripImages();
    for (const img of images) fireEvent.load(img!);
    fireEvent.click(within(slide(strip, rows[0].leak_id)).getByRole("button"));
    const popImage = () => screen.getByRole("dialog").querySelector("img[src]");
    const image = popImage()!;
    fireEvent.load(image);
    const reads = relayGet.mock.calls.filter(([url]) => url === path).length;
    vi.setSystemTime(Date.now() + 1000);
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: leakKeys.strip(null) });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(relayGet.mock.calls.filter(([url]) => url === path)).toHaveLength(reads + 1);
    stripImages().forEach((img, i) => expect(img).toBe(images[i]));
    expect(popImage()).toBe(image);
  });

  it.each([true, false])("retries exhausted strip and pop-out thumbs on identical refresh (backfill: %s)", async (backfill) => {
    const id = `popout-exhaustion-${backfill}`;
    const remaining = { ...MEDIA_LEAK, leak_id: `strip-backfill-${backfill}`, account_id: "acc-a" };
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": () => drill([
        { ...remaining, leak_id: id, preview: { ...remaining.preview, seen_at: "2026-11-30T00:00:00Z" } },
        ...(backfill ? [remaining] : []),
      ]),
    });
    const { queryClient } = renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    if (!backfill) {
      const stripImage = () => slide(strip, id)?.querySelector("img[src]");
      fireEvent.error(stripImage()!);
      await waitFor(() => expect(stripImage()).toBeTruthy(), { timeout: RETRY_MS + 1000 });
      fireEvent.error(stripImage()!);
    }
    fireEvent.click(within(slide(strip, id)).getByRole("button"));
    const pop = screen.getByRole("dialog");
    const img = () => pop.querySelector<HTMLImageElement>("img[src]")!;
    fireEvent.error(img());
    await waitFor(() => expect(img()).toBeTruthy(), { timeout: RETRY_MS + 1000 });
    fireEvent.error(img());
    expect(within(pop).getByText("Preview unavailable")).toBeVisible();
    if (backfill) expect(slide(strip, id)).toBeNull();
    else expect(within(slide(strip, id)).getByText("Preview unavailable")).toBeVisible();
    vi.setSystemTime(Date.now() + 1000);
    await act(() => queryClient.invalidateQueries({ queryKey: leakKeys.strip(null) }));
    await waitFor(() => expect(slide(strip, id)?.querySelector("img[src]")).toBeTruthy());
    expect(screen.getByRole("dialog")).toBe(pop);
    expect(img()).toBeVisible();
  });

  it("labels stale strip previews", async () => {
    serve(setup({ key: "set" }), {
      "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": { ...asAll("leaks_preview_only"), stale: true },
    });
    renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    expect(await within(strip).findByText("Showing the last good copy.")).toBeTruthy();
  });

  it("the strip hides when empty, and blur off draws it clear under Hide all", async () => {
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": NO_LEAKS });
    renderWithProviders(<Page />);
    await screen.findByRole("region", { name: "All Models" });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/leaks/all?preview=1", { accountId: null }));
    expect(screen.queryByRole("region", { name: "Google Images today" })).toBeNull();
    cleanup();
    act(() => setBlurMode("off"));
    serve(setup({ key: "set" }), { "/admin/leaks/roster": MERGED, "/admin/leaks/all?preview=1": asAll("leaks_preview_only") });
    renderWithProviders(<Page />);
    const strip = await screen.findByRole("region", { name: "Google Images today" });
    await waitFor(() => expect(strip.querySelector("img")).toBeTruthy());
    expect(strip.querySelector("img")!.className).not.toContain("blur-md");
    expect(within(strip).getByRole("button", { name: "Hide all" })).toBeTruthy();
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
  const sites = () => screen.findByRole("region", { name: "Top sites" }, { timeout: 4000 });

  afterEach(() => act(() => setBlurMode("off")));

  it("real-shape data: number line, then Top sites above the Leak views, and no Google preview card", async () => {
    open();
    const { container } = renderWithProviders(<Page />);
    const top = await sites();
    expect(container.querySelector("[data-number-line]")!.textContent).toBe("78leak linkson 12 sites · 78 pages+1 new· 8 live now");
    expect(container.querySelector('dl[aria-label="Counts"]')).toBeNull();
    expect(screen.queryByRole("region", { name: "What fans see on Google" })).toBeNull();
    expect(container.querySelector("[data-hero] img")).toBeNull();
    expect([...top.querySelectorAll("[data-site]")].map((li) => li.textContent)).toHaveLength(5);
    expect(top.textContent).toContain("top 5 of 12");
    expect(top.compareDocumentPosition(screen.getByRole("tab", { name: /^Google/ })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each([
    ["an older watch timestamp", "2026-11-26T12:00:00Z", "2026-11-28T12:00:00Z"],
    ["an invalid watch timestamp", "invalid", "2026-11-28T12:00:00Z"],
    ["a newer watch timestamp", "2026-11-28T12:00:00Z", "2026-11-26T12:00:00Z"],
    ["an invalid roster timestamp", "2026-11-28T12:00:00Z", "invalid"],
  ])("uses the latest valid check with %s", async (_, watchChecked, rosterChecked) => {
    open({
      "/admin/leaks/roster": { ...MERGED, rows: [{ ...MERGED.rows[0], last_checked_at: rosterChecked }] },
      "/admin/leaks/watches/acc-a": { ...drill(REAL), last_checked_at: watchChecked },
    });
    renderWithProviders(<Page />);
    expect(await screen.findByText(/^@miavale · Checked today\b/i)).toBeTruthy();
  });

  it("a never-checked Creator with an empty leak read has no number line", async () => {
    open({
      "/admin/leaks/roster": { ...MERGED, rows: [{ ...MERGED.rows[0], seeded: false, counts: null,
        last_checked_at: null, next_check_at: null }] },
      "/admin/leaks/watches/acc-a": { ...drill([]), last_checked_at: null },
    });
    const { container } = renderWithProviders(<Page />);
    expect(await screen.findByText("@miavale · Not checked yet")).toBeTruthy();
    expect(container.querySelector("[data-number-line]")).toBeNull();
  });

  it("a Creator with seeded counts but no check timestamp keeps its number line", async () => {
    open({
      "/admin/leaks/roster": { ...MERGED, rows: [{ ...MERGED.rows[0], last_checked_at: null }] },
      "/admin/leaks/watches/acc-a": { ...drill(REAL), last_checked_at: null },
    });
    const { container } = renderWithProviders(<Page />);
    await sites();
    expect(container.querySelector("[data-number-line]")?.textContent).toMatch(/^78leak links/);
  });

  it("labels Top sites as loaded results when more leaks exist", async () => {
    open({ "/admin/leaks/watches/acc-a": drill(REAL, "next") });
    renderWithProviders(<Page />);
    expect((await sites()).textContent).toContain("Leaks in loaded results · top 5 of 12+");
  });

  it("shows a lower bound in the number line and Leaks tab when loaded rows exceed the roster total", async () => {
    open({ "/admin/leaks/watches/acc-a": drill(REAL, "next") });
    const { container } = renderWithProviders(<Page />);
    expect((await screen.findByRole("tab", { name: /^Leaks/ })).textContent).toBe("Leaks78+");
    expect(container.querySelector("[data-number-line]")?.textContent).toMatch(/^78\+leak links/);
  });

  it("keeps Top sites partial when a repeated cursor stops pagination", async () => {
    const path = "/admin/leaks/watches/acc-a";
    open({ [path]: drill(REAL.slice(0, 2), "next"), [`${path}?cursor=next`]: drill(REAL.slice(2, 4), "next") });
    window.history.replaceState({}, "", "/creators/leaks?open=acc-a&view=list");
    renderWithProviders(<Page />);
    fireEvent.click(await screen.findByRole("button", { name: "Show all" }));
    expect(await screen.findByText("Couldn't load more Leaks.")).toBeTruthy();
    expect((await sites()).textContent).toContain("Leaks in loaded results");
  });

  it("a Team Leader in the offer view with no offer keeps the inactive Removal card and gets no CTA", async () => {
    open({ "/admin/leaks/watches/acc-a": { ...offered(REAL), offer: null } });
    renderWithProviders(<Page />);
    await sites();
    const removalCard = screen.getByRole("region", { name: "Removal" });
    expect(within(removalCard).getByRole("heading", { name: "Removal is not active for Creator" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Contact us to start removal" })).toBeNull();
  });

  it("a former Creator with an offer keeps the counts and notices date", async () => {
    const watch = offered(REAL);
    open({
      "/admin/leaks/watches/acc-a": {
        ...watch,
        removal: { ...watch.removal, status: "former", view: "past", counts: { noticed: 7 },
          notices_updated_at: "2026-11-27T04:05:00Z" },
      },
      "/admin/leaks/watches/acc-a/offer": OFFER_READ,
    });
    renderWithProviders(<Page />);
    await sites();
    const removal = screen.getByRole("region", { name: "Removal" });
    expect(within(removal).getByText("Notices sent")).toBeTruthy();
    expect(within(removal).getByText("7")).toBeTruthy();
    expect(within(removal).getByText(/^Notices updated /)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Contact us to start removal" })).toBeTruthy();
  });

  it("a snoozed offer keeps the Removal card and gets no CTA", async () => {
    const snoozed = offered(REAL);
    open({ "/admin/leaks/watches/acc-a": { ...snoozed, removal: { ...snoozed.removal, offer_snoozed_until: "2026-12-04T12:00:00Z" } } });
    renderWithProviders(<Page />);
    await sites();
    expect(screen.getByRole("region", { name: "Removal" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Contact us to start removal" })).toBeNull();
  });

  it("no video on the page: Top sites sits under the CTA at full width, the CTA opens the popup that keeps the video", async () => {
    open({ "/admin/leaks/watches/acc-a": offered(REAL), "/admin/leaks/watches/acc-a/offer": OFFER_READ });
    const { container } = renderWithProviders(<Page />);
    await sites();
    expect(container.querySelector("[data-hero] video")).toBeNull();
    expect(screen.queryByRole("complementary", { name: "How removal works" })).toBeNull();
    expect(container.querySelector("[data-hero]")!.className).not.toContain("grid-cols-");
    const cta = screen.getByRole("button", { name: "Contact us to start removal" });
    expect(cta.compareDocumentPosition(screen.getByRole("region", { name: "Top sites" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(relayGet.mock.calls.filter(([path]) => path === "/admin/leaks/watches/acc-a/offer")).toHaveLength(0);
    fireEvent.click(cta);
    const dialog = await screen.findByRole("dialog", { name: "Start removal for Creator A" });
    await waitFor(() => expect(dialog.querySelector("video")).toBeTruthy());
    expect(within(dialog).getByRole("link", { name: "Message the Removal team" }).getAttribute("href")).toBe(OFFER.contact_url);
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("withholds contact during the popup's read and closes when the offer was withdrawn", async () => {
    let refuse!: (error: Error) => void;
    const pending = new Promise<never>((_, reject) => { refuse = reject; });
    const path = "/admin/leaks/watches/acc-a/offer";
    open({ "/admin/leaks/watches/acc-a": offered(REAL), [path]: () => pending });
    renderWithProviders(<Page />);
    await sites();
    fireEvent.click(screen.getByRole("button", { name: "Contact us to start removal" }));
    const dialog = await screen.findByRole("dialog", { name: "Start removal for Creator A" });
    try {
      expect(within(dialog).queryByRole("link", { name: "Message the Removal team" })).toBeNull();
      await waitFor(() => expect(relayGet.mock.calls.filter(([url]) => url === path)).toHaveLength(1));
    } finally {
      refuse(new RelayError(404, "Not Found"));
    }
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
