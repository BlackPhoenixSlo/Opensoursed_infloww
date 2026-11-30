import { afterEach, describe, expect, it } from "vitest";
import { render } from "@testing-library/react";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { UnsoldPpvsSection } from "./FanDrawerSalesView";

const item: FanChatMediaItem = {
  id: 1, text: "hi", price: 10, isFree: false, isOpened: false, isFromQueue: false,
  mediaCount: 1, createdAt: "2026-11-01T00:00:00Z",
  media: [{ id: 7, type: "photo", files: { thumb: { url: "https://cdn/x.jpg" } } }],
};

const renderUnsold = () =>
  render(<UnsoldPpvsSection items={[item]} loading={false} failed={false} onRetry={() => {}} accountId="a1" />);

describe("unsold PPV thumbs follow blur mode", () => {
  afterEach(() => window.localStorage.clear());

  it.each([
    ["constant", "blur-md", true],
    ["hover", "hover:blur-none", true],
    ["off", "blur-md", false],
  ] as const)("%s", (mode, cls, has) => {
    if (mode !== "off") window.localStorage.setItem("chatterly:blur-mode", mode);
    const img = renderUnsold().container.querySelector("img")!;
    expect(img.className.includes(cls)).toBe(has);
  });
});
