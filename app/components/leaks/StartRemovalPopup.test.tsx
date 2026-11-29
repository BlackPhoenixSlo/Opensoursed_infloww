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
    expect(dialog.querySelector("input[type=range], [role=slider]")).toBeNull();
    expect(dialog.textContent).not.toContain(BRAND);
  });

  it("with no counts in the live read the results lead with the offer line", async () => {
    const { dialog } = await open({ ...READ, counts: null });
    expect(within(within(dialog).getByRole("region", { name: "Results" })).getByText("1 leak came back in the last 30 days.")).toBeTruthy();
  });

  it("a preview Leak adds the Top Leak before and after slider beside the results, with no image request", async () => {
    const top = { leak_id: "lk_0001", leak_site: "fapdump.example", kind: "media", title: "Mia set", first_seen_at: "2026-11-20T00:00:00Z", pill: "live", preview: null };
    const { dialog } = await open({ ...READ, preview_leak: top });
    const section = within(dialog).getByRole("region", { name: "Top Leak, before and after" });
    const results = within(dialog).getByRole("region", { name: "Results" });
    expect(section.compareDocumentPosition(results) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(section.textContent).toContain("fapdump.example");
    const slider = within(section).getByRole("slider", { name: "Before and after: fapdump.example" });
    expect([slider.getAttribute("aria-valuetext"), slider.getAttribute("step")]).toEqual(["Live today", "10"]);
    const removedPanel = () => (within(section).getByText("No longer available").closest("[style]") as HTMLElement).style.clipPath;
    expect(removedPanel()).toBe("inset(0 0 0 100%)");
    expect(within(section).getByText("Drag to see removed")).toBeTruthy();
    fireEvent.change(slider, { target: { value: "40" } });
    expect([slider.getAttribute("aria-valuetext"), removedPanel()]).toEqual(["40% live today, 60% removed", "inset(0 0 0 40%)"]);
    fireEvent.click(within(section).getByRole("button", { name: "Preview removal" }));
    expect(slider.getAttribute("aria-valuetext")).toBe("Removed");
    expect(within(section).queryByText("Drag to see removed")).toBeNull();
    fireEvent.click(within(section).getByRole("button", { name: "Show again" }));
    expect(slider.getAttribute("aria-valuetext")).toBe("Live today");
    fireEvent.click(within(section).getByRole("button", { name: "Preview removal" }));
    expect(within(section).getByRole("button", { name: "Show again" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(section).getByText("Drag to compare: live today, then removed")).toBeTruthy();
    expect(section.querySelector("img")).toBeNull();
  });

  describe("with previews on", () => {
    const top = { leak_id: "lk_0001", leak_site: "fapdump.example", kind: "media", title: "Mia set", first_seen_at: "2026-11-20T00:00:00Z", pill: "live" };
    const base = golden("creator_leaks").leaks[0];
    const pl = (id: string, site: string, preview: Leak["preview"], pill: Leak["pill"] = "live"): Leak =>
      ({ ...base, leak_id: id, leak_site: site, title: `Mia ${id}`, pill, preview, events: [] });
    const P = { vertical: "images" as const, seen_at: "2026-11-25T00:00:00Z" };
    const openWith = async (leaks: Leak[]) => {
      relayGet.mockImplementation((path: string) => Promise.resolve(path.endsWith("/offer") ? { ...READ, preview_leak: top }
        : { leaks, next_cursor: null, stale: false }));
      renderWithProviders(<StartRemovalPopup creatorId="acc-a" scopeAccountId="acc-b" name="Mia Vale" offer={OFFER} previews
        onClose={vi.fn()} onNotNow={vi.fn()} />);
      const dialog = await screen.findByRole("dialog", { name: "Start removal for Mia Vale" });
      return within(dialog).findByRole("region", { name: "Top Leak, before and after" });
    };

    it("reads the Creator's Google previews and shows two real leak photos side by side", async () => {
      const section = await openWith([pl("lk_0009", "mia-pics.example", P), pl("lk_0001", "fapdump.example", null), pl("lk_0002", "leakhub.example", P)]);
      expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a?preview=1", { accountId: "acc-b" });
      await waitFor(() => expect(section.querySelectorAll("img")).toHaveLength(2));
      expect([...section.querySelectorAll("[data-live-thumb]")].map((e) => e.getAttribute("data-live-thumb"))).toEqual(["lk_0009", "lk_0002"]);
      expect(section.querySelector("img")!.getAttribute("src")).toContain("/admin/leaks/watches/acc-a/leaks/lk_0009/thumb?account_id=acc-b");
      expect(within(section).getByRole("slider", { name: "Before and after: mia-pics.example" })).toBeTruthy();
    });

    it("one preview fills the slide alone", async () => {
      const section = await openWith([pl("lk_0002", "leakhub.example", P)]);
      await waitFor(() => expect(section.querySelectorAll("img")).toHaveLength(1));
      expect(section.querySelectorAll("[data-live-thumb]")).toHaveLength(1);
    });

    it("no previews keeps the placeholder on the offer's top Leak", async () => {
      const section = await openWith([pl("lk_0001", "fapdump.example", null)]);
      await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/leaks/watches/acc-a?preview=1", { accountId: "acc-b" }));
      expect(section.querySelector("img")).toBeNull();
      expect(section.querySelector("[data-thumb=placeholder]")).toBeTruthy();
      expect(within(section).getByRole("slider", { name: "Before and after: fapdump.example" })).toBeTruthy();
    });

    it("under SFW the photos stay placeholders", async () => {
      window.localStorage.setItem("chatterly:blur-mode", "constant");
      const section = await openWith([pl("lk_0009", "mia-pics.example", P), pl("lk_0002", "leakhub.example", P)]);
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

  it("plays the generic take natively: no autoplay or loop, captions on, every src same-origin, no iframe", async () => {
    const { dialog } = await open();
    const v = video()!;
    expect(v.hasAttribute("controls")).toBe(true);
    expect(v.hasAttribute("autoplay")).toBe(false);
    expect(v.hasAttribute("loop")).toBe(false);
    expect(v.getAttribute("preload")).toBe("metadata");
    expect(v.hasAttribute("playsinline")).toBe(true);
    const track = v.querySelector("track")!;
    expect(track.getAttribute("kind")).toBe("captions");
    expect(track.hasAttribute("default")).toBe(true);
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
