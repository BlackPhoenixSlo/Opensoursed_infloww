import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ViewerVideo } from "@/components/chat/MediaVideo";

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
