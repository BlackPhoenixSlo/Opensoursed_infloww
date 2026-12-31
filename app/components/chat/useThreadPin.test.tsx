import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { useState, type ReactNode } from "react";

import type { OFMessage } from "@/lib/relay";

import { AUTO_PIN_BACKSTOP_MS, MAX_FILL_PAGES, rowsAboveInUse } from "./threadPin";
import { useThreadPin } from "./useThreadPin";

let sentinelVisible = true;
let observers = 0;
class FakeIO {
  private live = true;
  constructor(private cb: (entries: { isIntersecting: boolean }[]) => void) { observers++; }
  observe() { void Promise.resolve().then(() => { if (this.live) this.cb([{ isIntersecting: sentinelVisible }]); }); }
  unobserve() {}
  disconnect() { this.live = false; }
  takeRecords() { return []; }
}

const rows = (n: number) => Array.from({ length: n }, (_, i) => ({ id: i + 1, text: "", media: [] }) as unknown as OFMessage);

interface Props {
  messages: OFMessage[]; hasOlder?: boolean; loadingOlder?: boolean; olderFailed?: boolean; headSettled?: boolean;
  onLoadOlder: () => void; onBottom?: () => void; children?: ReactNode;
}
function Thread({ messages, hasOlder = true, loadingOlder = false, olderFailed = false, headSettled, onLoadOlder, onBottom, children }: Props) {
  const { containerRef, topSentinelRef, autoPinActive } =
    useThreadPin({ messages, hasOlder, loadingOlder, olderFailed, headSettled, onLoadOlder, onBottom });
  return (
    <div ref={containerRef} data-pinned={String(autoPinActive)}>
      <div ref={topSentinelRef} />
      {messages.map((m) => <div key={m.id}>{m.id}</div>)}
      {children}
    </div>
  );
}

const advance = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("IntersectionObserver", FakeIO);
  sentinelVisible = true;
  observers = 0;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("useThreadPin backstop", () => {
  it("releases the auto-pin 5 s after the first paint even when messages keep changing", async () => {
    const load = vi.fn();
    const { container, rerender } = render(<Thread messages={rows(2)} onLoadOlder={load} />);
    const pinned = () => (container.firstElementChild as HTMLElement).dataset.pinned;
    await advance(1000);
    rerender(<Thread messages={rows(3)} onLoadOlder={load} />);
    await advance(1000);
    rerender(<Thread messages={rows(4)} onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS - 2000 - 1);
    expect(pinned()).toBe("true");
    await advance(1);
    expect(pinned()).toBe("false");
  });
});

