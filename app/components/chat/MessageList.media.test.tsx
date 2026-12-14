import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { vaultHistoryKey } from "@/hooks/useFanVaultHistory";
import { MessageList } from "@/components/chat/MessageList";
import type { OFMedia } from "@/lib/relay";
import { resetImgBlobs } from "@/lib/imgBlobs";
import { relayGet, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { baseProps, msg } from "./messageListTestHarness";

const POSTER = "https://cdn/clip-poster.jpg";
const CLIP = "https://cdn/clip.mp4";

const video = (over: Partial<OFMedia> = {}): OFMedia => ({
  id: 501,
  type: "video",
  duration: 65,
  files: { full: { url: CLIP }, source: { url: CLIP }, preview: { url: POSTER } },
  ...over,
});
const photo = (id: number): OFMedia => ({
  id,
  type: "photo",
  files: { thumb: { url: `https://cdn/p${id}.jpg` }, source: { url: `https://cdn/p${id}-full.jpg` } },
});

const incoming = (media: OFMedia[]) => [msg({ id: 1, fromUser: { id: 42 }, media })];

const fetchSpy = vi.fn((..._args: unknown[]) => new Promise<Response>(() => {}));
const pauseSpy = vi.fn();

beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal("IntersectionObserver", class {
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords(): unknown[] { return []; }
  });
  vi.stubGlobal("fetch", fetchSpy);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(pauseSpy);
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
  resetImgBlobs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  fetchSpy.mockClear();
  pauseSpy.mockClear();
  resetComposerHarness();
});

async function openViewer(container: HTMLElement) {
  fireEvent.click(container.querySelector("a[href]")!);
  return await waitFor(() => {
    const dialog = document.body.querySelector("[role='dialog']") as HTMLElement | null;
    if (!dialog) throw new Error("viewer not open");
    return dialog;
  });
}

describe("MessageList video tiles", () => {
  it("a video tile shows a play glyph and its duration, '1:05' for 65 seconds", () => {
    const { getByRole, getByText } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video()])} ownerUserId={555} />,
    );
    expect(getByRole("img", { name: "Video" })).toBeTruthy();
    expect(getByText("1:05")).toBeTruthy();
  });

  it("a video over an hour reads h:mm:ss", () => {
    const { getByText } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video({ duration: 3725 })])} ownerUserId={555} />,
    );
    expect(getByText("1:02:05")).toBeTruthy();
  });

  it("reads the duration from files.full when OF puts it there (service/messages.py:186-190)", () => {
    const { getByText } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555} messages={incoming([video({
        duration: undefined,
        files: { full: { url: CLIP, duration: 65 }, preview: { url: POSTER } },
      })])} />,
    );
    expect(getByText("1:05")).toBeTruthy();
  });

  it("a video tile loads its poster frame, never the clip", () => {
    renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video()])} ownerUserId={555} />,
    );
    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls).toHaveLength(1);
    expect(urls[0]).toContain(encodeURIComponent(POSTER));
    expect(urls[0]).not.toContain("mp4");
  });

  it("an image tile shows no play glyph", () => {
    const { queryByRole } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([photo(601)])} ownerUserId={555} />,
    );
    expect(queryByRole("img", { name: "Video" })).toBeNull();
  });

  it("our PPV text takes the PPV palette colour, never fixed white; our unpriced text stays white on blue", () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={[msg({ id: 2, fromUser: { id: 555 }, text: "unlock me", price: 35, media: [video()] }),
                              msg({ id: 3, fromUser: { id: 555 }, text: "hey" })]} />,
    );
    const ppv = container.querySelector('[data-msg-id="2"]')!;
    expect(ppv).toHaveClass("bg-[var(--inf-ppv,var(--color-accent))]", "text-[var(--inf-ppv-text,#ffffff)]");
    expect(ppv).not.toHaveClass("text-white");
    expect(container.querySelector('[data-msg-id="3"]')).toHaveClass("bg-accent", "text-white");
  });

  it("our PPV video keeps its price badge beside the duration", () => {
    const { getByText, getByTitle } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={[msg({ id: 2, fromUser: { id: 555 }, price: 35, media: [video()] })]} />,
    );
    expect(getByTitle("PPV-locked — fan hasn't unlocked this tile").textContent).toBe("$35");
    expect(getByText("1:05")).toBeTruthy();
  });
});

