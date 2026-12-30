import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, renderHook } from "@testing-library/react";

const translateMock = vi.hoisted(() => ({
  reading: false,
  sendAllowed: false,
  post: vi.fn(),
}));

vi.mock("@/lib/relay", () => ({ relay: { post: (...a: unknown[]) => translateMock.post(...a) } }));
vi.mock("@/hooks/useTranslateMode", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useTranslateMode")>()),
  useEffectiveTranslateMode: () => ({ on: translateMock.reading, manual: false }),
  useTranslateTarget: () => ["en", vi.fn()],
}));
vi.mock("@/lib/appliedSettings", async (orig) => ({
  ...(await orig<typeof import("@/lib/appliedSettings")>()),
  useTranslateOnSend: () => translateMock.sendAllowed,
}));
vi.mock("@/hooks/useEmployeeKey", () => ({ usePrincipalId: () => "owner-1", useEmployeeKey: () => "owner-1" }));

import { DETECT_LAST } from "@/lib/fanLanguage";
import * as format from "@/lib/format";
import { ofPlainText } from "@/lib/ofRichText";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { resetTranslationsForTests, translationScopeCountForTests, useTranslations } from "@/hooks/useTranslations";
import { BubbleTimeRow } from "./BubbleMeta";
import { fanRowPreview } from "./fanRowPreview";
import { useDetectedFanLanguage } from "./useDetectedFanLanguage";

beforeEach(() => {
  localStorage.clear();
  resetTranslationsForTests();
  translateMock.reading = false;
  translateMock.sendAllowed = false;
  translateMock.post.mockReset();
  translateMock.post.mockResolvedValue({ results: [] });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("NKP3 guard: thread switch & send hot path", () => {
  it("ofPlainText skips regex scans on plain messages without < or & while still decoding HTML and entities", () => {
    const matchAllSpy = vi.spyOn(String.prototype, "matchAll");
    const replaceSpy = vi.spyOn(String.prototype, "replace");

    const plain = ofPlainText("  hey babe thinking about you today  ");
    const matchAllCount = matchAllSpy.mock.calls.length;
    const replaceCount = replaceSpy.mock.calls.length;
    matchAllSpy.mockRestore();
    replaceSpy.mockRestore();

    expect(plain).toBe("hey babe thinking about you today");
    expect(matchAllCount).toBe(0);
    expect(replaceCount).toBe(0);

    expect(ofPlainText("Tom &amp; Jerry")).toBe("Tom & Jerry");
    expect(ofPlainText("<p>Hi <strong>babe</strong> &amp; welcome</p>")).toBe("Hi babe & welcome");
  });

  it("fanRowPreview parses HTML lastMessage once per row instead of twice", () => {
    const chat = {
      __accountId: "100",
      withUser: { id: 200, name: "Fan" },
      lastMessage: {
        id: 1,
        text: "<p>Line one</p><p>Line two</p>",
        fromUser: { id: 200, name: "Fan" },
        createdAt: "2026-12-20T12:00:00Z",
        isFree: true,
        price: 0,
      },
    } as unknown as OFChatItem;

    const matchAllSpy = vi.spyOn(String.prototype, "matchAll");
    const out = fanRowPreview(chat, { typing: false, draft: "", selected: false });
    const parses = matchAllSpy.mock.calls.length;
    matchAllSpy.mockRestore();

    expect(out.text).toBe("Line one Line two");
    expect(out.title).toBe("Line one\nLine two");
    expect(parses).toBe(1);
  });

  it("useTranslations skips scope creation when disabled across many bubbles", () => {
    function Bubbles() {
      for (let i = 0; i < 60; i++) {
        useTranslations([], false, "100", null, 200 + i, "en", true);
      }
      return null;
    }
    render(<Bubbles />);
    expect(translationScopeCountForTests()).toBe(0);
  });

  it("useDetectedFanLanguage skips message scans when off and reads only the tail on a 5000-msg whale when on", () => {
    let textReads = 0;
    const messages: OFMessage[] = Array.from({ length: 5000 }, (_, i) => {
      const m = {
        id: i + 1,
        fromUser: { id: i % 2 === 0 ? 200 : 100, name: "u" },
        createdAt: "2026-12-20T12:00:00Z",
        media: [],
      } as unknown as OFMessage;
      Object.defineProperty(m, "text", {
        enumerable: true,
        get() {
          textReads++;
          return `msg ${i}`;
        },
      });
      return m;
    });

    const off = renderHook(() => useDetectedFanLanguage(messages, 100, "100", 200));
    expect(off.result.current.language).toBeNull();
    expect(textReads).toBe(0);
    off.unmount();

    translateMock.sendAllowed = true;
    textReads = 0;
    const on = renderHook(() => useDetectedFanLanguage(messages, 100, "100", 200));
    expect(on.result.current.detecting).toBe(true);
    expect(textReads).toBeLessThanOrEqual(DETECT_LAST * 6);
    on.unmount();
  });

  it("BubbleTimeRow formats createdAt once per render instead of calling clockTime twice", () => {
    const spy = vi.spyOn(format, "clockTime");
    render(
      <BubbleTimeRow
        side="right"
        createdAt="2026-12-20T14:30:00Z"
        scheduled={false}
        receipt="delivered"
      />,
    );
    expect(spy).toHaveBeenCalledTimes(1);
  });
});
