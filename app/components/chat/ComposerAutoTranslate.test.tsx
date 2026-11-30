import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { fanLanguageKey } from "@/lib/fanLanguage";
import { resetTranslationsForTests } from "@/hooks/useTranslations";
import { renderWithProviders } from "@/test-utils";
import { MessageList } from "./MessageList";
import { pickSendAt, relayPost, renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { baseProps, msg } from "./messageListTestHarness";
import type { PickedTemplate } from "./TemplatePicker";

const FAN = 200000001;
const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const sendCalls = () => relayPost.mock.calls.filter(([path, body]) =>
  path === "/admin/translate" && (body as { hint?: string }).hint === "en");

type Reply = { results: Array<{ text: string; lang: string } | null> };
let pending: Array<(r?: Reply) => void> = [];
let mode: "ok" | "hold" | "fail" = "ok";

beforeEach(() => {
  resetComposerHarness();
  pending = [];
  mode = "ok";
  relayPost.mockImplementation((path: string, body?: unknown) => {
    if (path !== "/admin/translate") return Promise.resolve({});
    const { texts, target } = body as { texts: string[]; target: string };
    const reply: Reply = { results: texts.map((t) => (mode === "fail" ? null : { text: `[${target}] ${t}`, lang: "en" })) };
    if (mode === "hold") return new Promise<Reply>((r) => pending.push((override) => r(override ?? reply)));
    return Promise.resolve(reply);
  });
});
afterEach(() => {
  cleanup();
  relayPost.mockReset();
  relayPost.mockImplementation(() => Promise.resolve({}));
});

const release = () => act(async () => { pending.splice(0).forEach((r) => r()); });

describe("Composer: send replies in the Fan's language", () => {
  it("without the host's TRANSLATE_ON_SEND the draft goes out in English and the switch is hidden", async () => {
    routeRelay("/admin/settings/applied", () => ({ messaging: { ai_translation: true, translate_on_send: false } }));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello" });
    expect(sendCalls()).toEqual([]);
    await user.click(screen.getAllByRole("button", { name: "Translate" }).at(-1)!);
    expect(screen.queryByRole("switch", { name: "Send replies in the fan's language" })).toBeNull();
  });

  it("a detected German Fan: Enter asks for German with an English hint and sends the German text", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[de] hello" });
    expect(sendCalls()).toEqual([["/admin/translate", { texts: ["hello"], target: "de", hint: "en" }, { accountId: "acct-1" }]]);
    expect(textbox().value).toBe("");
  });

  it("a chosen language wins over the detected one; the Send button sends in it", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hi");
    await user.click(screen.getByRole("button", { name: "Send in Spanish" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].text).toBe("[es] hi");
  });

  it("double Enter while translating sends once; the input is read-only and Send says Translating…", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    expect(textbox()).toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: "Translating…" })).toBeDisabled();

    await act(async () => { pending.splice(0).forEach((r) => r({ results: [{ text: "hallo", lang: "en" }] })); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hallo" });
    await user.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(textbox()).not.toHaveAttribute("readonly");
  });

  it("a failed translation sends nothing and keeps the draft; Send in English sends the original", async () => {
    mode = "fail";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("Translation failed — nothing sent.");
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe("hello");

    mode = "ok";
    await user.click(within(notice).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[de] hello" });
  });

  it("Send in English after a failure sends the untranslated draft", async () => {
    mode = "fail";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await user.click(await screen.findByRole("button", { name: "Send in English" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("a draft over the translate limit is blocked with a notice instead of being cut", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.click(textbox());
    await user.paste("x".repeat(3001));
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Too long to translate");
    expect(sendCalls()).toHaveLength(0);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("with the switch off the English draft goes out untranslated", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.click(screen.getByRole("button", { name: "Translate" }));
    const popover = within(screen.getByRole("region", { name: "Translate" }));
    const sw = popover.getByRole("switch", { name: "Send replies in the fan's language" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(popover.getByRole("combobox", { name: "Fan's language" })).toHaveDisplayValue("German (detected)");
    await user.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "false");

    await user.type(textbox(), "hello");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello" });
    expect(sendCalls()).toHaveLength(0);
  });

  it("a scheduled send is translated too", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "later");
    await pickSendAt(user, 5);
    expect(screen.getByRole("button", { name: "Schedule in German" })).toBeEnabled();
    await user.click(textbox());
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].text).toBe("[de] later");
    expect(onSend.mock.calls[0][0].scheduledAt).toEqual(expect.any(String));
  });

  it("a draft changed during the fetch sends nothing", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, api } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    const script: PickedTemplate = {
      source: "local", text: "other text", displayText: "other text", mediaCount: 0, price: 0, lockedText: false,
      isWelcome: false, media: [], previews: [], taggedUsers: [],
    };
    act(() => api.current!.applyTemplate(script));
    await release();

    await waitFor(() => expect(textbox()).not.toHaveAttribute("readonly"));
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe("other text");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("a switch to another Fan during the fetch sends nothing", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });
    const { Composer } = await import("./Composer");

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    rerender(<Composer accountId="acct-1" fanId={FAN + 1} onSend={onSend} detectedLanguage="de" />);
    await release();

    await new Promise((r) => setTimeout(r, 0));
    expect(onSend).not.toHaveBeenCalled();
  });

  it("media-only sends never ask for a translation", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.click(screen.getByRole("button", { name: "Vault" }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].text).toBe("");
    expect(sendCalls()).toHaveLength(0);
  });
});

describe("MessageList: the Fan's detected language", () => {
  it("comes from the Fan's own translated messages only, and never becomes the thread's translate hint", async () => {
    resetTranslationsForTests();
    localStorage.setItem("chatterly:translate-en", "1");
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `EN ${t}`, lang: t.startsWith("fan") ? "de" : "es" })) }
      : {}));
    const onFanLanguage = vi.fn();
    const fan = (id: number) => msg({ id, text: `fan says ${id}`, fromUser: { id: 42 } });
    const creator = (id: number) => msg({ id, text: `creator says ${id}`, fromUser: { id: 555 } });
    const thread = (messages: ReturnType<typeof msg>[]) => (
      <MessageList {...baseProps} fanId={FAN} ownerUserId={555} messages={messages} onFanLanguage={onFanLanguage} />
    );
    const { rerender } = renderWithProviders(thread([creator(1), creator(2), creator(3), fan(4), fan(5)]));
    await waitFor(() => expect(relayPost).toHaveBeenCalled());
    await act(async () => {});
    expect(onFanLanguage).not.toHaveBeenCalledWith("es");
    expect(onFanLanguage).not.toHaveBeenCalledWith("de");

    rerender(thread([creator(1), creator(2), creator(3), fan(4), fan(5), fan(6)]));
    await waitFor(() => expect(onFanLanguage).toHaveBeenLastCalledWith("de"));
    const bodies = relayPost.mock.calls.filter(([p]) => p === "/admin/translate").map(([, b]) => b as { hint?: string });
    expect(bodies.every((b) => b.hint === undefined)).toBe(true);
  });
});
