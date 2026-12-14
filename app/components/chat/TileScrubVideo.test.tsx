import { StrictMode, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import VaultTile from "@/components/vault/VaultTile";
import { blurImageClass } from "@/hooks/useBlurMode";
import { useHoverPreviewController } from "@/hooks/useHoverPreview";
import type { ThumbRetry } from "@/hooks/useThumbAutoRefresh";
import type { VaultMedia } from "@/lib/relay";
import { TileScrubVideo } from "./TileScrubVideo";
import { VaultPickerTile } from "./VaultPickerTile";
import { VaultVideoPreview } from "./VaultVideoPreview";
import { usePhotoHover } from "./vaultPickerSelection";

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
      <StrictMode><TileScrubVideo src="/v.mp4" still={null} close={() => {}} /></StrictMode>,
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

  it("Escape in a video popup closes it and leaves the background scrub open", () => {
    function Popup() {
      const [shown, setShown] = useState(true);
      return shown && <VaultVideoPreview media={video(78)} accountId={ACCT} onClose={() => setShown(false)} />;
    }

    const { tile } = mount();
    const { v } = open(tile(77));
    render(<Popup />);
    const dialog = screen.getByRole("dialog", { name: "Video preview" });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(dialog).not.toBeInTheDocument();
    expect(v).toBeInTheDocument();
  });

  it("two tile instances of the same media share one player slot", () => {
    const { container } = render(<>
      <VaultTile media={video(77)} accountId={ACCT} thumbs={THUMBS} />
      <VaultTile media={video(77)} accountId={ACCT} thumbs={THUMBS} />
    </>);
    fireEvent.click(screen.getAllByRole("button", { name: "Scrub video" })[0]);
    expect(container.querySelectorAll("video")).toHaveLength(1);
    const first = container.querySelector("video")!;
    fireEvent.click(screen.getByRole("button", { name: "Scrub video" }));
    expect(container.querySelectorAll("video")).toHaveLength(1);
    expect(first).not.toBeInTheDocument();
  });

  it("only one tile scrubs at a time", () => {
    const { tile } = mount(vi.fn(), [77, 78]);
    open(tile(77));
    open(tile(78));
    expect(tile(77).querySelector("video")).toBeNull();
    expect(tile(78).querySelector("video")).not.toBeNull();
  });

  it("touch cancellation stops tracking the interrupted swipe", () => {
    const { tile } = mount();
    const { v, s } = open(tile(77));
    fireEvent.pointerDown(s, { clientX: 20, pointerType: "touch" });
    fireEvent.pointerCancel(s, { pointerType: "touch" });
    fireEvent.pointerMove(s, { clientX: 150, pointerType: "touch" });
    expect(v.currentTime).toBe(10);
  });

  it("a DRM-only video and select mode offer no scrub", () => {
    render(<VaultTile media={{ ...video(80), videoSources: null, files: { drm: { manifest: { hls: "x.m3u8" } } } }}
      accountId={ACCT} thumbs={THUMBS} />);
    render(<VaultTile media={video(81)} accountId={ACCT} thumbs={THUMBS} selectMode />);
    expect(document.querySelector("[aria-label='Scrub video']")).toBeNull();
  });

  it("closes and releases the video decoder when the tab hides", () => {
    const { tile } = mount();
    const { v } = open(tile(77));
    expect(v.getAttribute("src")).toBeTruthy();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
    hidden.mockRestore();
    expect(tile(77).querySelector("video")).toBeNull();
    expect(v.getAttribute("src")).toBeNull();
  });
});

it("keeps the picker still and live video blurred while scrubbing in SFW mode", () => {
  function BlurredPickerTile() {
    const hover = useHoverPreviewController(100);
    const photoHover = usePhotoHover();
    return <VaultPickerTile
      m={video(82)} selected={false} accountId={ACCT} fanId={null} sheetTile={undefined}
      useLocalVault={false} blurCls={blurImageClass("constant")} captionOn={false}
      fanEntry={undefined} stat={undefined} onWall={false} wallCents={0}
      hover={hover} photoHover={photoHover} thumbs={THUMBS}
      onTileClick={vi.fn()} onAttach={vi.fn()} onPreview={vi.fn()} onDetails={vi.fn()}
    />;
  }

  const { container } = render(<BlurredPickerTile />);
  const { s, v } = open(container);
  expect(s.querySelector("img")).toHaveClass("blur-md");
  fireEvent.seeked(v);
  expect(s.querySelector("img")).toBeNull();
  expect(v).toHaveClass("blur-md");
});
