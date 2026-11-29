import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/relay")>();
  return { ...real, relay: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

import { StartRemovalPopup, type OfferRead } from "@/components/leaks/StartRemovalPopup";
import type { RemovalOffer } from "@/components/leaks/removalOffer";
import type { Leak } from "@/components/leaks/leakView";
import { golden } from "@/app/creators/leaks/leakPageHarness";
import { relay, RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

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
    links: 26, images: 1, sites: 2,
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

const LINK = "Message the Removal team";

const open = async (read: OfferRead | Error = READ, onClose = vi.fn(), onNotNow = vi.fn()) => {
  if (read instanceof Error) relayGet.mockRejectedValue(read);
  else relayGet.mockResolvedValue(read);
  renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" offer={OFFER}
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
      renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" offer={OFFER} previews={leaks !== null}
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
      expect(removedPanel().getAttribute("aria-hidden")).toBe("true");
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

    it("under SFW the photos stay gray boxes", async () => {
      window.localStorage.setItem("chatterly:blur-mode", "constant");
      const section = await openAt(0.7, [pl("lk_0009", P), pl("lk_0002", P)]);
      await waitFor(() => expect(section.querySelectorAll("[data-live-thumb]")).toHaveLength(2));
      expect(section.querySelector("img")).toBeNull();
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

  it("the overlay is aria-hidden, over the video, and a seek moves the active scene", async () => {
    await open();
    const layer = overlay()!;
    expect(layer.getAttribute("aria-hidden")).toBe("true");
    expect(layer.dataset.layout).toBe("over");
    expect(layer.parentElement!.contains(video())).toBe(true);
    expect(layer.dataset.scene).toBe("none");
    await seek(4);
    expect(overlay()!.dataset.scene).toBe("google");
    expect(within(overlay()!).getByText("miavale onlyfans leak")).toBeTruthy();
    expect(within(overlay()!).queryByText("Preview · not removed")).toBeNull();
    await seek(7, "timeUpdate");
    expect(within(overlay()!).getAllByText("No longer available")).toHaveLength(2);
    expect(within(overlay()!).getByText("Preview · not removed")).toBeTruthy();
    await seek(17);
    expect(overlay()!.dataset.scene).toBe("mega");
    expect(within(overlay()!).getByText("None found here")).toBeTruthy();
    await seek(41);
    expect(overlay()!.dataset.scene).toBe("end");
    expect(within(overlay()!).getByText("1 leak came back in the last 30 days.")).toBeTruthy();
    await seek(3);
    expect(overlay()!.dataset.scene).toBe("google");
  });

  it("the images scene shows site and title cards and no <img> under SFW", async () => {
    window.localStorage.setItem("chatterly:blur-mode", "constant");
    const { dialog } = await open();
    await seek(10);
    expect(overlay()!.dataset.scene).toBe("google_images");
    expect(within(overlay()!).getByText("mia vale images")).toBeTruthy();
    expect(within(overlay()!).getByText("example-leaks.test")).toBeTruthy();
    expect(dialog.querySelector("img")).toBeNull();
  });

  it("swaps scenes with a fade only when motion is allowed", async () => {
    await open();
    await seek(4);
    expect(overlay()!.firstElementChild!.className).toMatch(/animate-/);
    cleanup();
    media = { "(prefers-reduced-motion: reduce)": true };
    await open();
    await seek(4);
    expect(overlay()!.firstElementChild!.className).not.toMatch(/animate-/);
  });

  it("at phone width the layer sits below the video and the popup is the full-height sheet", async () => {
    media = { "(max-width: 639px)": true };
    const { dialog } = await open();
    const layer = overlay()!;
    expect(layer.dataset.layout).toBe("below");
    expect(layer.parentElement!.contains(video())).toBe(true);
    expect(video()!.parentElement!.contains(layer)).toBe(false);
    expect(video()!.compareDocumentPosition(layer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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

  it.each([502, 503])("a %s keeps the popup with the contact from the card", async (status) => {
    const { dialog, onClose } = await open(new RelayError(status, { detail: "x" }));
    expect(await within(dialog).findByRole("alert")).toBeTruthy();
    expect(within(dialog).getByRole("link", { name: LINK }).getAttribute("href")).toBe(CONTACT);
    expect(onClose).not.toHaveBeenCalled();
  });
});

function Harness() {
  const [on, setOn] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOn(true)}>Contact us to start removal</button>
      {on && <StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" offer={OFFER} onClose={() => setOn(false)}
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
