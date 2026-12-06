import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";

import { MediaStrip } from "@/components/settings/MediaStrip";
import { proxyImage } from "@/lib/mediaUrl";

afterEach(cleanup);

const media = [
  { id: 1, type: "photo", files: { thumb: { url: "https://cdn.example/t1.jpg" } } },
  { id: 2, type: "video" },
];
const srcs = (c: HTMLElement) => [...c.querySelectorAll("img")].map((i) => i.getAttribute("src"));

describe("MediaStrip", () => {
  it("without thumbSrc: the OF thumb through proxyImage, the type when there is none (callers unchanged)", () => {
    const { container, getByText } = render(<MediaStrip media={media} accountId="acc-a" />);
    expect(srcs(container)).toEqual([proxyImage("https://cdn.example/t1.jpg", "acc-a", 1)]);
    expect(getByText("video")).toBeTruthy();
  });

  it("with thumbSrc: every tile from it, files ignored", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" thumbSrc={(m) => `/local/${m.id}`} />);
    expect(srcs(container)).toEqual(["/local/1", "/local/2"]);
  });

  it("a thumbSrc tile that fails to load falls back once to the re-signable OF thumb", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" thumbSrc={(m) => `/local/${m.id}`} />);
    const [one, two] = [...container.querySelectorAll("img")];
    fireEvent.error(one);
    fireEvent.error(one);
    fireEvent.error(two);
    expect(srcs(container)).toEqual([proxyImage("https://cdn.example/t1.jpg", "acc-a", 1), "/local/2"]);
  });

  it("each tile carries its media id (data-media-id), a stable hook for UI tests", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" />);
    expect([...container.querySelectorAll("[data-media-id]")].map((e) => e.getAttribute("data-media-id"))).toEqual(["1", "2"]);
  });

  it("a video tile with a thumb carries a Video play badge; a photo tile none", () => {
    const { container } = render(<MediaStrip media={media} accountId="acc-a" thumbSrc={(m) => `/local/${m.id}`} />);
    const tiles = [...container.querySelectorAll("[data-media-id]")];
    expect(tiles.map((t) => !!t.querySelector('[aria-label="Video"]'))).toEqual([false, true]);
  });
});
