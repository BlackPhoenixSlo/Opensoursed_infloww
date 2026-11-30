import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

import { StartRemovalPopup } from "@/components/leaks/StartRemovalPopup";
import { leakKeys } from "./leakKeys";
import { offerGate, Player, type OfferRead } from "./offerVideo";
import type { RemovalOffer } from "@/components/leaks/removalOffer";
import type { Leak } from "@/components/leaks/leakView";
import { golden } from "@/app/creators/leaks/leakPageHarness";
import { relay, RelayError } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const BRAND = "Example Removal";
const CONTACT = "https://removal.example/contact";
const OFFER: RemovalOffer = { contact_url: CONTACT, angle: "came_back", n: 1 };
const CUES = [
  { t_s: 3, kind: "google" }, { t_s: 9.5, kind: "google_images" }, { t_s: 16, kind: "mega" },
  { t_s: 22, kind: "forum" }, { t_s: 28, kind: "x" }, { t_s: 40, kind: "end" },
] as const;
const leak = (id: string, title: string, kind = "page") =>
  ({ leak_id: id, leak_site: "example-leaks.test", kind, title, pill: "live" as const, preview: null });
const READ: OfferRead = {
  offer: OFFER,
  preview_leak: null,
  video: { duration_s: 42, has_poster: true, cues: [...CUES] },
  scenes: {
    google: [leak("lk_0001", "miavale onlyfans leak"), leak("lk_0002", "mia.vale.x thread")],
    google_images: [leak("lk_0010", "mia vale images", "media")],
    mega: [], forum: [], x: [],
  },
  last_checked_at: "2026-11-27T04:05:00Z",
  counts: { live: 14, cached: 5, gone: 3, listed: 4, not_checked: 0 },
  report: {
    links: 26, partial: false, images: 1, sites: 2,
    rows: [{ site: "example-leaks.test", title: "miavale onlyfans leak", pill: "live" }, { site: "forum.example.test", title: "mia.vale.x thread", pill: "cached" }],
  },
};

let media: Record<string, boolean> = {};
const realImage = globalThis.Image;
let probes = 0;

class ProbeImage {
  constructor() {
    probes += 1;
  }
}

