import type { ReactNode } from "react";
import { act, useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { bindBubbleExtras, type BubbleExtrasContext } from "./ofMirrorBubbleExtras";
import { useOfPostActions } from "./ofMirrorHome";
import type { MenuMessage } from "./ofMirrorMessageMenu";
import { relay } from "./relay";

vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ accountId: "acc1", scope: { kind: "model", accountId: "acc1" }, setScope: () => {} }),
}));
vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: { preferences: { tz: "UTC" } } }),
}));
vi.mock("@/components/shell/useGrantedPages", () => ({
  useGrantedPages: () => null,
}));

const SCAN_SELECTOR = ".b-chat__message.m-from-me[data-oi-msg]";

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
    accountId: "acc1",
    storage: sessionStorage,
    message: (id) => messages.get(id),
    left: (m) => leftById[String(m.id)] ?? 0,
    unsend: vi.fn(() => null),
  };
}

describe("idle timers and ungated mirror observers", () => {
  const unbinds: (() => void)[] = [];

  beforeEach(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    makeChatDom(document);
  });

  afterEach(() => {
    while (unbinds.length) unbinds.pop()!();
    cleanup();
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.useRealTimers();
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  it("stops the 1 Hz bubble-extras interval when 0 countdowns are active, starts when one arrives, and stops again when it expires", async () => {
    vi.useFakeTimers();
    let scans = 0;
    const origQsa = document.querySelectorAll.bind(document);
    vi.spyOn(document, "querySelectorAll").mockImplementation(((selector: string) => {
      if (selector === SCAN_SELECTOR) scans += 1;
      return origQsa(selector);
    }) as typeof document.querySelectorAll);

    const left: Record<string, number> = { "501": 0, "502": 3 };
    unbinds.push(bindBubbleExtras(document, makeCtx(left)));

    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(0);

    const fresh = document.createElement("div");
    fresh.className = "b-chat__message m-from-me";
    fresh.dataset.oiMsg = "502";
    fresh.innerHTML = `<div class="b-chat__message__time">10:01</div>`;
    document.querySelector(".b-chat__messages-wrapper")!.append(fresh);
    await Promise.resolve();
    expect(fresh.querySelector('[data-oi-bubble="countdown"]')?.textContent).toBe("0:03");

    scans = 0;
    left["502"] = 2;
    vi.advanceTimersByTime(1000);
    expect(scans).toBe(1);
    expect(fresh.querySelector('[data-oi-bubble="countdown"]')?.textContent).toBe("0:02");

    left["502"] = 0;
    vi.advanceTimersByTime(1000);
    expect(fresh.querySelector('[data-oi-bubble="countdown"]')).toBeNull();

    scans = 0;
    vi.advanceTimersByTime(60_000);
    expect(scans).toBe(0);
  });

  it("updates active countdown text in place without firing childList MutationObserver cascades", async () => {
    vi.useFakeTimers();
    const left: Record<string, number> = { "501": 90 };
    unbinds.push(bindBubbleExtras(document, makeCtx(left)));

    const cd = document.querySelector('[data-oi-msg="501"] [data-oi-bubble="countdown"]')!;
    expect(cd.textContent).toBe("1:30");

    let childListMutations = 0;
    const mo = new MutationObserver((recs) => {
      for (const r of recs) if (r.type === "childList") childListMutations++;
    });
    mo.observe(document.querySelector(".b-chat__messages-wrapper")!, { childList: true, subtree: true });

    left["501"] = 89;
    vi.advanceTimersByTime(1000);
    left["501"] = 88;
    vi.advanceTimersByTime(1000);
    await Promise.resolve();
    mo.disconnect();

    expect(cd.textContent).toBe("1:28");
    expect(childListMutations).toBe(0);
  });

  it("useOfPostActions skips /posts/stats probe and body MutationObserver on non-post pages like messages/chat", async () => {
    const get = vi.spyOn(relay, "get").mockImplementation(async (path: string) => {
      if (path === "/api/of/v2/posts/stats") return { supported: true };
      if (path === "/api/of/v2/users/me") return { id: 100, name: "Model" };
      return {};
    });

    const frame = document.createElement("iframe");
    document.body.append(frame);
    const frameDoc = frame.contentDocument!;
    frameDoc.body.innerHTML = `<div class="b-chat__messages-wrapper"></div>`;

    let observed = 0;
    const OrigMO = frameDoc.defaultView!.MutationObserver;
    const origObserve = OrigMO.prototype.observe;
    const spyObserve = vi.spyOn(OrigMO.prototype, "observe").mockImplementation(function (this: MutationObserver, ...args: Parameters<MutationObserver["observe"]>) {
      observed++;
      return origObserve.apply(this, args);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const chatHook = renderHook(() => {
      const ref = useRef<HTMLIFrameElement | null>(frame);
      useOfPostActions(ref, "/of-mirror/pages/messages/chat.html");
    }, { wrapper });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(get.mock.calls.filter((c) => c[0] === "/api/of/v2/posts/stats")).toHaveLength(0);
    expect(observed).toBe(0);
    chatHook.unmount();

    const homeHook = renderHook(() => {
      const ref = useRef<HTMLIFrameElement | null>(frame);
      useOfPostActions(ref, "/of-mirror/pages/home/index.html");
    }, { wrapper });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(get.mock.calls.filter((c) => c[0] === "/api/of/v2/posts/stats")).toHaveLength(1);
    expect(observed).toBeGreaterThanOrEqual(1);
    homeHook.unmount();
    spyObserve.mockRestore();
    frame.remove();
  });
});
