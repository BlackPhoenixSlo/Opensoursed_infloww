import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import VaultTile from "@/components/vault/VaultTile";
import type { ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import type { VaultMedia } from "@/lib/relay";
import { TileScrubVideo } from "./TileScrubVideo";
import { IDLE } from "./tileScrub";

afterEach(cleanup);

const ACCT = "8000149";
const LOW = "https://cdn2.onlyfans.com/v/240.mp4";
const FULL = "https://cdn2.onlyfans.com/v/full.mp4";
const video = (id: number): VaultMedia => ({
  id, type: "video", duration: 100,
  videoSources: { "240": LOW, "720": null },
  files: { full: { url: FULL }, thumb: { url: "https://cdn2.onlyfans.com/v/t.jpg" } },
});
const THUMBS: ThumbRetry = { tile: () => ({ src: "/still.jpg", onError: () => {} }), refreshed: () => {} };
const BOX = { left: 0, width: 200, top: 0, height: 200, right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}) };

function open(tile: HTMLElement) {
  fireEvent.click(tile.querySelector<HTMLElement>("[aria-label='Scrub video']")!);
  const v = tile.querySelector("video")!;
  Object.defineProperty(v, "duration", { value: 100, configurable: true });
  fireEvent(v, new Event("loadedmetadata"));
  const s = tile.querySelector<HTMLElement>("[data-testid=tile-scrub]")!;
  s.getBoundingClientRect = () => BOX;
  return { v, s };
}

function mount(onClick = vi.fn(), ids = [77]) {
  const view = render(<>{ids.map((id) => (
    <div key={id} data-tile={id}><VaultTile media={video(id)} accountId={ACCT} thumbs={THUMBS} onClick={onClick} /></div>
  ))}</>);
  const tile = (id: number) => view.container.querySelector<HTMLElement>(`[data-tile='${id}']`)!;
  return { view, tile, onClick };
}

describe("VaultTile scrub", () => {
  it("the chip mounts the 240p rendition (metadata preload) without opening the item; the still shows until a frame lands", () => {
    const { tile, onClick } = mount();
    const { v } = open(tile(77));
    expect(decodeURIComponent(v.getAttribute("src")!)).toContain(LOW);
    expect(v.preload).toBe("metadata");
    expect(v.muted).toBe(true);
    expect(onClick).not.toHaveBeenCalled();
    expect(tile(77).querySelector("[data-testid=tile-scrub] img")?.getAttribute("src")).toBe("/still.jpg");
    fireEvent(v, new Event("seeked"));
    expect(tile(77).querySelector("[data-testid=tile-scrub] img")).toBeNull();
  });

  it("StrictMode's effect re-run puts the src back after the teardown strips it", () => {
    const { container } = render(
      <StrictMode><TileScrubVideo id={9} src="/v.mp4" still={null} scrub={{ ...IDLE, liveId: 9 }} /></StrictMode>,
    );
    expect(container.querySelector("video")!.getAttribute("src")).toBe("/v.mp4");
  });

  it("mouse: hovering seeks by x, leaving closes and tears the fetch down", () => {
    const { tile } = mount();
    const { v, s } = open(tile(77));
    fireEvent.pointerMove(s, { clientX: 150, pointerType: "mouse" });
    expect(v.currentTime).toBe(75);
    expect(s.textContent).toContain("1:15");
    fireEvent.pointerLeave(s, { pointerType: "mouse" });
    expect(tile(77).querySelector("video")).toBeNull();
    expect(v.hasAttribute("src")).toBe(false);
  });

  it("touch: the video survives the finger lift after a drag; a plain tap closes it", () => {
    const { tile, onClick } = mount();
    const { v, s } = open(tile(77));
    fireEvent.pointerDown(s, { clientX: 20, pointerId: 1, pointerType: "touch" });
    fireEvent.pointerMove(s, { clientX: 100, pointerId: 1, pointerType: "touch" });
    expect(v.currentTime).toBe(50);
    fireEvent.pointerUp(s, { pointerId: 1, pointerType: "touch" });
    fireEvent.pointerLeave(s, { pointerId: 1, pointerType: "touch" });
    fireEvent.click(s);
    expect(tile(77).querySelector("video")).toBe(v);
    fireEvent.pointerDown(s, { clientX: 60, pointerId: 2, pointerType: "touch" });
    fireEvent.pointerUp(s, { pointerId: 2, pointerType: "touch" });
    fireEvent.click(s);
    expect(tile(77).querySelector("video")).toBeNull();
    expect(onClick).not.toHaveBeenCalled();
  });

  it("✕ and Escape close; a load error falls back to the still", () => {
    const { tile } = mount();
    open(tile(77));
    fireEvent.click(screen.getByRole("button", { name: "Close scrub" }));
    expect(tile(77).querySelector("video")).toBeNull();
    open(tile(77));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(tile(77).querySelector("video")).toBeNull();
    const { v } = open(tile(77));
    fireEvent(v, new Event("error"));
    expect(tile(77).querySelector("video")).toBeNull();
  });

  it("only one tile scrubs at a time", () => {
    const { tile } = mount(vi.fn(), [77, 78]);
    open(tile(77));
    open(tile(78));
    expect(tile(77).querySelector("video")).toBeNull();
    expect(tile(78).querySelector("video")).not.toBeNull();
  });

  it("the scrub surface lets vertical swipes scroll the sheet", () => {
    const { tile } = mount();
    const { s } = open(tile(77));
    expect(s.className).toContain("touch-pan-y");
    expect(s.className).not.toContain("touch-none");
  });

  it("a DRM-only video and select mode offer no scrub", () => {
    render(<VaultTile media={{ ...video(80), videoSources: null, files: { drm: { manifest: { hls: "x.m3u8" } } } }}
      accountId={ACCT} thumbs={THUMBS} />);
    render(<VaultTile media={video(81)} accountId={ACCT} thumbs={THUMBS} selectMode />);
    expect(document.querySelector("[aria-label='Scrub video']")).toBeNull();
  });
});

describe("TileScrubVideo", () => {
  it("SFW hover blur lifts while the pointer is on the scrub, not only on the pointer-less video", () => {
    const { container } = render(
      <TileScrubVideo id={6} src="/v.mp4" still={null} scrub={{ ...IDLE, liveId: 6 }} blurCls="blur-md hover:blur-none transition-[filter] duration-200" />,
    );
    const cls = container.querySelector("video")!.className;
    expect(cls).toContain("group-hover/scrub:blur-none");
    expect(cls).not.toMatch(/(^| )hover:blur-none/);
    expect(screen.getByTestId("tile-scrub").className).toContain("group/scrub");
  });

  it("SFW blur covers the live video and the still", () => {
    const { container } = render(
      <TileScrubVideo id={5} src="/v.mp4" still="/s.jpg" scrub={{ ...IDLE, liveId: 5 }} blurCls="blur-md" />,
    );
    expect(container.querySelector("video")!.className).toContain("blur-md");
    expect(container.querySelector("img")!.className).toContain("blur-md");
  });
});
