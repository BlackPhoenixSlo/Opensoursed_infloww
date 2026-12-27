import { StrictMode } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ViewerVideo } from "@/components/chat/ViewerVideo";
import { VaultVideoPreview } from "@/components/chat/VaultVideoPreview";
import type { VaultMedia } from "@/lib/relay";

const media = { id: 1, type: "video", videoSources: { "240": "/240.mp4" }, files: { full: { url: "/full.mp4" } } };

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

it("falls back after the first error and shows an error after both renditions fail", () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const { container, rerender } = render(<ViewerVideo media={media} accountId={null} />);
  const el = container.querySelector("video")!;
  expect(el.getAttribute("src")).toContain("240.mp4");
  fireEvent.error(el);
  expect(el.getAttribute("src")).toContain("full.mp4");
  expect(localStorage.getItem("chatterly:video-quality")).toBeNull();
  fireEvent.error(el);
  expect(screen.getByText("Couldn't load this video.")).toBeInTheDocument();

  rerender(<ViewerVideo media={{ ...media, id: 2 }} accountId={null} />);
  expect(container.querySelector("video")?.getAttribute("src")).toContain("240.mp4");
});

it("preserves the other player's playhead and playing state when quality changes", () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  const { container } = render(<><ViewerVideo media={media} accountId={null} /><ViewerVideo media={media} accountId={null} /></>);
  const el = container.querySelectorAll("video")[1];
  Object.defineProperty(el, "paused", { value: false });
  el.currentTime = 22;
  fireEvent.click(screen.getAllByRole("button", { name: "Switch to HD quality" })[0]);
  expect(el.getAttribute("src")).toContain("full.mp4");
  el.currentTime = 0;
  fireEvent.loadedMetadata(el);
  expect(el.currentTime).toBe(22);
  expect(play.mock.contexts).toContain(el);
});

it("releases the video decoder on unmount, pauses on hide and resumes on visible only if it was playing", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  const load = vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  const { container, unmount } = render(<ViewerVideo media={media} accountId={null} />);
  const el = container.querySelector("video")!;
  expect(el.getAttribute("src")).toContain("240.mp4");

  let isPaused = true;
  Object.defineProperty(el, "paused", { configurable: true, get: () => isPaused });
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(pause).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(play).not.toHaveBeenCalled();

  isPaused = false;
  hidden.mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(pause).toHaveBeenCalledTimes(1);
  isPaused = true;
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(play).toHaveBeenCalledTimes(1);

  unmount();
  expect(el.getAttribute("src")).toBeNull();
  expect(load).toHaveBeenCalled();
});

it("keeps src attached after React StrictMode mount/cleanup/remount and releases on real unmount", () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const load = vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  const { container, unmount } = render(
    <StrictMode>
      <ViewerVideo media={media} accountId={null} />
    </StrictMode>,
  );
  const el = container.querySelector("video")!;
  expect(el.getAttribute("src")).toContain("240.mp4");

  unmount();
  expect(el.getAttribute("src")).toBeNull();
  expect(load).toHaveBeenCalled();
});

it("does not play in a hidden tab when quality-switch metadata lands while hidden, and resumes on return", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  const { container } = render(<ViewerVideo media={media} accountId={null} />);
  const el = container.querySelector("video")!;
  Object.defineProperty(el, "paused", { configurable: true, value: false });
  el.currentTime = 14;

  fireEvent.click(screen.getByRole("button", { name: "Switch to HD quality" }));
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  play.mockClear();
  pause.mockClear();

  fireEvent.loadedMetadata(el);
  expect(el.currentTime).toBe(14);
  expect(play).not.toHaveBeenCalled();
  expect(pause).toHaveBeenCalled();

  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(play).toHaveBeenCalledTimes(1);
});

it("VaultVideoPreview routes autoplay through visibility gating so hiding before first frame never plays hidden", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  const vaultMedia = {
    id: 99,
    type: "video",
    files: { full: { url: "https://cdn.example/v.mp4" } },
  } as unknown as VaultMedia;
  const { container } = render(<VaultVideoPreview media={vaultMedia} accountId="acc1" onClose={() => {}} />);
  const el = container.querySelector("video")!;
  expect(el.hasAttribute("autoplay")).toBe(false);

  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  document.dispatchEvent(new Event("visibilitychange"));
  fireEvent.loadedMetadata(el);
  expect(play).not.toHaveBeenCalled();
  expect(pause).toHaveBeenCalled();

  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(play).toHaveBeenCalledTimes(1);
});
