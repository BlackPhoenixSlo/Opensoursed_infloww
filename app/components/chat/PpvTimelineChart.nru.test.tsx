import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/useBlurMode", () => ({
  useBlurMode: () => ["off", vi.fn()],
  blurImageClass: () => "",
}));

import { PpvTimelineChart } from "./PpvTimelineChart";
import { ppvTimeline } from "./fanDrawerSales";
import type { FanChatMediaItem } from "@/hooks/useFanChatMedia";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function makeItems(count: number): FanChatMediaItem[] {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    text: `m${i + 1}`,
    price: 15 + i,
    isFree: false,
    isOpened: true,
    isFromQueue: false,
    mediaCount: 1,
    createdAt: `2026-12-${String(10 + (i % 15)).padStart(2, "0")}T10:${String(i).padStart(2, "0")}:00Z`,
    media: [{ id: 100 + i, type: "photo", files: { thumb: { url: `https://cdn/${i + 1}.jpg` } } }],
  }));
}

describe("PpvTimelineChart avoids synchronous forced layout on commit (NRU)", () => {
  it("does not read clientWidth or scrollWidth during initial commit when points fit on one page", () => {
    let roCb: ResizeObserverCallback | null = null;
    class FakeRO {
      constructor(cb: ResizeObserverCallback) { roCb = cb; }
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("ResizeObserver", FakeRO);

    const clientWidthSpy = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(240);
    const scrollWidthSpy = vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(240);

    const points = ppvTimeline(makeItems(2), [], [], 2);

    render(
      <PpvTimelineChart
        points={points}
        currency="USD"
        accountId="a1"
        loading={false}
        failed={false}
        onRetry={vi.fn()}
        hasOlder={false}
        fetching={false}
        onOlder={vi.fn()}
        onOpenMedia={vi.fn()}
      />,
    );

    expect(clientWidthSpy).not.toHaveBeenCalled();
    expect(scrollWidthSpy).not.toHaveBeenCalled();

    act(() => {
      roCb?.([{ contentRect: { width: 180 } } as ResizeObserverEntry], {} as ResizeObserver);
    });
    expect(clientWidthSpy).not.toHaveBeenCalled();
  });

  it("still aligns scrollLeft synchronously in useLayoutEffect when points overflow one page", () => {
    class FakeRO {
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("ResizeObserver", FakeRO);

    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(200);
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(600);
    const setScrollLeft = vi.spyOn(HTMLElement.prototype, "scrollLeft", "set");

    const points = ppvTimeline(makeItems(12), [], [], 12);

    render(
      <PpvTimelineChart
        points={points}
        currency="USD"
        accountId="a1"
        loading={false}
        failed={false}
        onRetry={vi.fn()}
        hasOlder={false}
        fetching={false}
        onOlder={vi.fn()}
        onOpenMedia={vi.fn()}
      />,
    );

    expect(setScrollLeft).toHaveBeenCalledWith(400);
  });

  it("remembers the measured perPage across remounts so warm fan switches align on first commit", () => {
    let roCb: ResizeObserverCallback | null = null;
    class FakeRO {
      constructor(cb: ResizeObserverCallback) { roCb = cb; }
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal("ResizeObserver", FakeRO);

    const points2 = ppvTimeline(makeItems(2), [], [], 2);
    const first = render(
      <PpvTimelineChart
        points={points2}
        currency="USD"
        accountId="a1"
        loading={false}
        failed={false}
        onRetry={vi.fn()}
        hasOlder={false}
        fetching={false}
        onOlder={vi.fn()}
        onOpenMedia={vi.fn()}
      />,
    );
    act(() => {
      roCb?.([{ contentRect: { width: 180 } } as ResizeObserverEntry], {} as ResizeObserver);
    });
    first.unmount();

    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(180);
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(360);
    const setScrollLeft = vi.spyOn(HTMLElement.prototype, "scrollLeft", "set");

    const points5 = ppvTimeline(makeItems(5), [], [], 5);
    render(
      <PpvTimelineChart
        points={points5}
        currency="USD"
        accountId="a1"
        loading={false}
        failed={false}
        onRetry={vi.fn()}
        hasOlder={false}
        fetching={false}
        onOlder={vi.fn()}
        onOpenMedia={vi.fn()}
      />,
    );

    expect(setScrollLeft).toHaveBeenCalledWith(180);
  });
});
