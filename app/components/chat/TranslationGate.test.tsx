import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

let session: "chatter" | "owner" = "chatter";
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: session === "owner" ? { username: "fixture-owner" } : null }),
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ChatterContext")>()),
  useOptionalChatter: () => ({ chatter: { username: "fixture-chatter" } }),
}));

import { renderWithProviders } from "@/test-utils";
import { APPLIED_SETTINGS_KEY, type AppliedSettings } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";
import { readTranslateMode } from "@/hooks/useTranslateMode";
import { fanLanguageKey } from "@/lib/fanLanguage";
import { resetTranslationsForTests } from "@/hooks/useTranslations";
import { MessageList } from "@/components/chat/MessageList";
import {
  relayGet, relayPost, renderComposer, resetComposerHarness, routeRelay, tooltipOf,
} from "./composerTestHarness";
import { baseProps, bubbleBox, msg } from "./messageListTestHarness";

const STORAGE_KEY = "chatterly:translate-en";
const TURNED_OFF = "Translation is off for this Creator";

let aiTranslation = false;
let manualOnly = false;
const applied = (): AppliedSettings => ({
  preferences: { tz: null, report_tz: null, week_start: "monday" },
  messaging: { ai_translation: aiTranslation, ...(manualOnly ? { manual_only: true } : {}) },
  permissions: { enforced: false, pages: null, scope: "all" },
  flags: NO_FLAGS,
});
let heldApplied: Promise<AppliedSettings> | null = null;

const translateCalls = () => relayPost.mock.calls.filter(([path]) => path === "/admin/translate");
const settle = () => act(() => new Promise((r) => setTimeout(r, 30)));

beforeEach(() => {
  resetComposerHarness();
  session = "chatter";
  aiTranslation = false;
  manualOnly = false;
  heldApplied = null;
  routeRelay("/admin/settings/applied", () => heldApplied ?? applied());
  localStorage.setItem(STORAGE_KEY, "1");
  window.dispatchEvent(new Event("storage"));
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  window.dispatchEvent(new Event("storage"));
});

const translateButton = () => screen.getByRole("button", { name: "Translation" });

describe("the Composer's Translation button", () => {
  it("is disabled with the tooltip while the Agency's AI translation is off, and enabled once it is on; the stored reading mode is untouched", async () => {
    const { queryClient } = await renderComposer({ fanId: 200000001 });
    await waitFor(() => expect(translateButton()).toBeDisabled());
    expect(tooltipOf(translateButton())).toBe(TURNED_OFF);
    expect(relayGet.mock.calls.find(([p]) => p === "/admin/settings/applied")?.[1]?.accountId).toBe("acct-1");

    aiTranslation = true;
    await act(() => queryClient.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY }));
    await waitFor(() => expect(translateButton()).toBeEnabled());
    expect(tooltipOf(translateButton())).not.toBe(TURNED_OFF);
    expect(readTranslateMode()).toBe(true);
    expect(localStorage.getItem(STORAGE_KEY)).toBe("1");
  });

  it("offers no outbound translation while the Agency's AI translation is off: no strip for a Fan with a language", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", 200000001), "es");
    await renderComposer({ fanId: 200000001 });
    await waitFor(() => expect(translateButton()).toBeDisabled());
    expect(screen.queryByRole("region", { name: "Translate my message" })).toBeNull();
  });

  it("is disabled until the chatter's Applied read answers, then follows the answer", async () => {
    let answer: (a: AppliedSettings) => void = () => {};
    heldApplied = new Promise<AppliedSettings>((r) => { answer = r; });
    await renderComposer({ fanId: 200000001 });
    await settle();
    expect(translateButton()).toBeDisabled();

    aiTranslation = true;
    await act(async () => answer(applied()));
    await waitFor(() => expect(translateButton()).toBeEnabled());
  });

  it("locks an owner session too while the Applied read says translation is off for the Creator in scope", async () => {
    session = "owner";
    const { queryClient } = await renderComposer({ fanId: 200000001 });
    await waitFor(() => expect(translateButton()).toBeDisabled());
    expect(tooltipOf(translateButton())).toBe(TURNED_OFF);
    expect(relayGet.mock.calls.find(([p]) => p === "/admin/settings/applied")?.[1]?.accountId).toBe("acct-1");

    aiTranslation = true;
    await act(() => queryClient.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY }));
    await waitFor(() => expect(translateButton()).toBeEnabled());
  });
});

describe("the thread's translate requests", () => {
  const fanText = "gate check hola amiga";
  const thread = () => (
    <MessageList {...baseProps} ownerUserId={555} messages={[msg({ id: 501, text: fanText, fromUser: { id: 42 } })]} />
  );

  it("sends none while the Agency's AI translation is off and offers no per-bubble Translate; turned back on, the stored mode translates for the Creator in scope", async () => {
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `EN ${t}`, lang: "es" })) } : {}));
    const { container, queryClient } = renderWithProviders(thread());
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => p === "/admin/settings/applied")).toBe(true));
    await settle();
    expect(translateCalls()).toEqual([]);
    expect(within(container).queryByRole("button", { name: "Translate" })).toBeNull();
    expect(within(container).queryByRole("button", { name: "Show original" })).toBeNull();
    expect(bubbleBox(container, 501).textContent).toContain(fanText);
    expect(localStorage.getItem(STORAGE_KEY)).toBe("1");

    aiTranslation = true;
    await act(() => queryClient.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY }));
    await waitFor(() => expect(bubbleBox(container, 501).textContent).toContain(`EN ${fanText}`));
    expect(translateCalls()).toEqual([["/admin/translate", { texts: [fanText], target: "en" }, { accountId: "acct1" }]]);
  });

  it("with only the Creator's auto-translate off, sends nothing by itself but a per-bubble Translate click translates that message", async () => {
    manualOnly = true;
    resetTranslationsForTests();
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `EN ${t}`, lang: "es" })) } : {}));
    const { container } = renderWithProviders(thread());
    const button = await within(container).findByRole("button", { name: "Translate" });
    await settle();
    expect(translateCalls()).toEqual([]);

    await act(async () => button.click());
    await waitFor(() => expect(bubbleBox(container, 501).textContent).toContain(`EN ${fanText}`));
    expect(translateCalls()).toEqual([["/admin/translate", { texts: [fanText], target: "en", manual: true }, { accountId: "acct1" }]]);
  });

  it("an auto read refused before the Creator's auto-translate turned off does not swallow the first per-bubble click", async () => {
    aiTranslation = true;
    resetTranslationsForTests();
    relayPost.mockImplementation((path: string, body?: unknown) => {
      if (path !== "/admin/translate") return Promise.resolve({});
      if (!(body as { manual?: boolean }).manual) return Promise.reject(new Error("403 Translation is off for this Creator"));
      return Promise.resolve({ results: (body as { texts: string[] }).texts.map((t) => ({ text: `EN ${t}`, lang: "es" })) });
    });
    const { container, queryClient } = renderWithProviders(thread());
    await waitFor(() => expect(translateCalls()).toHaveLength(1));
    await settle();

    aiTranslation = false;
    manualOnly = true;
    await act(() => queryClient.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY }));
    const button = await within(container).findByRole("button", { name: "Translate" });
    await waitFor(() => expect(button).not.toHaveAttribute("aria-pressed", "true"));
    await act(async () => button.click());
    await waitFor(() => expect(bubbleBox(container, 501).textContent).toContain(`EN ${fanText}`));
    expect(translateCalls().at(-1)).toEqual(["/admin/translate", { texts: [fanText], target: "en", manual: true }, { accountId: "acct1" }]);
  });
});
