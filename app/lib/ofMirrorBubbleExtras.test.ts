import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { bindBubbleExtras, type BubbleExtrasContext } from "./ofMirrorBubbleExtras";
import type { MenuMessage } from "./ofMirrorMessageMenu";

const SCAN_SELECTOR = ".b-chat__message.m-from-me[data-oi-msg]";

function setVisibility(target: Document, state: DocumentVisibilityState) {
  Object.defineProperty(target, "visibilityState", {
    configurable: true,
    value: state,
  });
  target.dispatchEvent(new Event("visibilitychange"));
}

function makeChatDom(doc: Document, ids: string[] = ["501"]) {
  doc.body.innerHTML = `<div class="b-chat__messages-wrapper">${ids
    .map((id) => `<div class="b-chat__message m-from-me" data-oi-msg="${id}"><div class="b-chat__message__time">10:00</div></div>`)
    .join("")}</div>`;
}

function makeCtx(leftById: Record<string, number>): BubbleExtrasContext {
  const messages = new Map<string, MenuMessage>(
    Object.keys(leftById).map((id) => [
      id,
      { id: Number(id), text: "hi", price: 10, fromUser: { id: 1 } } as MenuMessage,
    ]),
  );
  return {
    chat: "2006",
    accountId: "acc",
    storage: sessionStorage,
    message: (id) => messages.get(id),
    left: (m) => leftById[String(m.id)] ?? 0,
    unsend: vi.fn(() => null),
  };
}

describe("bindBubbleExtras visibility gating (NBL #15 / C41)", () => {
  const unbinds: (() => void)[] = [];

  beforeEach(() => {
    vi.useFakeTimers();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    makeChatDom(document);
  });

  afterEach(() => {
    while (unbinds.length) unbinds.pop()!();
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.useRealTimers();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
  });

  it("scans 60/min visible, 0/min hidden, catches up immediately on visible, and cleans up on unbind", () => {
    let scans = 0;
    const origQsa = document.querySelectorAll.bind(document);
    vi.spyOn(document, "querySelectorAll").mockImplementation(((selector: string) => {
      if (selector === SCAN_SELECTOR) scans += 1;
      return origQsa(selector);
    }) as typeof document.querySelectorAll);

    const addVis = vi.spyOn(document, "addEventListener");
    const removeVis = vi.spyOn(document, "removeEventListener");

    const left: Record<string, number> = { "501": 90 };
    const unbind = bindBubbleExtras(document, makeCtx(left));
    unbinds.push(unbind);

    expect(document.querySelector('[data-oi-msg="501"] [data-oi-bubble="countdown"]')?.textContent).toBe("1:30");

    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(60);

    setVisibility(document, "hidden");
    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(0);

    left["501"] = 30;
    scans = 0;
    setVisibility(document, "visible");
    expect(scans).toBe(1);
    expect(document.querySelector('[data-oi-msg="501"] [data-oi-bubble="countdown"]')?.textContent).toBe("0:30");

    scans = 0;
    vi.advanceTimersByTime(1000);
    expect(scans).toBe(1);

    unbinds.pop()!();
    scans = 0;
    vi.advanceTimersByTime(60_000);
    setVisibility(document, "hidden");
    setVisibility(document, "visible");
    expect(scans).toBe(0);
    expect(addVis.mock.calls.filter(([t]) => t === "visibilitychange")).toHaveLength(1);
    expect(removeVis.mock.calls.filter(([t]) => t === "visibilitychange")).toHaveLength(1);
  });

  it("does not scan or start interval when bound while hidden, then catches up on visible", () => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });

    let scans = 0;
    const origQsa = document.querySelectorAll.bind(document);
    vi.spyOn(document, "querySelectorAll").mockImplementation(((selector: string) => {
      if (selector === SCAN_SELECTOR) scans += 1;
      return origQsa(selector);
    }) as typeof document.querySelectorAll);

    const left: Record<string, number> = { "501": 75 };
    unbinds.push(bindBubbleExtras(document, makeCtx(left)));

    vi.advanceTimersByTime(45_000);
    expect(scans).toBe(0);

    left["501"] = 30;
    setVisibility(document, "visible");
    expect(scans).toBe(1);
    expect(document.querySelector('[data-oi-msg="501"] [data-oi-bubble="countdown"]')?.textContent).toBe("0:30");

    vi.advanceTimersByTime(1000);
    expect(scans).toBe(2);
  });

  it("gates an iframe mirror document when the host document hides and shows", () => {
    const frame = document.createElement("iframe");
    document.body.append(frame);
    const frameDoc = frame.contentDocument!;
    makeChatDom(frameDoc, ["501"]);

    let scans = 0;
    const origQsa = frameDoc.querySelectorAll.bind(frameDoc);
    vi.spyOn(frameDoc, "querySelectorAll").mockImplementation(((selector: string) => {
      if (selector === SCAN_SELECTOR) scans += 1;
      return origQsa(selector);
    }) as typeof frameDoc.querySelectorAll);

    const left: Record<string, number> = { "501": 90 };
    const unbind = bindBubbleExtras(frameDoc, makeCtx(left));
    unbinds.push(unbind);

    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(60);

    setVisibility(document, "hidden");
    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(0);

    left["501"] = 25;
    scans = 0;
    setVisibility(document, "visible");
    setVisibility(frameDoc, "visible");
    expect(scans).toBe(1);
    expect(frameDoc.querySelector('[data-oi-msg="501"] [data-oi-bubble="countdown"]')?.textContent).toBe("0:25");

    unbinds.pop()!();
    frame.remove();
  });

  it("skips MutationObserver scans while hidden and draws appended bubbles on visible catch-up", async () => {
    let scans = 0;
    const origQsa = document.querySelectorAll.bind(document);
    vi.spyOn(document, "querySelectorAll").mockImplementation(((selector: string) => {
      if (selector === SCAN_SELECTOR) scans += 1;
      return origQsa(selector);
    }) as typeof document.querySelectorAll);

    const left: Record<string, number> = { "501": 90, "502": 45 };
    unbinds.push(bindBubbleExtras(document, makeCtx(left)));

    setVisibility(document, "hidden");
    scans = 0;
    const extra = document.createElement("div");
    extra.className = "b-chat__message m-from-me";
    extra.dataset.oiMsg = "502";
    extra.innerHTML = `<div class="b-chat__message__time">10:01</div>`;
    document.querySelector(".b-chat__messages-wrapper")!.append(extra);
    await Promise.resolve();
    expect(scans).toBe(0);
    expect(extra.querySelector('[data-oi-bubble="countdown"]')).toBeNull();

    setVisibility(document, "visible");
    expect(scans).toBe(1);
    expect(extra.querySelector('[data-oi-bubble="countdown"]')?.textContent).toBe("0:45");
  });
});
