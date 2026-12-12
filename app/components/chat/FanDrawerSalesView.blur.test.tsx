import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { minorDigits } from "@/lib/format";
import { ppvTimeline } from "./fanDrawerSales";
import { PpvTimelineChart } from "./PpvTimelineChart";
import { MediaLightbox, PpvSalesSection } from "./FanDrawerSalesView";
import { UnsoldPpvsSection } from "./FanDrawerUnsoldSection";

const item: FanChatMediaItem = {
  id: 1, text: "hi", price: 10, isFree: false, isOpened: false, isFromQueue: false,
  mediaCount: 1, createdAt: "2026-11-01T00:00:00Z",
  media: [{ id: 7, type: "photo", files: { thumb: { url: "https://cdn/x.jpg" } } }],
};

const renderUnsold = (currency: string | null = "USD") =>
  render(<UnsoldPpvsSection items={[item]} loading={false} failed={false} onRetry={() => {}} accountId="a1" currency={currency} digits={currency ? minorDigits(currency) : 2} />);

describe("unsold PPV price pill uses the Creator's currency", () => {
  afterEach(cleanup);

  it.each([["USD", "$10"], ["EUR", "€10.00"], ["CLP", "CLP\u00a010"]])("%s", (currency, text) => {
    const pill = renderUnsold(currency).container.querySelector("span")!;
    expect(pill.textContent).toBe(text);
  });
});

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

describe("PPV chart thumbs follow blur mode", () => {
  afterEach(() => { cleanup(); window.localStorage.clear(); });

  it.each([
    ["constant", "blur-md", true],
    ["hover", "hover:blur-none", true],
    ["off", "blur-md", false],
  ] as const)("%s", (mode, cls, has) => {
    if (mode !== "off") window.localStorage.setItem("chatterly:blur-mode", mode);
    const points = ppvTimeline([item], [], [], 2);
    const { container } = render(
      <PpvTimelineChart points={points} currency="USD" accountId="a1"
        loading={false} failed={false} hasOlder={false} fetching={false}
        onRetry={() => {}} onOlder={() => {}} onOpenMedia={() => {}} />,
    );
    expect(container.querySelector("img")!.className.includes(cls)).toBe(has);
  });
});

it.each([false, true])("constant blur remains in the lightbox (video=%s)", (isVideo) => {
  window.localStorage.setItem("chatterly:blur-mode", "constant");
  const { container, unmount } = render(<MediaLightbox media={{ proxiedUrl: "/preview", isVideo }} onClose={() => {}} />);
  expect(container.querySelector(isVideo ? "video" : "img")).toHaveClass("blur-md");
  unmount();
  window.localStorage.clear();
});

describe("sold PPV transitions follow blur mode", () => {
  afterEach(() => {
    cleanup();
    window.localStorage.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it.each([
    ["off", "transition-transform", "transition-opacity"],
    ["constant", "transition-transform", "transition-opacity"],
    ["hover", "transition-[transform,translate,scale,rotate,filter]", "transition-[opacity,filter]"],
  ])("%s", (mode, photoTransition, frameTransition) => {
    window.localStorage.setItem("chatterly:blur-mode", mode);
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null)));

    const { container } = render(
      <PpvSalesSection
        points={ppvTimeline([{
          ...item, isOpened: true, mediaCount: 2,
          media: [
            ...item.media!,
            { id: 8, type: "video", duration: 34, files: { full: { url: "https://cdn/video.mp4" } } },
          ],
        }], [], [{
          transaction_id: 1, message_id: item.id, price_cents: 1000,
          net_cents: null, fee_cents: null, vat_cents: null,
          purchased_at: item.createdAt, sent_at: null, sent_by_employee_id: null,
          employee_name: null, employee_color: null,
        }], 2)}
        currency="USD"
        accountId="a1"
        fetching={false}
        updatedAt={0}
        canLoadMore={false}
        loadingMore={false}
        onLoadMore={() => {}}
        onRefresh={() => {}}
        onOpenMedia={() => {}}
      />,
    );
    fireEvent.mouseEnter(screen.getByTitle("Hover to scrub, click to play"));
    act(() => { vi.advanceTimersByTime(400); });

    const photo = screen.getByTitle("Click to preview").querySelector("img");
    const frame = container.querySelector('img[src^="/img/scrub?"]');
    expect.soft(photo).toHaveClass(photoTransition);
    expect.soft(frame).toHaveClass(frameTransition, "duration-200");
  });
});
