import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatGif, giphyDisplayUrl } from "./ChatGif";

const watchers = new Map<Element, (e: { isIntersecting: boolean; target: Element }[]) => void>();
let ioCount = 0;
let ioOptions: IntersectionObserverInit | undefined;
class IOMock {
  constructor(private cb: (e: { isIntersecting: boolean; target: Element }[]) => void, opts?: IntersectionObserverInit) {
    ioCount += 1;
    ioOptions = opts;
  }
  observe(el: Element) {
    watchers.set(el, this.cb);
  }
  unobserve(el: Element) {
    watchers.delete(el);
  }
  disconnect() {
    for (const [el, cb] of watchers) if (cb === this.cb) watchers.delete(el);
  }
  takeRecords() {
    return [];
  }
}

const see = (el: Element, on: boolean) => act(() => watchers.get(el)!([{ isIntersecting: on, target: el }]));

beforeEach(() => {
  watchers.clear();
  ioCount = 0;
  ioOptions = undefined;
  vi.stubGlobal("IntersectionObserver", IOMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ChatGif", () => {
  it("keeps full giphy URL on link, uses 200w.gif inline, and unloads off-screen and hidden", () => {
    const { container } = render(<ChatGif giphyId="abc123" />);
    const link = container.querySelector("a")!;
    const host = container.querySelector("[data-gif-active]")!;
    expect(link.getAttribute("href")).toBe("https://media.giphy.com/media/abc123/giphy.gif");
    expect(container.querySelector("img")).toBeNull();

    see(host, true);
    const img = container.querySelector("img")!;
    expect(img).not.toBeNull();
    expect(img.getAttribute("src")).toBe("https://media.giphy.com/media/abc123/200w.gif");

    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(container.querySelector("img")).toBeNull();

    hidden.mockReturnValue(false);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(container.querySelector("img")).not.toBeNull();

    see(host, false);
    expect(container.querySelector("img")).toBeNull();
  });

  it("leaves full external Fansly/KLIPY GIF URLs intact and shares 1 IO + 1 visibility listener", () => {
    expect(giphyDisplayUrl("https://cdn.klipy.co/x.gif")).toBe("https://cdn.klipy.co/x.gif");
    const docAdd = vi.spyOn(document, "addEventListener");
    render(<>{Array.from({ length: 8 }, (_, i) => <ChatGif key={i} giphyId={`g${i}`} />)}</>);
    expect(ioCount).toBe(1);
    expect(ioOptions?.rootMargin).toBe("200px");
    expect(docAdd.mock.calls.filter(([t]) => t === "visibilitychange")).toHaveLength(1);
  });

  it("retains minHeight while active image loads and preserves measured height on re-entry", () => {
    const { container } = render(<ChatGif giphyId="tall1" />);
    const host = container.querySelector<HTMLElement>("[data-gif-active]")!;
    expect(host.style.minHeight).toBe("120px");

    see(host, true);
    const img = container.querySelector("img")!;
    expect(host.style.minHeight).toBe("120px");

    Object.defineProperty(img, "offsetHeight", { configurable: true, value: 184 });
    fireEvent.load(img);
    expect(host.style.minHeight).toBe("");

    see(host, false);
    expect(host.style.minHeight).toBe("184px");

    see(host, true);
    expect(host.style.minHeight).toBe("184px");
    fireEvent.load(container.querySelector("img")!);
    expect(host.style.minHeight).toBe("");
  });
});