describe("useThreadPin sentinel auto-load", () => {
  it("a short chat (sentinel in view, no scrollbar) auto-loads once the pin releases, with no gesture", async () => {
    const load = vi.fn();
    render(<Thread messages={rows(2)} onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS - 1);
    expect(load).not.toHaveBeenCalled();
    await advance(1);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("a page settling re-checks a still-visible sentinel (keeps filling a short chat)", async () => {
    const load = vi.fn();
    const { rerender } = render(<Thread messages={rows(2)} onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS);
    expect(load).toHaveBeenCalledTimes(1);
    rerender(<Thread messages={rows(2)} loadingOlder onLoadOlder={load} />);
    await advance(10);
    rerender(<Thread messages={rows(5)} onLoadOlder={load} />);
    await advance(10);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("a new onLoadOlder identity (an inline arrow per parent render) neither re-observes nor re-fires", async () => {
    const calls: string[] = [];
    const { rerender } = render(<Thread messages={rows(2)} onLoadOlder={() => calls.push("a")} />);
    await advance(AUTO_PIN_BACKSTOP_MS);
    const made = observers;
    rerender(<Thread messages={rows(2)} onLoadOlder={() => calls.push("b")} />);
    rerender(<Thread messages={rows(2)} onLoadOlder={() => calls.push("c")} />);
    await advance(10);
    expect(observers).toBe(made);
    expect(calls).toEqual(["a"]);
  });

  it("after a failed page the sentinel stops: re-renders and settles never re-fire it", async () => {
    const load = vi.fn();
    const { rerender } = render(<Thread messages={rows(2)} onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS);
    expect(load).toHaveBeenCalledTimes(1);
    rerender(<Thread messages={rows(2)} loadingOlder onLoadOlder={load} />);
    rerender(<Thread messages={rows(2)} olderFailed onLoadOlder={() => load()} />);
    await advance(10);
    rerender(<Thread messages={rows(2)} olderFailed onLoadOlder={() => load()} />);
    await advance(10_000);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("an exhausted chat never observes", async () => {
    const load = vi.fn();
    render(<Thread messages={rows(2)} hasOlder={false} onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS * 2);
    expect(load).not.toHaveBeenCalled();
  });
});

describe("useThreadPin short-chat fill", () => {
  it("a sentinel still in view fills as soon as the head settles, before the backstop", async () => {
    const load = vi.fn();
    const { rerender } = render(<Thread messages={rows(3)} onLoadOlder={load} />);
    await advance(10);
    expect(load).not.toHaveBeenCalled();
    rerender(<Thread messages={rows(3)} headSettled onLoadOlder={load} />);
    await advance(10);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("keeps filling page by page while the sentinel stays in view, and stops once it leaves", async () => {
    const load = vi.fn();
    const { rerender } = render(<Thread messages={rows(3)} headSettled onLoadOlder={load} />);
    await advance(10);
    expect(load).toHaveBeenCalledTimes(1);
    rerender(<Thread messages={rows(3)} headSettled loadingOlder onLoadOlder={load} />);
    rerender(<Thread messages={rows(5)} headSettled onLoadOlder={load} />);
    await advance(10);
    expect(load).toHaveBeenCalledTimes(2);
    rerender(<Thread messages={rows(5)} headSettled loadingOlder onLoadOlder={load} />);
    sentinelVisible = false;
    rerender(<Thread messages={rows(9)} headSettled onLoadOlder={load} />);
    await advance(10);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("stops at the fill cap while pinned, then the release lets the sentinel go on", async () => {
    const load = vi.fn();
    const { rerender } = render(<Thread messages={rows(3)} headSettled onLoadOlder={load} />);
    for (let i = 0; i < MAX_FILL_PAGES + 3; i++) {
      await advance(10);
      rerender(<Thread messages={rows(3)} headSettled loadingOlder onLoadOlder={load} />);
      rerender(<Thread messages={rows(3)} headSettled onLoadOlder={load} />);
    }
    await advance(10);
    expect(load).toHaveBeenCalledTimes(MAX_FILL_PAGES);
    await advance(AUTO_PIN_BACKSTOP_MS);
    expect(load).toHaveBeenCalledTimes(MAX_FILL_PAGES + 1);
  });

  it("a long head (sentinel out of view) never fills", async () => {
    sentinelVisible = false;
    const load = vi.fn();
    render(<Thread messages={rows(30)} headSettled onLoadOlder={load} />);
    await advance(AUTO_PIN_BACKSTOP_MS * 2);
    expect(load).not.toHaveBeenCalled();
  });
});

describe("rowsAboveInUse", () => {
  const thread = (playing?: string) => {
    document.body.innerHTML = `<p id="out">out</p><div id="c">${["old", "first", "last"].map((id) =>
      `<div id="${id}">text<audio></audio><video></video></div>`).join("")}</div>`;
    const el = (id: string) => document.getElementById(id)!;
    const media = playing && el(playing.split(" ")[0]).querySelector(playing.split(" ")[1]);
    if (media) Object.defineProperty(media, "paused", { get: () => false });
    return el;
  };
  const select = (el: (id: string) => HTMLElement, from: string, to: string, offset = 2) => {
    const s = document.getSelection()!;
    s.removeAllRanges();
    s.setBaseAndExtent(el(from).firstChild!, 1, el(to).firstChild!, offset);
    return s;
  };

  it.each([
    [undefined, false], ["old audio", true], ["old video", true], ["first audio", false], ["last video", false],
  ])("playing %s → %s", (playing, want) => {
    const el = thread(playing);
    expect(rowsAboveInUse(el("first"), el("c"), null)).toBe(want);
  });

  it("a voice note that failed to load does not count as playing", () => {
    const el = thread("old audio");
    Object.defineProperty(el("old").querySelector("audio"), "error", { get: () => ({ code: 4 }) });
    expect(rowsAboveInUse(el("first"), el("c"), null)).toBe(false);
  });

  it.each([
    ["old", "old", 2, true], ["old", "last", 2, true], ["last", "old", 2, true], ["old", "old", 1, false],
    ["first", "last", 2, false], ["out", "last", 2, false], ["out", "old", 2, true],
  ] as const)("selected %s → %s (to offset %s): %s", (from, to, offset, want) => {
    const el = thread();
    expect(rowsAboveInUse(el("first"), el("c"), select(el, from, to, offset))).toBe(want);
  });
});

const fakeGeometry = (el: HTMLElement, view = { height: 400 }) => {
  let top = 0;
  Object.defineProperty(el, "clientHeight", { configurable: true, get: () => view.height });
  Object.defineProperty(el, "scrollHeight", { configurable: true, get: () => (el.childElementCount - 1) * 100 });
  Object.defineProperty(el, "scrollTop", {
    configurable: true, get: () => top, set: (v: number) => { top = Math.max(0, Math.min(v, el.scrollHeight - view.height)); },
  });
  return el;
};
const range = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, i) => ({ id: from + i, text: "", media: [] }) as unknown as OFMessage);

describe("useThreadPin onBottom", () => {
  async function pinned() {
    let resized: ResizeObserverCallback = () => {};
    vi.stubGlobal("ResizeObserver", class {
      constructor(cb: ResizeObserverCallback) { resized = cb; }
      observe() {}
      disconnect() {}
    });
    sentinelVisible = false;
    const onBottom = vi.fn(), view = { height: 400 };
    const ui = (messages: OFMessage[]) => <Thread messages={messages} headSettled onLoadOlder={() => {}} onBottom={onBottom} />;
    const { container, rerender } = render(ui(range(31, 60)));
    const c = fakeGeometry(container.firstElementChild as HTMLElement, view);
    const scrollUp = (px: number) => { c.scrollTop = c.scrollHeight - view.height - px; fireEvent.scroll(c); };
    const resize = (height: number) => {
      view.height = height;
      act(() => { resized([{ contentRect: { height } } as ResizeObserverEntry], {} as ResizeObserver); });
    };
    resize(400);
    scrollUp(0);
    rerender(ui(range(31, 61)));
    expect(onBottom).not.toHaveBeenCalled();
    await advance(AUTO_PIN_BACKSTOP_MS);
    expect(onBottom).not.toHaveBeenCalled();
    return { onBottom, scrollUp, resize, show: (from: number, to: number) => rerender(ui(range(from, to))) };
  }

  it("fires once per arrival at the bottom, not for scrolls that stay there", async () => {
    const { onBottom, scrollUp } = await pinned();
    for (const px of [0, 60, 0]) scrollUp(px);
    expect(onBottom).not.toHaveBeenCalled();
    scrollUp(500);
    expect(onBottom).not.toHaveBeenCalled();
    for (const px of [60, 20, 0]) scrollUp(px);
    expect(onBottom).toHaveBeenCalledTimes(1);
  });

  it("fires for a pinned append, not for older rows, a same-length render or an append while scrolled up", async () => {
    const { onBottom, scrollUp, show } = await pinned();
    show(31, 62);
    expect(onBottom).toHaveBeenCalledTimes(1);
    show(1, 62);
    show(1, 62);
    expect(onBottom).toHaveBeenCalledTimes(1);
    scrollUp(500);
    show(1, 63);
    expect(onBottom).toHaveBeenCalledTimes(1);
  });

  it("a phone keyboard closing over the bottom does not fire; the next append does", async () => {
    const { onBottom, resize, show } = await pinned();
    resize(200);
    resize(400);
    expect(onBottom).not.toHaveBeenCalled();
    show(31, 62);
    expect(onBottom).toHaveBeenCalledTimes(1);
  });
});

describe("useThreadPin load-older anchor (pre-commit snapshot)", () => {
  it("an older page while at the top keeps the old top row in place; appends never move a scrolled-up view", async () => {
    sentinelVisible = false;
    const load = vi.fn();
    const { container, rerender } = render(<Thread messages={range(31, 60)} headSettled onLoadOlder={load} />);
    const c = fakeGeometry(container.firstElementChild as HTMLElement);
    await advance(AUTO_PIN_BACKSTOP_MS);
    c.scrollTop = 0;
    rerender(<Thread messages={range(1, 60)} headSettled onLoadOlder={load} />);
    expect(c.scrollTop).toBe(3000);
    rerender(<Thread messages={range(1, 61)} headSettled onLoadOlder={load} />);
    expect(c.scrollTop).toBe(3000);
    c.scrollTop = c.scrollHeight;
    rerender(<Thread messages={range(1, 62)} headSettled onLoadOlder={load} />);
    expect(c.scrollTop).toBe(c.scrollHeight - 400);
  });
});

describe("useThreadPin event-driven pin (no polling)", () => {
  const writesTo = (el: () => Element | null) => {
    const spy = vi.spyOn(Element.prototype, "scrollTop", "set");
    return () => spy.mock.contexts.filter((ctx) => ctx === el()).length;
  };
  const queriesOn = (el: () => Element | null) => {
    const spy = vi.spyOn(Element.prototype, "querySelectorAll");
    return () => spy.mock.contexts.filter((ctx) => ctx === el()).length;
  };
  const geometry = (el: HTMLElement, h: { scroll: number }) => {
    let top = 0;
    Object.defineProperty(el, "clientHeight", { configurable: true, get: () => 400 });
    Object.defineProperty(el, "scrollHeight", { configurable: true, get: () => h.scroll });
    Object.defineProperty(el, "scrollTop", { configurable: true, get: () => top, set: (v: number) => { top = v; } });
  };

  it("an idle pinned chat neither queries media nor rewrites scrollTop for the whole backstop", async () => {
    let c: Element | null = null;
    const writes = writesTo(() => c);
    const queries = queriesOn(() => c);
    const { container } = render(<Thread messages={rows(20)} headSettled onLoadOlder={vi.fn()} />);
    c = container.firstElementChild;
    const atMount = writes();
    await advance(AUTO_PIN_BACKSTOP_MS);
    expect(queries()).toBe(0);
    expect(writes() - atMount).toBeLessThanOrEqual(1);
  });

  it.each([
    ["img", "load"],
    ["video", "loadedmetadata"],
  ])("a late <%s> %s while pinned re-pins to the grown height on the next frame", async (tag, ev) => {
    const h = { scroll: 1000 };
    const { container } = render(<Thread messages={rows(20)} headSettled onLoadOlder={vi.fn()} />);
    const c = container.firstElementChild as HTMLElement;
    geometry(c, h);
    const media = document.createElement(tag);
    c.appendChild(media);
    await advance(20);
    expect(c.scrollTop).toBe(1000);
    h.scroll = 1600;
    act(() => { media.dispatchEvent(new Event(ev)); });
    expect(c.scrollTop).toBe(1000);
    await advance(20);
    expect(c.scrollTop).toBe(1600);
  });

  it("a late DOM insertion while pinned re-pins; after the release it does not", async () => {
    const h = { scroll: 1000 };
    const { container } = render(<Thread messages={rows(20)} headSettled onLoadOlder={vi.fn()} />);
    const c = container.firstElementChild as HTMLElement;
    geometry(c, h);
    h.scroll = 1300;
    c.appendChild(document.createElement("span"));
    await advance(20);
    expect(c.scrollTop).toBe(1300);
    await advance(AUTO_PIN_BACKSTOP_MS);
    h.scroll = 1900;
    c.appendChild(document.createElement("span"));
    await advance(20);
    expect(c.scrollTop).toBe(1300);
  });

  it("a settled short chat with no media releases at once", async () => {
    const { container } = render(<Thread messages={rows(2)} hasOlder={false} headSettled onLoadOlder={vi.fn()} />);
    await act(async () => {});
    expect((container.firstElementChild as HTMLElement).dataset.pinned).toBe("false");
  });

  it.each(["load", "error"])("a settled short chat waits for a pending <img> %s, then releases at once", async (ev) => {
    let done = false;
    vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockImplementation(() => done);
    const { container } = render(
      <Thread messages={rows(2)} hasOlder={false} headSettled onLoadOlder={vi.fn()}><img alt="" /></Thread>,
    );
    const c = container.firstElementChild as HTMLElement;
    await advance(1000);
    expect(c.dataset.pinned).toBe("true");
    done = true;
    act(() => { c.querySelector("img")!.dispatchEvent(new Event(ev)); });
    expect(c.dataset.pinned).toBe("false");
  });
});

it("NRT2: a scroll that leaves the Latest button as it is renders nothing", async () => {
  let renders = 0;
  let touch = (_n: number) => {};
  function Counted({ messages }: { messages: OFMessage[] }) {
    renders += 1;
    touch = useState(0)[1];
    const { containerRef, showJumpLatest } = useThreadPin({ messages, hasOlder: false, loadingOlder: false, onLoadOlder: () => {} });
    return <div ref={containerRef} data-jump={String(showJumpLatest)} />;
  }
  const { container } = render(<Counted messages={rows(2)} />);
  const c = container.firstElementChild as HTMLElement;
  let top = 0;
  Object.defineProperties(c, {
    scrollHeight: { configurable: true, value: 5000 }, clientHeight: { configurable: true, value: 500 },
    scrollTop: { configurable: true, get: () => top, set: (v: number) => { top = Math.min(v, 4500); } },
  });
  await advance(AUTO_PIN_BACKSTOP_MS);
  const scrollTo = async (to: number) => { await act(async () => { top = to; fireEvent.scroll(c); }); };
  await scrollTo(100);
  expect(c.dataset.jump).toBe("true");
  await scrollTo(4500);
  expect(c.dataset.jump).toBe("false");

  for (const n of [1, 2, 3]) {
    await act(async () => touch(n));
    const settled = renders;
    await scrollTo(4500);
    expect(renders).toBe(settled);
  }
});
