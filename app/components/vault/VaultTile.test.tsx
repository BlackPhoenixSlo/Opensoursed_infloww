import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import VaultTile from "@/components/vault/VaultTile";
import type { ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import type { VaultMediaStat } from "@/hooks/useVaultMediaStats";
import { thumbWidth, vaultTileThumb, withThumbParams } from "@/lib/mediaUrl";
import type { VaultMedia } from "@/lib/relay";

const ACCT = "8000149";
const OF_URL = "https://cdn2.onlyfans.com/files/2021_11_22/0g/0gw/0gwnzeh3cf8dgfj70262";
const CACHED = `/admin/vault-ai/thumb?account_id=${ACCT}&media_id=2281172673`;

function tile(type: string, files: VaultMedia["files"], thumb?: string): VaultMedia {
  return { id: 2281172673, type, files, _thumb: thumb };
}

const AUDIO_FILES = { full: { url: OF_URL } };
const PICTURE_FILES = {
  thumb: { url: `${OF_URL}_thumb` },
  preview: { url: `${OF_URL}_preview` },
  full: { url: OF_URL },
};

const THUMBS: ThumbRetry = { tile: (m) => ({ src: vaultTileThumb(m, ACCT), onError: () => {} }), refreshed: () => {} };
const mount = (m: VaultMedia) => render(<VaultTile media={m} accountId={ACCT} thumbs={THUMBS} />);

afterEach(cleanup);

describe("VaultTile", () => {
  it("an audio row issues no image request at all", () => {
    const { container } = mount(tile("audio", AUDIO_FILES));

    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(container.innerHTML).not.toContain("/admin/vault-ai/thumb");
    expect(container.innerHTML).not.toContain("/img?");
    expect(screen.getByText("audio")).toBeInTheDocument();
  });

  it("never falls back to files.full — the audio file itself", () => {
    const { container } = mount(tile("photo", { full: { url: OF_URL } }));

    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(container.innerHTML).not.toContain("/img?");
  });

  it("a photo renders the relay's cached thumb right-sized for the tile", () => {
    const { container } = mount(tile("photo", PICTURE_FILES, CACHED));

    const imgs = container.querySelectorAll("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0].getAttribute("src")).toBe(withThumbParams(CACHED, thumbWidth(180), "cover"));
  });

  it("a video renders the relay's cached thumb right-sized for the tile", () => {
    const { container } = mount(tile("video", PICTURE_FILES, CACHED));

    const imgs = container.querySelectorAll("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0].getAttribute("src")).toBe(withThumbParams(CACHED, thumbWidth(180), "cover"));
  });

  it("a photo on the live path still proxies the OF url", () => {
    const { container } = mount(tile("photo", PICTURE_FILES));

    const imgs = container.querySelectorAll("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0].getAttribute("src")).toContain("/img?");
  });

  it("shares one window listener pair across tiles and skips unchanged tiles on re-render", () => {
    const addSpy = vi.spyOn(window, "addEventListener");
    const tileSpy = vi.fn((m: VaultMedia) => ({ src: vaultTileThumb(m, ACCT), onError: () => {} }));
    const trackedThumbs: ThumbRetry = { tile: tileSpy, refreshed: () => {} };
    const items = Array.from({ length: 10 }, (_, i) => ({ ...tile("photo", PICTURE_FILES, CACHED), id: 100 + i }));
    const onClick = vi.fn();
    const { rerender } = render(
      <>
        {items.map((m) => (
          <VaultTile key={m.id} media={m} accountId={ACCT} selected={false} onClick={onClick} thumbs={trackedThumbs} />
        ))}
      </>,
    );
    const captionCalls = addSpy.mock.calls.filter(([ev]) => ev === "chatterly-vault-caption-change" || ev === "storage");
    expect(captionCalls.length).toBeLessThanOrEqual(2);

    tileSpy.mockClear();
    rerender(
      <>
        {items.map((m, i) => (
          <VaultTile key={m.id} media={m} accountId={ACCT} selected={i === 0} onClick={onClick} thumbs={trackedThumbs} />
        ))}
      </>,
    );
    expect(tileSpy).toHaveBeenCalledTimes(1);
    expect(tileSpy).toHaveBeenCalledWith(items[0]);
    addSpy.mockRestore();
  });

  it("renders a hover scrim and a top-right selection checkbox that stops propagation without opening preview", () => {
    const onClick = vi.fn();
    const onCheck = vi.fn();
    const media = tile("photo", PICTURE_FILES, CACHED);
    const { container, rerender } = render(
      <VaultTile media={media} accountId={ACCT} onClick={onClick} onCheck={onCheck} checked={false} selectMode={false} thumbs={THUMBS} />,
    );

    expect(container.querySelector(".bg-black\\/35")).toBeInTheDocument();
    const cb = screen.getByRole("checkbox", { name: `Select media #${media.id}` });
    expect(cb).toHaveAttribute("aria-checked", "false");
    expect(cb.className).toContain("opacity-0");
    expect(cb.className).toContain("md:group-hover/tile:opacity-100");
    expect(cb.className).toContain("pointer-events-none");
    expect(cb.className).toContain("md:group-hover/tile:pointer-events-auto");

    fireEvent.click(cb);
    expect(onCheck).toHaveBeenCalledTimes(1);
    expect(onCheck).toHaveBeenCalledWith(media);
    expect(onClick).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTitle(new RegExp(`^#${media.id} · photo`)));
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(
      <VaultTile media={media} accountId={ACCT} onClick={onClick} onCheck={onCheck} checked selectMode={false} thumbs={THUMBS} />,
    );
    const checkedCb = screen.getByRole("checkbox", { name: `Deselect media #${media.id}` });
    expect(checkedCb).toHaveAttribute("aria-checked", "true");
    expect(checkedCb.className).toContain("opacity-100");
    expect(checkedCb.className).not.toContain("pointer-events-none");
  });
});

describe("VaultTile hover preview", () => {
  const MP4 = "https://cdn.example/v-240.mp4";
  const VIDEO: VaultMedia = { id: 7, type: "video", duration: 34, files: { full: { url: MP4 } }, _thumb: CACHED };

  const fetchMock = vi.fn((..._args: unknown[]) => Promise.resolve(new Response(null)));
  const cancelSids = () =>
    fetchMock.mock.calls
      .map(([u]) => new URL(String(u), "http://x"))
      .filter((u) => u.pathname === "/img/scrub/cancel")
      .map((u) => u.searchParams.get("sid"));
  const frames = () => document.querySelectorAll<HTMLImageElement>('img[src^="/img/scrub?"]');
  const sidsOf = () => new Set([...frames()].map((f) => new URL(f.src, "http://x").searchParams.get("sid")));
  const tileEl = () => screen.getByTitle(/^#7 · video/);

  function hover(accountId: string | null = ACCT, pointerType = "mouse") {
    const view = render(<VaultTile media={VIDEO} accountId={accountId} thumbs={THUMBS} />);
    fireEvent.pointerEnter(tileEl(), { pointerType });
    act(() => { vi.advanceTimersByTime(400); });
    return view;
  }

  beforeEach(() => {
    fetchMock.mockClear();
    vi.stubGlobal("fetch", fetchMock);
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("a mouse dwell mounts the storyboard under one session", () => {
    hover();
    expect(frames()).toHaveLength(12);
    const sids = sidsOf();
    expect(sids.size).toBe(1);
    expect([...sids][0]).toBeTruthy();
  });

  it("no frames before the dwell", () => {
    render(<VaultTile media={VIDEO} accountId={ACCT} thumbs={THUMBS} />);
    fireEvent.pointerEnter(tileEl(), { pointerType: "mouse" });
    act(() => { vi.advanceTimersByTime(399); });
    expect(frames()).toHaveLength(0);
  });

  it("leave unmounts the frames and posts exactly one cancel for that session", () => {
    hover();
    const [sid] = sidsOf();
    fireEvent.pointerLeave(tileEl(), { pointerType: "mouse" });
    expect(frames()).toHaveLength(0);
    expect(cancelSids()).toEqual([sid]);
  });

  it("unmount mid-hover posts exactly one cancel for that session", () => {
    const { unmount } = hover();
    const [sid] = sidsOf();
    unmount();
    expect(cancelSids()).toEqual([sid]);
  });

  it("no account: no session (no slideshow timers), no storyboard, no fetch", () => {
    const { unmount } = hover(null);
    expect(vi.getTimerCount()).toBe(0);
    expect(frames()).toHaveLength(0);
    unmount();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["touch", "pen"])("a %s pointer starts nothing", (pointerType) => {
    const { unmount } = hover(ACCT, pointerType);
    expect(frames()).toHaveLength(0);
    unmount();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("VaultTile media stats strip", () => {
  const STAT: VaultMediaStat = {
    sent: 12,
    priced: 11,
    unlocks: 5,
    unlock_rate: 0.454,
    last_sent_at: "2026-12-01T00:00:00Z",
  };

  it("renders Sent and rounded unlock % when stats.sent > 0", () => {
    render(<VaultTile media={tile("photo", PICTURE_FILES, CACHED)} accountId={ACCT} thumbs={THUMBS} stats={STAT} />);
    const strip = screen.getByTestId("vault-tile-stats");
    expect(strip).toHaveTextContent("Sent 12");
    expect(strip).toHaveTextContent("45%");
  });

  it("renders only Sent when unlock_rate is null", () => {
    render(
      <VaultTile
        media={tile("photo", PICTURE_FILES, CACHED)}
        accountId={ACCT}
        thumbs={THUMBS}
        stats={{ ...STAT, sent: 4, priced: 0, unlocks: 0, unlock_rate: null }}
      />,
    );
    const strip = screen.getByTestId("vault-tile-stats");
    expect(strip).toHaveTextContent("Sent 4");
    expect(strip.textContent).not.toContain("%");
  });

  it("omits the strip when stats is absent or sent is 0", () => {
    const { rerender } = render(<VaultTile media={tile("photo", PICTURE_FILES, CACHED)} accountId={ACCT} thumbs={THUMBS} />);
    expect(screen.queryByTestId("vault-tile-stats")).toBeNull();
    rerender(
      <VaultTile
        media={tile("photo", PICTURE_FILES, CACHED)}
        accountId={ACCT}
        thumbs={THUMBS}
        stats={{ sent: 0, priced: 0, unlocks: 0, unlock_rate: null, last_sent_at: null }}
      />,
    );
    expect(screen.queryByTestId("vault-tile-stats")).toBeNull();
  });

  it("preserves video duration, DRM, GIF, and select overlays alongside the stats strip", () => {
    const drmVideo: VaultMedia = {
      id: 99,
      type: "video",
      duration: 34,
      files: {
        drm: { manifest: { hls: "https://cdn.example/m.m3u8" } },
        thumb: { url: `${OF_URL}_thumb` },
      },
      _thumb: CACHED,
    };
    const { rerender } = render(
      <VaultTile
        media={drmVideo}
        accountId={ACCT}
        thumbs={THUMBS}
        stats={STAT}
        selectMode
        checked
        onPlay={() => {}}
      />,
    );
    expect(screen.getByTestId("vault-tile-stats")).toHaveTextContent("Sent 12");
    expect(screen.getByTitle("Preview video")).toHaveTextContent("▶ 0:34");
    expect(screen.getByText("DRM")).toBeInTheDocument();
    expect(screen.getByText("✓")).toBeInTheDocument();

    rerender(
      <VaultTile
        media={tile("gif", PICTURE_FILES, CACHED)}
        accountId={ACCT}
        thumbs={THUMBS}
        stats={STAT}
      />,
    );
    expect(screen.getByTestId("vault-tile-stats")).toHaveTextContent("Sent 12");
    expect(screen.getByText("GIF")).toBeInTheDocument();
  });
  it("lifts the AI caption above the stats strip so neither covers the other", () => {
    const described = { ...tile("photo", PICTURE_FILES, CACHED), _ai: { description: "red dress", tags: ["dress"] } } as VaultMedia;
    const { rerender } = render(<VaultTile media={described} accountId={ACCT} thumbs={THUMBS} aiCaption stats={STAT} />);
    const overlay = () => screen.getByText("red dress").parentElement!.parentElement!;
    expect(overlay()).toHaveClass("bottom-5");
    rerender(<VaultTile media={described} accountId={ACCT} thumbs={THUMBS} aiCaption />);
    expect(overlay()).toHaveClass("bottom-0");
  });
});
