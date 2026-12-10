import { afterEach, describe, expect, it } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";

import { setBlurMode } from "@/hooks/useBlurMode";
import { MediaStrip } from "@/components/settings/MediaStrip";
import { mirrorThumbSrc, proxyImage } from "@/lib/mediaUrl";

afterEach(() => {
  cleanup();
  setBlurMode("off");
});

const media = [
  { id: 1, type: "photo", files: { thumb: { url: "https://cdn.example/t1.jpg" } } },
  { id: 2, type: "video" },
];
const srcs = (c: HTMLElement) => [...c.querySelectorAll("img")].map((i) => i.getAttribute("src"));

describe("MediaStrip", () => {
  it("without mirror: the OF thumb through proxyImage, the type when there is none (callers unchanged)", () => {
    const { container, getByText } = render(<MediaStrip media={media} accountId="acc-a" />);
    expect(srcs(container)).toEqual([proxyImage("https://cdn.example/t1.jpg", "acc-a", 1, 480)]);
    expect(getByText("video")).toBeTruthy();
  });

  it("uses the live mirror first", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" mirror="live" />);
    expect(srcs(container)).toEqual([mirrorThumbSrc("acc-a", 1), mirrorThumbSrc("acc-a", 2)]);
  });

  it("blurs both sources and replaces failed images with type labels", () => {
    setBlurMode("constant");
    const { container, getByText } = render(
      <MediaStrip media={media} accountId="acc-a" mirror="live" />,
    );
    const tile = () => container.querySelector('[data-media-id="1"] img')!;
    expect(tile()).toHaveClass("blur-md");
    fireEvent.error(tile());
    expect(tile()).toHaveAttribute("src", proxyImage("https://cdn.example/t1.jpg", "acc-a", 1, 480));
    expect(tile()).toHaveClass("blur-md");
    act(() => setBlurMode("hover"));
    expect(tile()).toHaveClass("hover:blur-none");
    fireEvent.error(tile());
    fireEvent.error(container.querySelector('[data-media-id="2"] img')!);
    expect(srcs(container)).toEqual([]);
    expect(getByText("photo")).toBeTruthy();
    expect(getByText("video")).toBeTruthy();
  });

  it("with a placeholder: media without a thumb and failed thumbs show it instead of the type label", () => {
    const { container, queryByText } = render(<MediaStrip media={media} accountId="acc-a" placeholder="data:image/svg+xml,x" />);
    expect(srcs(container)).toEqual([proxyImage("https://cdn.example/t1.jpg", "acc-a", 1, 480), "data:image/svg+xml,x"]);
    fireEvent.error(container.querySelector('[data-media-id="1"] img')!);
    expect(srcs(container)).toEqual(["data:image/svg+xml,x", "data:image/svg+xml,x"]);
    expect(queryByText("video")).toBeNull();
  });

  it("empty media draws one placeholder tile only when a placeholder is given", () => {
    const { container, rerender } = render(<MediaStrip media={[]} accountId="acc-a" placeholder="data:image/svg+xml,x" />);
    expect(srcs(container)).toEqual(["data:image/svg+xml,x"]);
    rerender(<MediaStrip media={[]} accountId="acc-a" />);
    expect(container.querySelectorAll("img")).toHaveLength(0);
  });

  it("resets the fallback when the source changes for the same media id", () => {
    const strip = (mirror: "live" | "stored") => <MediaStrip media={media.slice(0, 1)} accountId="acc-a" mirror={mirror} />;
    const { container, rerender } = render(strip("live"));
    const tile = () => container.querySelector("img")!;
    fireEvent.error(tile());
    rerender(strip("stored"));
    expect(tile()).toHaveAttribute("src", mirrorThumbSrc("acc-a", 1, true));
    fireEvent.error(tile());
    expect(tile()).toHaveAttribute("src", proxyImage("https://cdn.example/t1.jpg", "acc-a", 1, 480));
  });

  it("shows a type label on failure when both sources are the same", () => {
    const { container, getByText } = render(<MediaStrip media={media} accountId="acc-a" />);
    fireEvent.error(container.querySelector("img")!);
    expect(srcs(container)).toEqual([]);
    expect(getByText("photo")).toBeTruthy();
  });

  it("uses stored-only thumbs for scripts and skips still lookups for audio", () => {
    const { container, getByText } = render(
      <MediaStrip media={[media[0], { id: 2, type: "audio" }]} accountId="acc-a" mirror="stored" />,
    );
    expect(srcs(container)).toEqual(["/admin/vault-ai/thumb?account_id=acc-a&media_id=1&stored=1"]);
    expect(getByText("audio")).toBeTruthy();
  });

  it("each tile carries its media id (data-media-id), a stable hook for UI tests", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" />);
    expect([...container.querySelectorAll("[data-media-id]")].map((e) => e.getAttribute("data-media-id"))).toEqual(["1", "2"]);
  });

  it("a video tile with a thumb carries a Video play badge; a photo tile none", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" mirror="live" />);
    const tiles = [...container.querySelectorAll("[data-media-id]")];
    expect(tiles.map((t) => !!t.querySelector('[aria-label="Video"]'))).toEqual([false, true]);
  });
});
