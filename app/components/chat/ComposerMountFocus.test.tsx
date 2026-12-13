import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { PHONE } from "@/hooks/useIsDesktop";
import { renderComposer, resetComposerHarness } from "./composerTestHarness";

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

function stubMatchMedia(matching: string[]) {
  const set = new Set(matching);
  vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
    matches: set.has(query),
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })));
}

beforeEach(() => resetComposerHarness());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Composer mount focus: desktop vs phone", () => {
  it("focuses the message input on mount on desktop", async () => {
    stubMatchMedia(["(min-width: 1024px)", "(pointer: fine)"]);
    await renderComposer({ fanId: 601 });
    expect(document.activeElement).toBe(textbox());
  });

  it("does not focus the message input on mount on a phone viewport", async () => {
    stubMatchMedia([PHONE]);
    await renderComposer({ fanId: 602 });
    expect(document.activeElement).not.toBe(textbox());
  });

  it("does not focus the message input on mount on a touch / coarse-pointer device", async () => {
    stubMatchMedia(["(pointer: coarse)"]);
    await renderComposer({ fanId: 603 });
    expect(document.activeElement).not.toBe(textbox());
  });

  it("focuses the message input on mount in a narrow desktop window with a fine pointer", async () => {
    stubMatchMedia([PHONE, "(pointer: fine)"]);
    await renderComposer({ fanId: 604 });
    expect(document.activeElement).toBe(textbox());
  });
});
