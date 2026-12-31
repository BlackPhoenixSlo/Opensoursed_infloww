import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
const renders = vi.hoisted(() => ({ n: 0 }));
vi.mock("./bubbleTranslationView", async (orig) => {
  const real = await orig<typeof import("./bubbleTranslationView")>();
  return {
    ...real,
    bubbleTranslationView: (...a: Parameters<typeof real.bubbleTranslationView>) => {
      renders.n += 1;
      return real.bubbleTranslationView(...a);
    },
  };
});

import { renderWithProviders } from "@/test-utils";
import { MessageList } from "@/components/chat/MessageList";
import type { OFMessage } from "@/lib/relay";
import { baseProps, bubbleBox, msg } from "./messageListTestHarness";
import { AUTO_PIN_BACKSTOP_MS } from "./threadPin";
import { THREAD_ROWS_KEEP, THREAD_ROWS_MAX, THREAD_WINDOW, THREAD_WINDOW_STEP } from "./threadWindow";

const N = 40;
const rows = (n: number): OFMessage[] => Array.from({ length: n }, (_, i) => msg({
  id: i + 1, text: `m${i + 1}`, fromUser: { id: 42 },
  createdAt: `2026-06-04T12:${String(i % 60).padStart(2, "0")}:00.000Z`,
  replyToMessageId: i === 5 ? 2 : undefined,
}));

