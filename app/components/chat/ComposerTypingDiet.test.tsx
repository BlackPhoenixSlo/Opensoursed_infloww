import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

const counts = vi.hoisted(() => ({ scans: 0, toolbar: 0, buttonRow: 0, quickRow: 0, reminder: 0, outbound: 0 }));
vi.mock("@/lib/sensitiveWords", async (orig) => {
  const actual = await orig<typeof import("@/lib/sensitiveWords")>();
  return {
    ...actual,
    matchSensitiveWords: (...args: Parameters<typeof actual.matchSensitiveWords>) => {
      counts.scans++;
      return actual.matchSensitiveWords(...args);
    },
  };
});
vi.mock("lucide-react", async (orig) => {
  const actual = await orig<typeof import("lucide-react")>();
  const counted = (Icon: typeof actual.Languages, key: "toolbar" | "buttonRow") =>
    function CountedIcon(props: React.ComponentProps<typeof actual.Languages>) {
      counts[key]++;
      return <Icon {...props} />;
    };
  return { ...actual, Languages: counted(actual.Languages, "toolbar"), CircleDollarSign: counted(actual.CircleDollarSign, "buttonRow") };
});
vi.mock("./EmojiFavourites", async (orig) => {
  const actual = await orig<typeof import("./EmojiFavourites")>();
  return {
    ...actual,
    QuickEmojiRow: (props: Parameters<typeof actual.QuickEmojiRow>[0]) => {
      counts.quickRow++;
      return actual.QuickEmojiRow(props);
    },
  };
});
vi.mock("./TimedMessagePopover", async (orig) => {
  const actual = await orig<typeof import("./TimedMessagePopover")>();
  const OrigReminder = actual.TimedReminderNotice;
  return {
    ...actual,
    TimedReminderNotice: (props: React.ComponentProps<typeof OrigReminder>) => {
      counts.reminder++;
      return <OrigReminder {...props} />;
    },
  };
});
vi.mock("./OutboundTranslation", async (orig) => {
  const actual = await orig<typeof import("./OutboundTranslation")>();
  const OrigStrip = actual.OutboundTranslationStrip;
  return {
    ...actual,
    OutboundTranslationStrip: (props: React.ComponentProps<typeof OrigStrip>) => {
      counts.outbound++;
      return <OrigStrip {...props} />;
    },
  };
});

import { renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/sensitive-words", () => ({ words: ["venmo", "cash app"] }));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  cleanup();
});

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

async function settledComposer(props: Parameters<typeof renderComposer>[0] = {}) {
  const r = await renderComposer(props);
  await screen.findByRole("toolbar", { name: "Composer toolbar" });
  await act(async () => { await new Promise((ok) => setTimeout(ok, 50)); });
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame", "Date"] });
  vi.stubGlobal("jest", { advanceTimersByTime: (ms: number) => vi.advanceTimersByTime(ms) });
  const user = userEvent.setup({ delay: null });
  counts.scans = 0;
  counts.toolbar = 0;
  counts.buttonRow = 0;
  counts.quickRow = 0;
  counts.reminder = 0;
  counts.outbound = 0;
  return { ...r, user };
}

describe("Composer: per-keystroke work", () => {
  it("typing 20 characters scans sensitive words at most once and keeps the toolbars still", async () => {
    const { user } = await settledComposer();
    const heightSet = vi.spyOn(textbox().style, "height", "set");

    await user.type(textbox(), "abcdefghijklmnopqrst");
    const during = { scans: counts.scans, toolbar: counts.toolbar, buttonRow: counts.buttonRow, quickRow: counts.quickRow, heights: heightSet.mock.calls.length };
    await act(async () => { vi.advanceTimersByTime(200); });

    expect(textbox().value).toBe("abcdefghijklmnopqrst");
    expect(during.scans).toBeLessThanOrEqual(1);
    expect(during.toolbar).toBeLessThanOrEqual(2);
    expect(during.buttonRow).toBeLessThanOrEqual(2);
    expect(during.quickRow).toBeLessThanOrEqual(2);
    expect(during.heights).toBe(0);
    expect(heightSet.mock.calls.length).toBeLessThanOrEqual(2);
  });

  it("leaves textarea height to CSS where field-sizing works, so no keystroke forces a layout", async () => {
    vi.stubGlobal("CSS", { supports: (prop: string, value: string) => prop === "field-sizing" && value === "content" });
    const { user } = await settledComposer();
    const heightSet = vi.spyOn(textbox().style, "height", "set");
    await user.type(textbox(), "abc{Enter}");
    await act(async () => { vi.advanceTimersByTime(200); });
    expect(textbox().className).toContain("[field-sizing:content]");
    expect(heightSet).not.toHaveBeenCalled();
  });

  it("shows the warning once typing pauses and drops it at once when cleared", async () => {
    const { user } = await settledComposer();
    await user.type(textbox(), "pay me on venmo");
    await act(async () => { vi.advanceTimersByTime(200); });
    expect(screen.getByRole("alert").textContent).toBe("Input contains prohibited language: [venmo]");

    await user.clear(textbox());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("clearing the box mid-burst drops the warning before the scan delay ends", async () => {
    const { user } = await settledComposer();
    await user.type(textbox(), "pay me on venmo");
    await act(async () => { vi.advanceTimersByTime(200); });
    await user.type(textbox(), " now");
    expect(screen.getByRole("alert")).toBeTruthy();
    await user.clear(textbox());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Enter right after typing a listed word still sends it with the warning rule unchanged", async () => {
    const { user, onSend } = await settledComposer();
    await user.type(textbox(), "venmo{Enter}");
    await act(async () => { vi.advanceTimersByTime(200); });
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0][0].text).toBe("venmo");
  });

  it("NKP guard: steady-state keystrokes re-render only the input with zero storage or layout reads", async () => {
    vi.stubGlobal("CSS", { supports: (prop: string, value: string) => prop === "field-sizing" && value === "content" });
    const { user } = await settledComposer();
    await user.type(textbox(), "a");
    counts.reminder = 0;
    counts.outbound = 0;
    counts.toolbar = 0;
    counts.buttonRow = 0;
    counts.scans = 0;
    const lsGet = vi.spyOn(Storage.prototype, "getItem");
    const lsSet = vi.spyOn(Storage.prototype, "setItem");
    const rectSpy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect");
    const scrollHeightSpy = vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get");

    await user.type(textbox(), "bcdefghijklmnopqrstu");

    expect(textbox().value).toBe("abcdefghijklmnopqrstu");
    expect(counts.reminder).toBe(0);
    expect(counts.outbound).toBe(0);
    expect(counts.toolbar).toBe(0);
    expect(counts.buttonRow).toBe(0);
    expect(counts.scans).toBe(0);
    expect(lsGet).not.toHaveBeenCalled();
    expect(lsSet).not.toHaveBeenCalled();
    expect(rectSpy).not.toHaveBeenCalled();
    expect(scrollHeightSpy).not.toHaveBeenCalled();
  });
});
