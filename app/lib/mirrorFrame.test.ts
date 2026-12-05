import { afterEach, describe, expect, it, vi } from "vitest";

import { onFrameReady, routeFrameLinks, withCreator } from "./mirrorFrame";

describe("withCreator", () => {
  it.each([
    ["/fansly-manager/home", "B", "/fansly-manager/home?creator=B"],
    ["/fansly-manager/home?creator=A", "B", "/fansly-manager/home?creator=A"],
    ["/fansly-manager/lists/list?tab=2", "B", "/fansly-manager/lists/list?tab=2&creator=B"],
    ["/fansly-manager/settings#privacy", "B", "/fansly-manager/settings?creator=B#privacy"],
    ["/fansly-manager/settings?tab=2#privacy", "a b", "/fansly-manager/settings?tab=2&creator=a%20b#privacy"],
    ["/fansly-manager/home?tab=2#x", null, "/fansly-manager/home?tab=2#x"],
  ])("%s with %s is %s", (href, creator, out) => {
    expect(withCreator(href, creator)).toBe(out);
  });
});

describe("onFrameReady", () => {
  afterEach(() => vi.useRealTimers());

  it("a click on the frame's next document lands on the handler once it shows, before its load event, and not after stop", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    let shown = document.implementation.createHTMLDocument("");
    const frame = new EventTarget() as HTMLIFrameElement;
    Object.defineProperty(frame, "contentDocument", { get: () => shown });
    const landed: Document[] = [];
    const stop = onFrameReady(frame, (doc) => {
      const on = () => landed.push(doc);
      doc.addEventListener("click", on);
      return () => doc.removeEventListener("click", on);
    });
    const next = new DOMParser().parseFromString('<a href="/fansly-manager/profile">x</a>', "text/html");
    Object.defineProperty(next, "readyState", { value: "interactive" });
    shown = next;
    vi.advanceTimersToNextFrame();
    const click = () => next.querySelector("a")!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    click();
    expect(landed).toEqual([next]);
    stop();
    click();
    expect(landed).toEqual([next]);
  });

  it("binds a reloaded document in the same frame before load", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const frame = document.body.appendChild(document.createElement("iframe"));
    const first = frame.contentDocument!;
    Object.defineProperty(first, "URL", { value: "http://localhost/fansly-mirror/first" });
    Object.defineProperty(first, "readyState", { value: "complete" });
    let shown = first;
    Object.defineProperty(frame, "contentDocument", { get: () => shown });
    const ready = vi.fn();
    const stop = onFrameReady(frame, ready);
    frame.contentWindow!.dispatchEvent(new Event("pagehide"));
    vi.advanceTimersToNextFrame();
    shown = new DOMParser().parseFromString("<p>Reloaded</p>", "text/html");
    Object.defineProperty(shown, "readyState", { value: "interactive" });
    vi.advanceTimersToNextFrame();
    expect(ready.mock.calls).toEqual([[first], [shown]]);
    stop();
    frame.remove();
  });

  it("stops polling when the frame loses its document after pagehide", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const frame = document.body.appendChild(document.createElement("iframe"));
    const first = frame.contentDocument!;
    Object.defineProperty(first, "URL", { value: "http://localhost/fansly-mirror/first" });
    Object.defineProperty(first, "readyState", { value: "complete" });
    let shown: Document | null = first;
    Object.defineProperty(frame, "contentDocument", { get: () => shown });
    const release = vi.fn();
    const stop = onFrameReady(frame, () => release);
    try {
      frame.contentWindow!.dispatchEvent(new Event("pagehide"));
      expect(vi.getTimerCount()).toBe(1);
      shown = null;
      vi.advanceTimersToNextFrame();
      expect(vi.getTimerCount()).toBe(0);
      expect(release).toHaveBeenCalledOnce();
    } finally {
      stop();
      frame.remove();
    }
  });

  it("a document first shown while loading gets the hook again once parsed, and never after stop", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const loading = document.implementation.createHTMLDocument("");
    Object.defineProperty(loading, "readyState", { value: "loading" });
    const frame = new EventTarget() as HTMLIFrameElement;
    Object.defineProperty(frame, "contentDocument", { get: () => loading });
    const calls: string[] = [];
    const stopA = onFrameReady(frame, () => void calls.push("a"));
    const stopB = onFrameReady(frame, () => void calls.push("b"));
    stopB();
    loading.dispatchEvent(new Event("DOMContentLoaded"));
    expect(calls).toEqual(["a", "b", "a"]);
    stopA();
  });
});

describe("routeFrameLinks", () => {
  const PAGE = '<a class="go" href="/x-manager/lists/list?tab=2#top">a</a><a class="hash" href="#">b</a><a class="out" href="/x-mirror/s.css">c</a><a class="ext" href="https://example.invalid/x">d</a>';
  const doc = () => new DOMParser().parseFromString(PAGE, "text/html");
  const href = (d: Document, sel: string) => d.querySelector(sel)!.getAttribute("href");
  const click = (d: Document, sel: string, init: MouseEventInit = {}) => {
    const ev = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0, ...init });
    d.querySelector(sel)!.dispatchEvent(ev);
    return ev.defaultPrevented;
  };

  it("manager links carry the creator once, even when run again; # and other links keep their href", () => {
    const d = doc();
    routeFrameLinks(d, "/x-manager/", "fb", () => {});
    routeFrameLinks(d, "/x-manager/", "fb", () => {});
    expect(href(d, ".go")).toBe("/x-manager/lists/list?tab=2&creator=fb#top");
    expect(href(d, ".hash")).toBe("#");
    expect(href(d, ".out")).toBe("/x-mirror/s.css");
    expect(href(d, ".ext")).toBe("https://example.invalid/x");
  });

  it.each([
    ["a plain manager-link click goes through the router", ".go", {}, true, ["/x-manager/lists/list?tab=2&creator=fb#top"]],
    ["# does nothing", ".hash", {}, true, []],
    ["a modified click is left to the browser", ".go", { metaKey: true }, false, []],
    ["a middle click is left to the browser", ".go", { button: 1 }, false, []],
    ["a non-manager link is left to the browser", ".out", {}, false, []],
  ] as const)("%s", (_name, sel, init, prevented, pushed) => {
    const d = doc();
    const got: string[] = [];
    const stop = routeFrameLinks(d, "/x-manager/", "fb", (h) => got.push(h));
    expect(click(d, sel, init)).toBe(prevented);
    expect(got).toEqual(pushed);
    stop();
    expect(click(d, ".go")).toBe(false);
  });

  it("a manager link inside nested open shadow roots carries the creator and its click goes through the router", () => {
    const d = doc();
    const outer = d.body.appendChild(d.createElement("x-outer")).attachShadow({ mode: "open" });
    const inner = outer.appendChild(d.createElement("x-inner")).attachShadow({ mode: "open" });
    inner.innerHTML = '<a href="/x-manager/chat"><span class="in">go</span></a>';
    const got: string[] = [];
    routeFrameLinks(d, "/x-manager/", "fb", (h) => got.push(h));
    expect(inner.querySelector("a")!.getAttribute("href")).toBe("/x-manager/chat?creator=fb");
    const ev = new MouseEvent("click", { bubbles: true, composed: true, cancelable: true, button: 0 });
    inner.querySelector(".in")!.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
    expect(got).toEqual(["/x-manager/chat?creator=fb"]);
  });
});