beforeEach(() => {
  window.localStorage.clear();
  renders.n = 0;
  vi.stubGlobal("IntersectionObserver", class {
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() { return []; }
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function list(messages: OFMessage[], onToggleLike = vi.fn()) {
  return (
    <MessageList
      {...baseProps} messages={messages} ownerUserId={7}
      onRetry={() => {}} onToggleLike={(m) => onToggleLike(m)} onQuoteReply={() => {}}
      onTogglePin={() => {}} onUnsend={() => {}} onLoadOlder={() => {}}
    />
  );
}

describe("MessageList memoized bubbles", () => {
  it("appending one message re-renders ~1 bubble, not all of them", () => {
    const base = rows(N + 1);
    const { rerender } = renderWithProviders(list(base.slice(0, N)));
    expect(renders.n).toBeGreaterThanOrEqual(THREAD_WINDOW);
    renders.n = 0;
    rerender(list(base));
    expect(renders.n).toBeGreaterThanOrEqual(1);
    expect(renders.n).toBeLessThanOrEqual(2);
  });

  it("a parent re-render with the same rows and fresh inline handlers re-renders no bubble", () => {
    const messages = rows(N);
    const { rerender } = renderWithProviders(list(messages));
    renders.n = 0;
    rerender(list(messages));
    expect(renders.n).toBe(0);
  });

  it("moving the highlight re-renders only the two affected bubbles, reply bubbles keep their quote card", () => {
    const messages = rows(N).map((m, i) => (i % 4 === 3 ? { ...m, replyToMessageId: i - 1 } : m));
    const { rerender } = renderWithProviders(<MessageList {...baseProps} messages={messages} ownerUserId={7} highlightId={1} />);
    renders.n = 0;
    rerender(<MessageList {...baseProps} messages={messages} ownerUserId={7} highlightId={2} />);
    expect(renders.n).toBe(2);
  });

  it("a bubble's stable handler still calls the parent's latest one", () => {
    const messages = rows(3);
    const first = vi.fn(), latest = vi.fn();
    const { container, rerender } = renderWithProviders(list(messages, first));
    rerender(list(messages, latest));
    fireEvent.doubleClick(bubbleBox(container, 2));
    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledWith(messages[1]);
  });
});

describe("MessageList window", () => {
  const has = (c: HTMLElement, id: number) => !!c.querySelector(`[data-msg-id="${id}"]`);
  const loadOlder = () => screen.getByRole("button", { name: /load older messages/i });

  it("renders the newest rows; Load older widens the window before fetching", () => {
    const onLoadOlder = vi.fn();
    const messages = rows(N);
    const props = { ...baseProps, messages, ownerUserId: 7, onLoadOlder, headSettled: true };
    const { container } = renderWithProviders(<MessageList {...props} />);
    const first = N - THREAD_WINDOW + 1;
    expect(has(container, first)).toBe(true);
    expect(has(container, first - 1)).toBe(false);
    expect(screen.queryByText("Start of conversation.")).toBeNull();
    fireEvent.click(loadOlder());
    expect(has(container, first - THREAD_WINDOW_STEP)).toBe(true);
    expect(has(container, first - THREAD_WINDOW_STEP - 1)).toBe(false);
    fireEvent.click(loadOlder());
    expect(has(container, 1)).toBe(true);
    expect(onLoadOlder).not.toHaveBeenCalled();
    expect(screen.getByText("Start of conversation.")).toBeTruthy();
  });

  it("fetches older history only once every loaded row is shown", () => {
    const onLoadOlder = vi.fn();
    renderWithProviders(<MessageList {...baseProps} messages={rows(THREAD_WINDOW + 3)} ownerUserId={7} hasOlder onLoadOlder={onLoadOlder} />);
    fireEvent.click(loadOlder());
    expect(onLoadOlder).not.toHaveBeenCalled();
    fireEvent.click(loadOlder());
    expect(onLoadOlder).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["failed", { olderFailed: true }],
    ["is still running", { loadingOlder: true }],
  ])("rows in memory come back while an older read %s", (_, older) => {
    const onLoadOlder = vi.fn();
    renderWithProviders(<MessageList {...baseProps} {...older} messages={rows(N)} ownerUserId={7} hasOlder headSettled onLoadOlder={onLoadOlder} />);
    const button = loadOlder() as HTMLButtonElement;
    expect([button.textContent, button.title, button.disabled]).toEqual(["↑ Load older messages", "Load older messages", false]);
    fireEvent.click(button);
    expect(document.querySelector(`[data-msg-id="${N - THREAD_WINDOW - THREAD_WINDOW_STEP + 1}"]`)).toBeTruthy();
    fireEvent.click(loadOlder());
    expect(document.querySelector('[data-msg-id="1"]')).toBeTruthy();
    expect(onLoadOlder).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "↑ Load older messages" })).toBeNull();
  });

  it("the sentinel brings rows back from memory after a failed older read, then leaves Retry", async () => {
    vi.stubGlobal("IntersectionObserver", class {
      private live = true;
      constructor(private cb: (e: { isIntersecting: boolean }[]) => void) {}
      observe() { void Promise.resolve().then(() => { if (this.live) act(() => this.cb([{ isIntersecting: true }])); }); }
      disconnect() { this.live = false; }
    });
    const onLoadOlder = vi.fn();
    renderWithProviders(<MessageList {...baseProps} olderFailed messages={rows(N)} ownerUserId={7} hasOlder headSettled onLoadOlder={onLoadOlder} />);
    await waitFor(() => expect(document.querySelector('[data-msg-id="1"]')).toBeTruthy());
    const retry = screen.getByRole("button", { name: /Retry/ });
    expect(onLoadOlder).not.toHaveBeenCalled();
    fireEvent.click(retry);
    expect(onLoadOlder).toHaveBeenCalledTimes(1);
  });

  it("an arriving message keeps the oldest rendered row", () => {
    const base = rows(N + 1);
    const { container, rerender } = renderWithProviders(list(base.slice(0, N)));
    rerender(list(base));
    expect(has(container, N - THREAD_WINDOW + 1)).toBe(true);
    expect(has(container, N + 1)).toBe(true);
  });

  it("a vanished oldest row hands the window to its successor instead of rendering everything", () => {
    const base = rows(N);
    const { container, rerender } = renderWithProviders(list(base));
    const first = N - THREAD_WINDOW + 1;
    rerender(list(base.filter((m) => m.id !== first)));
    expect(has(container, first + 1)).toBe(true);
    expect(has(container, first - 1)).toBe(false);
    expect(has(container, 1)).toBe(false);
  });

  it("jumping to a hidden quoted message renders it and scrolls to it", () => {
    const scrolled: string[] = [];
    Object.defineProperty(Element.prototype, "scrollIntoView", {
      configurable: true,
      value(this: Element) { scrolled.push(this.getAttribute("data-msg-id") ?? ""); },
    });
    const messages = rows(N).map((m, i) => (i === N - 1 ? { ...m, replyToMessageId: 3 } : m));
    const { container } = renderWithProviders(<MessageList {...baseProps} messages={messages} ownerUserId={7} />);
    expect(has(container, 3)).toBe(false);
    fireEvent.click(screen.getByTitle("Jump to quoted message"));
    expect(has(container, 3)).toBe(true);
    expect(scrolled).toContain("3");
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("a highlight on a hidden row renders it", () => {
    const { container } = renderWithProviders(<MessageList {...baseProps} messages={rows(N)} ownerUserId={7} highlightId={4} />);
    expect(has(container, 4)).toBe(true);
  });
});

describe("MessageList mounted rows over a long chat", () => {
  const ROW = 50, VIEW = 600, STEP = 5;
  const mounted = () => [...document.querySelectorAll<HTMLElement>("[data-msg-id]")];
  const scroller = () => document.querySelector<HTMLElement>(".overflow-y-auto")!;
  function chat(view: number, make = rows) {
    vi.useFakeTimers();
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(view);
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(() => mounted().length * ROW);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const i = mounted().indexOf(this);
      const top = i < 0 ? 0 : i * ROW - Math.min(scroller().scrollTop, mounted().length * ROW - view);
      const height = i < 0 ? view : ROW;
      return { top, bottom: top + height, left: 0, right: 0, width: 0, height, x: 0, y: top, toJSON() {} };
    });
    const { rerender } = renderWithProviders(list(make(N)));
    act(() => { vi.advanceTimersByTime(AUTO_PIN_BACKSTOP_MS); });
    let peak = 0;
    const until = (n: number) => {
      for (let k = Number(mounted().at(-1)!.dataset.msgId) + STEP; k <= n; k += STEP) {
        rerender(list(make(k)));
        fireEvent.scroll(scroller());
        peak = Math.max(peak, mounted().length);
      }
      return peak;
    };
    return { until, scrollTo: (y: number) => { scroller().scrollTop = y; fireEvent.scroll(scroller()); } };
  }
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

  it("200 new messages at the bottom keep at most THREAD_ROWS_MAX rows mounted, newest included", () => {
    const { until } = chat(VIEW);
    expect(until(N + 200)).toBeLessThanOrEqual(THREAD_ROWS_MAX + STEP);
    expect(mounted().length).toBeGreaterThanOrEqual(THREAD_ROWS_KEEP);
    expect(mounted().at(-1)!.dataset.msgId).toBe(String(N + 200));
  });

  it("up to THREAD_ROWS_MAX rows none are dropped", () => {
    const { until } = chat(VIEW);
    const top = mounted()[0].dataset.msgId;
    until(N + THREAD_ROWS_MAX - THREAD_WINDOW);
    expect(mounted().length).toBeGreaterThan(THREAD_ROWS_MAX - STEP);
    expect(mounted()[0].dataset.msgId).toBe(top);
  });

  it("a playing voice note holds its row until it pauses", () => {
    const { until } = chat(VIEW);
    const row = mounted()[0];
    let paused = false;
    const note = row.appendChild(document.createElement("audio"));
    Object.defineProperty(note, "paused", { get: () => paused });
    until(N + 100);
    expect(row.isConnected).toBe(true);
    paused = true;
    until(N + 105);
    expect(row.isConnected).toBe(false);
    expect(mounted().length).toBe(THREAD_ROWS_KEEP);
  });

  it("selected text holds its row until the selection is gone", () => {
    const { until } = chat(VIEW);
    const row = mounted()[0];
    document.getSelection()!.selectAllChildren(row);
    until(N + 100);
    expect(row.isConnected).toBe(true);
    document.getSelection()!.removeAllRanges();
    until(N + 105);
    expect(row.isConnected).toBe(false);
  });

  it("a reader scrolled up keeps every row under their eyes", () => {
    const { until, scrollTo } = chat(VIEW);
    until(N + 20);
    const top = mounted()[0].dataset.msgId;
    scrollTo(100);
    until(N + 120);
    expect(mounted()[0].dataset.msgId).toBe(top);
  });

  describe("a quote jump from the bottom", () => {
    const quoting = (from: number, to: number) => (n: number) => rows(n).map((m, i) => (i === from - 1 ? { ...m, replyToMessageId: to } : m));
    const end = () => mounted().length * ROW - VIEW;
    const jump = () => fireEvent.click(screen.getByTitle("Jump to quoted message"));
    beforeEach(() => {
      Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
    });
    afterEach(() => { delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView; });

    it("keeps a target 97 rows up mounted while the smooth scroll leaves the bottom", () => {
      const { until, scrollTo } = chat(VIEW, quoting(100, 3));
      until(100);
      jump();
      expect(mounted()[0].dataset.msgId).toBe("1");
      for (const up of [0, 20, 60, 300, 2000]) {
        scrollTo(end() - up);
        expect(mounted().some((r) => r.dataset.msgId === "3")).toBe(true);
      }
      scrollTo(end());
      expect(mounted().length).toBe(THREAD_ROWS_KEEP);
    });

    it("a message arriving before the scroll left the bottom does not hold the rows for good", () => {
      const { until, scrollTo } = chat(VIEW, quoting(100, 3));
      until(100);
      jump();
      scrollTo(end() - 40);
      expect(mounted()[0].dataset.msgId).toBe("1");
      expect(until(300)).toBeLessThanOrEqual(THREAD_ROWS_MAX + STEP);
    });

    it("a target already on screen does not hold the rows", () => {
      const { until } = chat(VIEW, quoting(100, 98));
      until(100);
      jump();
      expect(until(200)).toBeLessThanOrEqual(THREAD_ROWS_MAX + STEP);
    });
  });

  it("a screen tall enough to show the kept rows drops none", () => {
    const { until } = chat(THREAD_ROWS_KEEP * ROW);
    until(N + 60);
    expect(mounted().length).toBe(THREAD_WINDOW + 60);
  });
});