describe("MessageList audio", () => {
  const MP3 = "https://cdn/voice.mp3";

  it("uses the full voice source and hides locked audio when paging the lightbox", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555} messages={incoming([
        photo(601),
        { id: 702, type: "audio", files: { full: { url: MP3 } } },
        { id: 703, type: "audio", canView: false, files: { source: { url: MP3 } } },
      ])} />,
    );
    const dialog = await openViewer(container);
    const next = dialog.querySelector("[aria-label='Next image']")!;
    fireEvent.click(next);
    expect(dialog.querySelector("audio")?.getAttribute("src")).toContain(encodeURIComponent(MP3));
    fireEvent.click(next);
    expect(dialog.querySelector("audio")).toBeNull();
    expect(dialog.textContent).toContain("Locked media");
  });
  const audio = (over: Partial<OFMedia> = {}): OFMedia => ({
    id: 701, type: "audio", duration: 7, files: { full: { url: MP3 }, source: { url: MP3 } }, ...over,
  });

  it.each([
    ["inbound", incoming([audio()])],
    ["outbound", [msg({ id: 3, fromUser: { id: 555 }, media: [audio()] })]],
    ["mixed with a photo", incoming([photo(602), audio()])],
  ])("%s voice renders a playable proxied player, never an image", (_label, messages) => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={messages} ownerUserId={555} />,
    );
    const el = container.querySelector("audio")!;
    expect(el).toBeTruthy();
    expect(el.hasAttribute("controls")).toBe(true);
    expect(el.getAttribute("src")).toContain(encodeURIComponent(MP3));
    expect([...container.querySelectorAll("img")].some((i) => (i.getAttribute("src") ?? "").includes("mp3"))).toBe(false);
  });

  it.each([
    [7, "0:07"],
    [125, "2:05"],
    [undefined, null],
  ])("voice length %s shows %s from OF's duration before any play", (duration, want) => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([audio({ duration })])} ownerUserId={555} />,
    );
    expect(container.querySelector('[data-testid="voice-duration"]')?.textContent ?? null).toBe(want);
  });

  it("a locked inbound PPV voice shows the lock, no player", () => {
    const { container, getByText } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={[msg({ id: 4, fromUser: { id: 42 }, price: 5, media: [audio({ canView: false })] })]} />,
    );
    expect(container.querySelector("audio")).toBeNull();
    expect(getByText("🔒")).toBeTruthy();
  });

  it.each<[string, Partial<OFMedia>, number, boolean]>([
    ["fresh not-ready", { isReady: false, files: { full: { url: null as unknown as string } } }, 5_000, true],
    ["errored", { hasError: true, files: null }, 5_000, false],
    ["url-less and >10 min old", { files: null }, 11 * 60_000, false],
    ["not-ready past the retry ladder", { isReady: false, files: null }, 3 * 60_000, false],
  ])("url-less voice %s", (_label, over, age, processing) => {
    const createdAt = new Date(Date.now() - age).toISOString();
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={[msg({ id: 6, fromUser: { id: 555 }, createdAt, media: [audio(over)] })]} />,
    );
    const tile = container.querySelector('[data-testid="message-audio"]')!;
    expect(tile.querySelector("audio")).toBeNull();
    expect(!!tile.querySelector('[data-testid="voice-processing"]')).toBe(processing);
    expect(tile.textContent).toContain(processing ? "processing…" : "audio");
  });

  it("a mounted fresh voice drops processing… once the retry ladder ends", () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    try {
      const createdAt = new Date(Date.now() - 5_000).toISOString();
      const { container } = renderWithProviders(
        <MessageList {...baseProps} ownerUserId={555}
                     messages={[msg({ id: 7, fromUser: { id: 555 }, createdAt, media: [audio({ isReady: false, files: null })] })]} />,
      );
      const tile = () => container.querySelector('[data-testid="message-audio"]')!;
      expect(tile().textContent).toContain("processing…");
      act(() => { vi.advanceTimersByTime(130_000); });
      expect(tile().textContent).toContain("audio");
      expect(tile().textContent).not.toContain("processing…");
    } finally {
      vi.useRealTimers();
    }
  });

  it("our PPV voice keeps its price badge", () => {
    const { container, getByTitle } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={[msg({ id: 5, fromUser: { id: 555 }, price: 5, media: [audio()] })]} />,
    );
    expect(container.querySelector("audio")).toBeTruthy();
    expect(getByTitle("PPV-locked — fan hasn't unlocked this tile").textContent).toBe("$5");
  });
});

