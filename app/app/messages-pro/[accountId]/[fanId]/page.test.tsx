import { afterEach, describe, expect, it, vi } from "vitest";

const preloadFanList = vi.fn();
const primeChatSurface = vi.fn();

vi.mock("@/components/chat/ChatSurface", () => ({}));
vi.mock("@/components/chat/LazyChatSurface", () => ({ primeChatSurface }));
vi.mock("@/components/chat/LazyFanList", () => ({ preloadFanList }));
vi.mock("@/components/chat/MessagesPro", () => ({ MessagesPro: () => null }));
vi.mock("@/contexts/ModelGroupContext", () => ({ ModelGroupProvider: ({ children }: { children: unknown }) => children }));

function stubViewport(desktop: boolean) {
  vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
    matches: desktop && query.includes("1024px"),
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })));
}

describe("NCS chat deep-link FanList desktop preload guard", () => {
  afterEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
    preloadFanList.mockClear();
    primeChatSurface.mockClear();
  });

  it("preloads FanListPane at module eval on desktop viewports", async () => {
    stubViewport(true);
    await import("./page");
    expect(primeChatSurface).toHaveBeenCalledTimes(1);
    expect(preloadFanList).toHaveBeenCalledTimes(1);
  });

  it("does not preload FanListPane at module eval on phone viewports", async () => {
    stubViewport(false);
    await import("./page");
    expect(primeChatSurface).toHaveBeenCalledTimes(1);
    expect(preloadFanList).not.toHaveBeenCalled();
  });
});