beforeEach(() => {
  relayGet.mockReset();
  media = {};
  probes = 0;
  globalThis.Image = ProbeImage as unknown as typeof Image;
  window.matchMedia = ((q: string) => ({
    matches: !!media[q], media: q, addEventListener() {}, removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  globalThis.Image = realImage;
});

describe("offerGate", () => {
  it.each([
    ["cached success", false, true, null, false, "loading"],
    ["cached refusal", false, false, new RelayError(404, null), false, "loading"],
    ["fresh success", true, true, null, false, "ready"],
    ["fresh refusal", true, false, new RelayError(404, null), false, "refused"],
    ["fresh error", true, false, new RelayError(502, null), false, "failed"],
    ["fresh error with data", true, false, new RelayError(502, null), true, "ready"],
    ["refusal after a fresh success", true, false, new RelayError(404, null), true, "refused"],
  ] as const)("%s", (_, isFetchedAfterMount, isSuccess, error, verified, want) => {
    expect(offerGate({ isFetchedAfterMount, isSuccess, error, verified })).toBe(want);
  });
});

const LINK = "Message the Removal team";

const open = async (read: OfferRead | Error = READ, onClose = vi.fn(), onNotNow = vi.fn()) => {
  if (read instanceof Error) relayGet.mockRejectedValue(read);
  else relayGet.mockResolvedValue(read);
  renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false}
    onClose={onClose} onNotNow={onNotNow} />);
  const dialog = await screen.findByRole("dialog", { name: "Start removal for Mia Vale" });
  if (!(read instanceof Error)) await within(dialog).findByRole("region", { name: "Results" });
  return { dialog, onClose, onNotNow };
};
const video = () => document.querySelector("video");
const overlay = () => document.querySelector<HTMLElement>("[data-overlay]");
const seek = async (t: number, event: "seeked" | "timeUpdate" = "seeked") => {
  const v = video()!;
  Object.defineProperty(v, "currentTime", { configurable: true, value: t });
  await act(async () => { fireEvent[event](v); });
};

describe("Start removal popup", () => {
  it("reads live with the roster scope and lays out video, results, then the contact link", async () => {
    const { dialog } = await open();
    expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a/offer", { accountId: "acc-b" });
    const v = video()!;
    const results = within(dialog).getByRole("region", { name: "Results" });
    const link = within(dialog).getByRole("link", { name: LINK });
    expect(v.compareDocumentPosition(results) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(results.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(link.getAttribute("href")).toBe(CONTACT);
    expect(results.parentElement).toContainElement(link);
    expect(results.parentElement).toContainElement(within(dialog).getByRole("button", { name: "Not now" }));
    expect(within(results).getByText("26 Leaks found")).toBeTruthy();
    expect(results.textContent).toContain("26 Leaks found, 14 live");
    expect(within(results).getByText(/^Last checked /)).toBeTruthy();
    expect(within(dialog).getByText("Opens a message to the Removal team. Nothing is filed until you agree.")).toBeTruthy();
    expect(dialog.querySelector("input[type=range]:not([aria-label=Seek]), [role=slider]:not([aria-label=Seek])")).toBeNull();
    expect(dialog.textContent).not.toContain(BRAND);
  });

  it("waits for its own offer read even when the dock read finishes first", async () => {
    const client = makeTestQueryClient();
    let completeDock!: (read: OfferRead) => void;
    let completePopup!: (read: OfferRead) => void;
    const dock = new Promise<OfferRead>((resolve) => { completeDock = resolve; });
    const popup = new Promise<OfferRead>((resolve) => { completePopup = resolve; });
    relayGet.mockReturnValueOnce(dock).mockReturnValueOnce(popup);
    const pendingDock = client.fetchQuery({
      queryKey: leakKeys.offer("acc-a", "acc-b"),
      queryFn: () => relay.get<OfferRead>("/admin/leaks/watches/acc-a/offer", { accountId: "acc-b" }),
    });
    renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false}
      onClose={vi.fn()} onNotNow={vi.fn()} />, client);
    try {
      await act(async () => {
        completeDock(READ);
        await pendingDock;
      });
      expect(screen.queryByRole("link", { name: LINK })).toBeNull();
      expect(video()).toBeNull();
      expect(relayGet).toHaveBeenCalledTimes(2);
    } finally {
      await act(async () => { completePopup(READ); });
    }
    expect(await screen.findByRole("link", { name: LINK })).toBeTruthy();
    expect(video()).toBeTruthy();
  });

  it("keeps the player and contact mounted during a background offer read", async () => {
    const client = makeTestQueryClient();
    relayGet.mockResolvedValueOnce(READ);
    renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false}
      onClose={vi.fn()} onNotNow={vi.fn()} />, client);
    const link = await screen.findByRole("link", { name: LINK });
    const player = video();
    expect(player).toBeTruthy();
    let complete!: (read: OfferRead) => void;
    relayGet.mockReturnValueOnce(new Promise<OfferRead>((resolve) => { complete = resolve; }));
    const key = leakKeys.offer("acc-a", "acc-b");
    try {
      await act(async () => {
        void client.invalidateQueries({ queryKey: key });
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      await waitFor(() => {
        expect(client.isFetching({ queryKey: key })).toBe(1);
        expect(video()).toBe(player);
        expect(screen.getByRole("link", { name: LINK })).toBe(link);
      });
    } finally {
      await act(async () => { complete(READ); });
    }
  });

  it("keeps the player and contact after a failed background read", async () => {
    const client = makeTestQueryClient();
    relayGet.mockResolvedValueOnce(READ);
    renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false}
      onClose={vi.fn()} onNotNow={vi.fn()} />, client);
    const link = await screen.findByRole("link", { name: LINK });
    const player = video();
    relayGet.mockRejectedValueOnce(new RelayError(502, { detail: "x" }));
    const key = leakKeys.offer("acc-a", "acc-b");
    await act(async () => {
      await client.refetchQueries({ queryKey: key });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(client.getQueryCache().findAll({ queryKey: key }).map((query) => query.state.status)).toEqual(["error"]);
    expect(video()).toBe(player);
    expect(screen.getByRole("link", { name: LINK })).toBe(link);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("cached data with a failed fresh read shows no contact link", async () => {
    const client = makeTestQueryClient();
    client.setQueryData(leakKeys.offer("acc-a", "acc-b"), READ);
    relayGet.mockRejectedValue(new RelayError(502, { detail: "x" }));
    renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false}
      onClose={vi.fn()} onNotNow={vi.fn()} />, client);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("link", { name: LINK })).toBeNull();
    expect(video()).toBeNull();
  });

  it("with no counts in the live read the results lead with the offer line", async () => {
    const { dialog } = await open({ ...READ, counts: null });
    expect(within(within(dialog).getByRole("region", { name: "Results" })).getByText("1 leak came back in the last 30 days.")).toBeTruthy();
  });

  describe("Top Leak slider is a random site mock, fapello 3 : X 1 : Reddit 1", () => {
    const top = { leak_id: "lk_0001", leak_site: "fapdump.example", kind: "media", title: "Mia set", first_seen_at: "2026-11-20T00:00:00Z", pill: "live" };
    const base = golden("creator_leaks").leaks[0];
    const pl = (id: string, preview: Leak["preview"]): Leak =>
      ({ ...base, leak_id: id, leak_site: `${id}.example`, title: `Mia ${id}`, pill: "live", preview, events: [] });
    const P = { vertical: "images" as const, seen_at: "2026-11-25T00:00:00Z" };
    const ID = { username: "mia.vale", display_name: "Mia", verified: true, platform: "onlyfans", on: true };
    afterEach(() => vi.restoreAllMocks());
    const openAt = async (r: number, leaks: Leak[] | null) => {
      vi.spyOn(Math, "random").mockReturnValue(r);
      relayGet.mockImplementation((path: string) => Promise.resolve(path.endsWith("/offer") ? { ...READ, preview_leak: top }
        : { tracked: true, identity: ID, leaks, next_cursor: null, stale: false }));
      renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={leaks !== null}
        onClose={vi.fn()} onNotNow={vi.fn()} />);
      const dialog = await screen.findByRole("dialog", { name: "Start removal for Mia Vale" });
      return within(dialog).findByRole("region", { name: "Top Leak, before and after" });
    };

    it.each([
      [0.1, "fapello", "fapello.com", "Page Not Found"],
      [0.7, "x", "x.com", "This media has been disabled in response to a report by the copyright owner."],
      [0.9, "reddit", "reddit.com", "[ Removed by Reddit in response to a copyright notice. ]"],
    ])("r=%s opens the %s mock: Creator name live, the site's removed page behind the slider", async (r, site, host, gone) => {
      const section = await openAt(r, null);
      const results = await within(screen.getByRole("dialog")).findByRole("region", { name: "Results" });
      expect(section.compareDocumentPosition(results) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(section.getAttribute("data-mock")).toBe(site);
      expect(section.textContent).toContain(`Example · ${host}`);
      expect(section.textContent).toContain("Mia Vale");
      const slider = within(section).getByRole("slider", { name: `Before and after: ${host}` });
      expect([slider.getAttribute("aria-valuetext"), slider.getAttribute("step")]).toEqual(["Live today", "10"]);
      const removedPanel = () => (within(section).getByText(gone).closest("[style]") as HTMLElement);
      expect(removedPanel().style.clipPath).toBe("inset(0 0 0 100%)");
      expect(within(removedPanel()).getByText(gone).closest('[aria-hidden="true"]')).toBeTruthy();
      expect(within(section).getByText("Drag to see removed")).toBeTruthy();
      fireEvent.change(slider, { target: { value: "40" } });
      expect([slider.getAttribute("aria-valuetext"), removedPanel().style.clipPath]).toEqual(["40% live today, 60% removed", "inset(0 0 0 40%)"]);
      fireEvent.click(within(section).getByRole("button", { name: "Preview removal" }));
      expect(slider.getAttribute("aria-valuetext")).toBe("Removed");
      fireEvent.click(within(section).getByRole("button", { name: "Show again" }));
      expect(slider.getAttribute("aria-valuetext")).toBe("Live today");
      expect(within(section).getByText("Mock-up · images from Google previews, may be unrelated")).toBeTruthy();
      expect(section.querySelector("img")).toBeNull();
      expect(within(section).queryAllByRole("button").map((b) => b.textContent)).toEqual(["Preview removal"]);
    });

    it("X mock shows two of the Creator's found photos, unblurred, from the thumb route", async () => {
      const section = await openAt(0.7, [pl("lk_0009", P), pl("lk_0001", null), pl("lk_0002", P), pl("lk_0003", P)]);
      expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a?preview=1", { accountId: "acc-b" });
      await waitFor(() => expect(section.querySelectorAll("img")).toHaveLength(2));
      const ids = [...section.querySelectorAll("[data-live-thumb]")].map((e) => e.getAttribute("data-live-thumb"));
      expect(ids.every((id) => ["lk_0009", "lk_0002", "lk_0003"].includes(id!))).toBe(true);
      for (const img of section.querySelectorAll("img")) {
        expect(img.className).not.toContain("blur");
        expect(img.getAttribute("src")).toMatch(/\/admin\/leaks\/watches\/acc-a\/leaks\/lk_000\d\/thumb\?account_id=acc-b$/);
      }
    });

    it("fapello mock lists the tracked handle and fills avatar + grid from found photos", async () => {
      const section = await openAt(0.1, ["lk_0011", "lk_0012", "lk_0013", "lk_0014", "lk_0015", "lk_0016"].map((id) => pl(id, P)));
      await waitFor(() => expect(section.querySelectorAll("img[src]")).toHaveLength(4));
      for (const img of section.querySelectorAll("img[src]")) fireEvent.load(img);
      await waitFor(() => expect(section.querySelectorAll("img[src]")).toHaveLength(5));
      expect(section.textContent).toContain("mia.vale, miavale");
      expect(section.textContent).toContain("6 Media");
    });

    it("Reddit mock with one photo uses it; with none keeps a gray box", async () => {
      const one = await openAt(0.9, [pl("lk_0002", P)]);
      await waitFor(() => expect(one.querySelectorAll("img")).toHaveLength(1));
      expect(one.textContent).toContain("r/miavale_leaks");
      cleanup();
      const none = await openAt(0.9, [pl("lk_0001", null)]);
      await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a?preview=1", { accountId: "acc-b" }));
      expect(none.querySelector("img")).toBeNull();
      expect(none.querySelector("[data-thumb=placeholder]")).toBeTruthy();
    });

    it("under SFW the photos are blurred", async () => {
      window.localStorage.setItem("chatterly:blur-mode", "constant");
      const section = await openAt(0.7, [pl("lk_0009", P), pl("lk_0002", P)]);
      await waitFor(() => expect(section.querySelectorAll("[data-live-thumb] img")).toHaveLength(2));
      expect([...section.querySelectorAll("img")].every((i) => i.className.includes("blur-md"))).toBe(true);
    });
  });

  it("Not now calls onNotNow, never onClose", async () => {
    const { dialog, onClose, onNotNow } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Not now" }));
    expect(onNotNow).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("plays the generic take with its own controls: no autoplay or loop, hidden captions track, every src same-origin, no iframe", async () => {
    const { dialog } = await open();
    const v = video()!;
    expect(v.hasAttribute("controls")).toBe(false);
    expect(v.hasAttribute("autoplay")).toBe(false);
    expect(v.hasAttribute("loop")).toBe(false);
    expect(v.getAttribute("preload")).toBe("metadata");
    expect(v.hasAttribute("playsinline")).toBe(true);
    const track = v.querySelector("track")!;
    expect(track.getAttribute("kind")).toBe("captions");
    expect(track.hasAttribute("default")).toBe(false);
    const bar = within(dialog.querySelector<HTMLElement>("[data-controls]")!);
    for (const name of ["Play", "Mute", "Seek", "Full screen"]) expect(bar.getByLabelText(name)).toBeTruthy();
    expect(dialog.querySelector("iframe")).toBeNull();
    const srcs = [v.getAttribute("src"), v.getAttribute("poster"), track.getAttribute("src")];
    expect(srcs).toEqual([
      "/admin/leaks/offer-video/video?account_id=acc-b",
      "/admin/leaks/offer-video/poster?account_id=acc-b",
      "/admin/leaks/offer-video/captions?account_id=acc-b",
    ]);
    for (const el of dialog.querySelectorAll("[src],[href],[poster]")) {
      for (const a of ["src", "poster"]) {
        const val = el.getAttribute(a);
        if (val) expect(val.startsWith("/admin/leaks/offer-video/")).toBe(true);
      }
    }
  });

  it("measures the stage when video arrives after the player mounts", async () => {
    const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    try {
      const props = { creatorId: "acc-a", scopeAccountId: null, scenes: READ.scenes, name: "Mia Vale", handle: "miavale", report: READ.report };
      const { container, rerender } = renderWithProviders(<Player {...props} video={null} />);
      const take = { ...READ.video!, duration_s: 56.94, cues: [{ t_s: 10, kind: "google" as const }, ...CUES.slice(1)] };
      rerender(<Player {...props} video={take} />);
      await seek(3);
      expect(container.querySelector("[data-intro]")).toBeTruthy();
    } finally {
      width.mockRestore();
    }
  });

  it("the intro shows this Creator's scan report from the offer read, then the take's word captions, no extra request", async () => {
    const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    try {
      const take = { ...READ, video: { ...READ.video!, duration_s: 56.94, cues: [{ t_s: 10, kind: "google" as const }, ...CUES.slice(1)] } };
      const { dialog } = await open(take);
      const calls = relayGet.mock.calls.length;
      expect(video()!.querySelector("track")).toBeNull();
      await seek(3);
      const intro = within(dialog.querySelector<HTMLElement>("[data-intro]")!);
      expect(intro.getByText("@miavale")).toBeTruthy();
      expect(dialog.querySelector("[data-found]")!.textContent).toBe("26 links found");
      expect(dialog.querySelectorAll("[data-row]")).toHaveLength(2);
      expect(intro.getByText("forum.example.test")).toBeTruthy();
      expect(intro.getByText("+ 24 more in the full report")).toBeTruthy();
      expect(dialog.querySelector("[data-tab=Sites]")!.textContent).toBe("Sites 2");
      expect(dialog.querySelector("[data-captions]")).toBeTruthy();
      await seek(12);
      expect(dialog.querySelector("[data-intro]")).toBeNull();
      expect(relayGet.mock.calls.length).toBe(calls);
    } finally {
      width.mockRestore();
    }
  });

  it("the scene layer is aria-hidden, over the video's right half, and a seek swaps the page's prefab", async () => {
    await open();
    const layer = overlay()!;
    const prefabs = () => [...overlay()!.querySelectorAll<HTMLElement>("[data-prefab]")].map((e) => e.dataset.prefab);
    const card = (id: string) => overlay()!.querySelector<HTMLElement>(`[data-prefab="${id}"]`)!;
    expect(layer.getAttribute("aria-hidden")).toBe("true");
    expect(layer.closest("[data-stage]")!.contains(video())).toBe(true);
    expect(layer.querySelector('[class*="left-1/2"]')).toBeTruthy();
    await seek(1);
    expect(prefabs()).toEqual(["for"]);
    expect(card("for").textContent).toBe("forMia Vale");
    await seek(4);
    expect(prefabs()).toEqual(["google"]);
    expect(within(overlay()!).getByText("Example")).toBeVisible();
    expect(card("google").textContent).toContain("Mia Vale nude leaks");
    expect(within(card("google")).getAllByText("example-leaks.test").length).toBeGreaterThan(0);
    expect(card("google").textContent).toContain("onlyfans.com › miavale");
    await seek(7, "timeUpdate");
    expect(prefabs()).toEqual(["google"]);
    await seek(10);
    expect(prefabs()).toEqual(["google-images"]);
    await seek(17);
    expect(prefabs()).toEqual(["mega"]);
    await seek(23);
    expect(prefabs()).toEqual(["reddit"]);
    expect(card("reddit").textContent).toContain("r/miavale_leaks");
    await seek(29);
    expect(prefabs()).toEqual(["x", "sites"]);
    await seek(32);
    expect(prefabs()).toEqual(["sites"]);
    expect(within(overlay()!).getByText("Example")).toBeVisible();
    await seek(39.8);
    expect(prefabs()).toEqual([]);
    await seek(READ.video!.duration_s);
    expect(prefabs()).toEqual(["cta-steps"]);
    expect(within(overlay()!).queryByText("Example")).toBeNull();
    expect(within(card("cta-steps")).getAllByText("@miavale").length).toBeGreaterThan(0);
    const found = card("cta-steps").querySelector("[data-found]")!;
    expect(found.textContent).toBe("26 links found");
    expect(found.closest<HTMLElement>(".vo-step")?.style.getPropertyValue("--so")).toBe("1");
    expect(card("cta-steps").querySelectorAll("[data-row]")).toHaveLength(2);
    expect(overlay()!.textContent?.replaceAll("@miavale", "").replace("@Instagram or X (optional)", "")).not.toMatch(/@[a-z0-9._-]+/i);
    expect(overlay()!.querySelector("a[href], [href^='mailto:' i], img, form, input")).toBeNull();
    await seek(3.5);
    expect(prefabs()).toEqual(["google"]);
    await seek(1);
    expect(prefabs()).toEqual(["for"]);
    expect(within(overlay()!).queryByText("Example")).toBeNull();
  });

  it("the scene layer never renders an <img>, also under SFW", async () => {
    window.localStorage.setItem("chatterly:blur-mode", "constant");
    const { dialog } = await open();
    await seek(10);
    expect(overlay()!.querySelector("[data-prefab=google-images]")).toBeTruthy();
    expect(dialog.querySelector("img")).toBeNull();
  });

  it("with reduced motion the scenes still follow the time", async () => {
    media = { "(prefers-reduced-motion: reduce)": true };
    await open();
    await seek(4);
    expect(overlay()!.querySelector("[data-prefab=google]")).toBeTruthy();
  });

  it("at phone width the layer stays over the video and the popup is the full-height sheet", async () => {
    media = { "(max-width: 639px)": true };
    const { dialog } = await open();
    const layer = overlay()!;
    expect(layer.closest("[data-stage]")!.contains(video())).toBe(true);
    expect(dialog.querySelectorAll("[data-overlay]")).toHaveLength(1);
    expect(dialog.className).toMatch(/max-sm:h-/);
    const body = screen.getByRole("region", { name: "Results" }).closest(".overflow-y-auto")!;
    expect(body).toBeTruthy();
    expect(body).not.toContainElement(within(dialog).getByRole("link", { name: LINK }));
    expect(body).not.toContainElement(within(dialog).getByRole("button", { name: "Not now" }));
  });

  it("with no cue table there is no overlay, only the results card", async () => {
    await open({ ...READ, video: { ...READ.video!, cues: null } });
    expect(video()).toBeTruthy();
    expect(overlay()).toBeNull();
    expect(screen.getByRole("region", { name: "Results" })).toBeTruthy();
  });

  it.each([
    ["no video", (async () => { await open({ ...READ, video: null }); })],
    ["a failed video", (async () => { await open(); await act(async () => { fireEvent.error(video()!); }); })],
    ["failed captions", (async () => {
      await open();
      await act(async () => { video()!.querySelector("track")!.dispatchEvent(new Event("error")); });
    })],
  ])("%s drops the player and keeps results and contact", async (_, run) => {
    await run();
    expect(video()).toBeNull();
    expect(overlay()).toBeNull();
    expect(screen.getByRole("region", { name: "Results" })).toBeTruthy();
    expect(screen.getByRole("link", { name: LINK })).toBeTruthy();
  });

  it("the poster is left to the video element, never fetched a second time", async () => {
    await open();
    expect(video()!.getAttribute("poster")).toBe("/admin/leaks/offer-video/poster?account_id=acc-b");
    expect(probes).toBe(0);
  });

  it("no poster on the service sets none", async () => {
    await open({ ...READ, video: { ...READ.video!, has_poster: false } });
    expect(video()!.hasAttribute("poster")).toBe(false);
  });

  it("a 404 read closes the popup", async () => {
    const { onClose } = await open(new RelayError(404, { detail: "Not Found" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it.each([502, 503])("a %s keeps the popup without a contact link", async (status) => {
    const { dialog, onClose } = await open(new RelayError(status, { detail: "x" }));
    expect(await within(dialog).findByRole("alert")).toBeTruthy();
    expect(within(dialog).queryByRole("link", { name: LINK })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });
});

function Harness() {
  const [on, setOn] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOn(true)}>Contact us to start removal</button>
      {on && <StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" previews={false} onClose={() => setOn(false)}
        onNotNow={() => setOn(false)} />}
    </>
  );
}

describe("popup focus", () => {
  it("traps focus inside, Escape closes, and focus returns to the CTA", async () => {
    relayGet.mockResolvedValue(READ);
    renderWithProviders(<Harness />);
    const cta = screen.getByRole("button", { name: "Contact us to start removal" });
    cta.focus();
    fireEvent.click(cta);
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("region", { name: "Results" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    const link = within(dialog).getByRole("link", { name: LINK });
    link.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(cta);
  });
});