describe("MessageList viewer on a video", () => {
  it("renders a video element with controls, the poster and the proxied clip, not autoplaying", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video()])} ownerUserId={555} />,
    );
    const dialog = await openViewer(container);
    const el = dialog.querySelector("video")!;
    expect(el).toBeTruthy();
    expect(el.controls).toBe(true);
    expect(el.hasAttribute("playsinline")).toBe(true);
    expect(el.autoplay).toBe(false);
    expect(el.getAttribute("poster")).toContain(encodeURIComponent(POSTER));
    expect(el.getAttribute("src")).toContain(encodeURIComponent(CLIP));
    expect(dialog.querySelector("img")).toBeNull();
  });

  it("plays OF's 240p rendition by default; the quality button swaps to the original and keeps the playhead", async () => {
    const LOW = "https://cdn/clip-240.mp4";
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={incoming([video({ videoSources: { "240": LOW, "720": "https://cdn/clip-720.mp4" } })])} />,
    );
    const dialog = await openViewer(container);
    const el = dialog.querySelector("video")!;
    expect(el.getAttribute("src")).toContain(encodeURIComponent(LOW));
    const btn = dialog.querySelector<HTMLButtonElement>("[data-testid=video-quality]")!;
    expect(btn.textContent).toBe("240p");
    Object.defineProperty(el, "currentTime", { value: 12, writable: true, configurable: true });
    fireEvent.click(btn);
    expect(dialog.querySelector("video")).toBe(el);
    expect(el.getAttribute("src")).toContain(encodeURIComponent(CLIP));
    expect(btn.textContent).toBe("HD");
    expect(window.localStorage.getItem("chatterly:video-quality")).toBe("hd");
    el.currentTime = 0;
    fireEvent(el, new Event("loadedmetadata"));
    expect(el.currentTime).toBe(12);
  });

  it("no quality button when OF ships a single rendition", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video()])} ownerUserId={555} />,
    );
    expect((await openViewer(container)).querySelector("[data-testid=video-quality]")).toBeNull();
  });

  it("on an image renders an img and no video", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([photo(601)])} ownerUserId={555} />,
    );
    const dialog = await openViewer(container);
    expect(dialog.querySelector("img")).toBeTruthy();
    expect(dialog.querySelector("video")).toBeNull();
  });

  it("paging away from a video pauses it", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video(), photo(601)])} ownerUserId={555} />,
    );
    const dialog = await openViewer(container);
    expect(pauseSpy).not.toHaveBeenCalled();
    fireEvent.click(dialog.querySelector("[aria-label='Next image']")!);
    expect(pauseSpy).toHaveBeenCalled();
    expect(dialog.querySelector("video")).toBeNull();
  });

  it("arrow keys on the focused video seek it and do not page", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video(), photo(601)])} ownerUserId={555} />,
    );
    const dialog = await openViewer(container);
    const el = dialog.querySelector("video")!;
    fireEvent.keyDown(el, { key: "ArrowRight" });
    fireEvent.keyDown(el, { key: "ArrowLeft" });
    expect(dialog.querySelector("video")).toBe(el);
    expect(dialog.textContent).toContain("1 / 2");
  });

  it("a playable video with no still opens from a clickable tile showing the play glyph", async () => {
    const { container, getByRole } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={incoming([video({ files: { full: { url: CLIP } } })])} />,
    );
    expect(getByRole("img", { name: "Video" })).toBeTruthy();
    expect(container.querySelector("a[href]")).toBeTruthy();
    const dialog = await openViewer(container);
    expect(dialog.querySelector("video")?.getAttribute("src")).toContain(encodeURIComponent(CLIP));
    expect(dialog.querySelector("video")?.hasAttribute("poster")).toBe(false);
  });

  it("with no playable clip shows the poster and 'Video not available', not 'loading…'", async () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={incoming([video({ files: { preview: { url: POSTER } } })])} />,
    );
    const dialog = await openViewer(container);
    expect(dialog.textContent).toContain("Video not available");
    expect(dialog.textContent).not.toContain("loading");
    expect(dialog.querySelector("video")).toBeNull();
    expect(dialog.querySelector("img")?.getAttribute("src")).toContain(encodeURIComponent(POSTER));
  });
});

