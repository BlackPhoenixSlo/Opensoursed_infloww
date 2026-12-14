import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GIF_ATTACH_DELAY_MS, GIF_THUMBS_WAIT_CAP_MS, VaultGifLoop } from "./VaultGifLoop";
import { MAX_GIF_LOOPS } from "./vaultGifLoopState";

const watchers = new Map<Element, (e: { isIntersecting: boolean; target: Element }[]) => void>();
let ioCount = 0;
class IOMock {
  constructor(private cb: (e: { isIntersecting: boolean; target: Element }[]) => void) { ioCount += 1; }
  observe(el: Element) { watchers.set(el, this.cb); }
  disconnect() { for (const [el, cb] of watchers) if (cb === this.cb) watchers.delete(el); }
  unobserve(el: Element) { watchers.delete(el); }
  takeRecords() { return []; }
}
const see = (el: Element, on: boolean) => act(() => watchers.get(el)!([{ isIntersecting: on, target: el }]));
const settle = () => act(() => { vi.advanceTimersByTime(GIF_ATTACH_DELAY_MS); });

let load: ReturnType<typeof vi.fn<() => void>>;
beforeEach(() => {
  vi.useFakeTimers();
  watchers.clear();
  ioCount = 0;
  vi.stubGlobal("IntersectionObserver", IOMock);
  load = vi.fn<() => void>();
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(load);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const loops = (n: number) => {
  const { container } = render(
    <>{Array.from({ length: n }, (_, i) => <VaultGifLoop key={i} src={`/img?u=${i}.mp4`} />)}</>,
  );
  return [...container.querySelectorAll("video")];
};
const withSrc = (vs: HTMLVideoElement[]) => vs.filter((v) => v.getAttribute("src")).length;

describe("VaultGifLoop", () => {
  it("no src off screen; at most MAX_GIF_LOOPS hold one; a leaver detaches and hands its slot on", () => {
    const vs = loops(MAX_GIF_LOOPS + 2);
    expect(withSrc(vs)).toBe(0);
    expect(vs.every((v) => v.getAttribute("preload") === "none")).toBe(true);

    vs.forEach((v) => see(v, true));
    settle();
    expect(withSrc(vs)).toBe(MAX_GIF_LOOPS);
    expect(vs[MAX_GIF_LOOPS].getAttribute("src")).toBeNull();

    see(vs[0], false);
    expect(vs[0].getAttribute("src")).toBeNull();
    expect(vs[0].getAttribute("preload")).toBe("none");
    expect(load).toHaveBeenCalledTimes(1);
    expect(vs[MAX_GIF_LOOPS].getAttribute("src")).toBe(`/img?u=${MAX_GIF_LOOPS}.mp4`);
    expect(withSrc(vs)).toBe(MAX_GIF_LOOPS);
  });

  it("unmounting frees its slot", () => {
    const first = render(<VaultGifLoop src="/a.mp4" />);
    const v = first.container.querySelector("video")!;
    see(v, true);
    settle();
    first.unmount();
    const vs = loops(MAX_GIF_LOOPS);
    vs.forEach((x) => see(x, true));
    settle();
    expect(withSrc(vs)).toBe(MAX_GIF_LOOPS);
  });

  it("NMP guard: fast scroll-past before settle delay never attaches src or spawns a decoder", () => {
    const [v] = loops(1);
    see(v, true);
    act(() => { vi.advanceTimersByTime(GIF_ATTACH_DELAY_MS - 20); });
    expect(v.getAttribute("src")).toBeNull();
    see(v, false);
    act(() => { vi.advanceTimersByTime(GIF_ATTACH_DELAY_MS * 2); });
    expect(v.getAttribute("src")).toBeNull();
  });

  it("a hidden tab releases its video decoder; back, it re-attaches and plays", () => {
    const [v] = loops(1);
    see(v, true);
    settle();
    const play = vi.mocked(HTMLMediaElement.prototype.play);
    const pause = vi.mocked(HTMLMediaElement.prototype.pause);
    play.mockClear();
    pause.mockClear();
    load.mockClear();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(pause).toHaveBeenCalled();
    expect(load).toHaveBeenCalled();
    expect(v.getAttribute("src")).toBeNull();
    expect(play).not.toHaveBeenCalled();
    hidden.mockReturnValue(false);
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(v.getAttribute("src")).toBe("/img?u=0.mp4");
    expect(play).toHaveBeenCalled();
  });

  it("NIZ count guard: N tiles share 1 IntersectionObserver and 1 visibilitychange listener", () => {
    const docAdd = vi.spyOn(document, "addEventListener");
    loops(12);
    expect(ioCount).toBe(1);
    expect(docAdd.mock.calls.filter(([t]) => t === "visibilitychange")).toHaveLength(1);
  });

  it("NMP guard: defers GIF attach until visible sibling thumbs are complete (bounded by cap)", () => {
    const { container } = render(
      <div role="dialog">
        <div>
          <img src="/thumb.webp" alt="" />
          <VaultGifLoop src="/img?u=g.mp4" />
        </div>
      </div>,
    );
    const img = container.querySelector("img")!;
    const v = container.querySelector("video")!;
    let done = false;
    Object.defineProperty(img, "complete", { configurable: true, get: () => done });

    see(v, true);
    settle();
    expect(v.getAttribute("src")).toBeNull();

    done = true;
    act(() => { vi.advanceTimersByTime(100); });
    expect(v.getAttribute("src")).toBe("/img?u=g.mp4");

    cleanup();
    const { container: c2 } = render(
      <div role="dialog">
        <div>
          <img src="/stuck.webp" alt="" />
          <VaultGifLoop src="/img?u=g2.mp4" />
        </div>
      </div>,
    );
    const img2 = c2.querySelector("img")!;
    const v2 = c2.querySelector("video")!;
    Object.defineProperty(img2, "complete", { configurable: true, get: () => false });
    see(v2, true);
    act(() => { vi.advanceTimersByTime(GIF_THUMBS_WAIT_CAP_MS + 100); });
    expect(v2.getAttribute("src")).toBe("/img?u=g2.mp4");
  });

  it("NMP guard: multiple intersecting GIF tiles share one root thumb-settle poll per tick", () => {
    const { container } = render(
      <div role="dialog">
        <div>
          <img src="/pending.webp" alt="" />
          {Array.from({ length: 8 }, (_, i) => <VaultGifLoop key={i} src={`/img?u=p${i}.mp4`} />)}
        </div>
      </div>,
    );
    const dialog = container.querySelector('[role="dialog"]')!;
    const img = container.querySelector("img")!;
    let done = false;
    Object.defineProperty(img, "complete", { configurable: true, get: () => done });
    const qsa = vi.spyOn(dialog, "querySelectorAll");
    const vs = [...container.querySelectorAll("video")];
    vs.forEach((v) => see(v, true));
    settle();
    expect(qsa).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(240); });
    expect(qsa.mock.calls.length).toBeLessThanOrEqual(4);
    done = true;
    act(() => { vi.advanceTimersByTime(100); });
    expect(withSrc(vs)).toBe(MAX_GIF_LOOPS);
  });

  it("NMP guard: navigator.connection.saveData switches GIF loops to hover-only", () => {
    Object.defineProperty(navigator, "connection", { configurable: true, value: { saveData: true } });
    try {
      const { container } = render(
        <div><VaultGifLoop src="/img?u=sd.mp4" /></div>,
      );
      const v = container.querySelector("video")!;
      expect(watchers.has(v)).toBe(false);
      expect(v.getAttribute("src")).toBeNull();
    } finally {
      Object.defineProperty(navigator, "connection", { configurable: true, value: undefined });
    }
  });
});