describe("MessageList media count", () => {
  it("a bubble with 2 photos and 1 video reads '2 photos · 1 video'", () => {
    const { getByText } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555}
                   messages={incoming([photo(601), video(), photo(602)])} />,
    );
    expect(getByText("2 photos · 1 video")).toBeTruthy();
  });

  it("a single item shows no count", () => {
    const { container } = renderWithProviders(
      <MessageList {...baseProps} messages={incoming([video()])} ownerUserId={555} />,
    );
    expect(container.textContent).not.toMatch(/\d+ (photo|video)/);
  });
});

describe("MessageList fan-history crash guard", () => {
  it("a fan-history response without by_media still renders the thread and the strip", async () => {
    routeRelay("/admin/vault/fan-history", () => ({}));
    const { container, getByText } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555} fanId={42}
                   messages={[msg({ id: 3, text: "for you", fromUser: { id: 555 }, media: [photo(601)] })]} />,
    );
    await waitFor(() =>
      expect(relayGet.mock.calls.some((c) => String(c[0]).includes("/admin/vault/fan-history"))).toBe(true));
    await new Promise((r) => setTimeout(r, 0));
    expect(getByText("for you")).toBeTruthy();
    expect(container.querySelector("a[href]")).toBeTruthy();
  });
});

describe("MessageList BOUGHT chip on a tile we sent", () => {
  it.each([
    ["unpaid PPV, vault says the item was bought elsewhere", { price: 12, isPaid: false }, false],
    ["ledger isPaid alone is no BOUGHT, vault silent", { price: 12, isPaid: true }, false],
    ["opened PPV", { price: 12, isOpened: true }, true],
    ["free send, vault says bought", {}, true],
  ] as [string, { price?: number; isPaid?: boolean; isOpened?: boolean }, boolean][])("%s", async (_k, over, bought) => {
    routeRelay("/admin/vault/fan-history", () => ({ by_media: over.isPaid ? {} : { "601": { was_purchased: true } } }));
    const { container } = renderWithProviders(
      <MessageList {...baseProps} ownerUserId={555} fanId={42}
                   messages={[msg({ id: 4, text: "set", fromUser: { id: 555 }, media: [photo(601)], ...over })]} />,
    );
    await waitFor(() =>
      expect(relayGet.mock.calls.some((c) => String(c[0]).includes("/admin/vault/fan-history"))).toBe(true));
    await new Promise((r) => setTimeout(r, 0));
    await waitFor(() => expect(container.textContent!.includes("BOUGHT")).toBe(bought));
    if (over.price) expect(container.textContent).toContain(over.isOpened || over.isPaid ? "$12 · paid" : "$12 · not paid");
  });
});

describe("MessageList fan-vault history query", () => {
  it("20 outgoing media bubbles share one fan-vault observer", () => {
    const client = makeTestQueryClient();
    const out = Array.from({ length: 20 }, (_, i) => msg({ id: i + 1, fromUser: { id: 555 }, media: [photo(700 + i)] }));
    renderWithProviders(<MessageList {...baseProps} messages={out} ownerUserId={555} fanId={9} />, client);
    const q = client.getQueryCache().find({ queryKey: vaultHistoryKey(baseProps.accountId, 9), exact: true });
    expect(q?.getObserversCount()).toBe(1);
  });
});
