import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { fanLanguageKey, REMEMBERED_FAN_LANGUAGES_KEY } from "@/lib/fanLanguage";
import { readChatDraft } from "@/lib/chatDrafts";
import { resetTranslationsForTests } from "@/hooks/useTranslations";
import { staleGuards } from "@/lib/staleTab";
import { SEND_TRANSLATE_TIMEOUT_MS } from "./outboundSend";
import { renderWithProviders } from "@/test-utils";
import { HeaderTranslate } from "./HeaderTranslate";
import { Composer } from "./Composer";
import { useDetectedFanLanguage } from "./useDetectedFanLanguage";
import { pickSendAt, relayPost, renderComposer, resetComposerHarness, routeRelay, translationReadyClient } from "./composerTestHarness";
import { msg } from "./messageListTestHarness";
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
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello", clickedAt: expect.any(Number) });
    expect(sendCalls()).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Translation" }));
    expect(screen.getByRole("region", { name: "Translate my message" })).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Send replies in the fan's language" })).toBeNull();
  });

  it("a send waiting on its translation holds the stale-tab reload until the plan ends", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
    expect(staleGuards().held).toBe(false);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(pending).toHaveLength(1));
    expect(staleGuards().held).toBe(true);
    await release();
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(staleGuards().held).toBe(false));
  });

  it("a failed translation still lets the stale-tab reload go", async () => {
    mode = "hold";
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(pending).toHaveLength(1));
    expect(staleGuards().held).toBe(true);
    await act(async () => { pending.splice(0).forEach((r) => r({ results: [null] })); });
    await waitFor(() => expect(staleGuards().held).toBe(false));
  });

  it("a detected German Fan: Enter asks for German with an English hint and sends the German text", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[de] hello", clickedAt: expect.any(Number) });
    expect(sendCalls()).toEqual([["/admin/translate", { texts: ["hello"], target: "de", hint: "en" }, { accountId: "acct-1" }, expect.any(AbortSignal)]]);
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
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hallo", clickedAt: expect.any(Number) });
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
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[de] hello", clickedAt: expect.any(Number) });
  });

  it("editing the draft after a translation failure clears the stale Retry / Send-in-English notice", async () => {
    mode = "fail";
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await screen.findByText("Translation failed — nothing sent.");

    await user.type(textbox(), "!");
    expect(screen.queryByText("Translation failed — nothing sent.")).toBeNull();
  });

  it("Retry refuses when the failed intent loses its detected language", async () => {
    mode = "fail";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });
    const { Composer } = await import("./Composer");

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await screen.findByText("Translation failed — nothing sent.");
    rerender(<Composer accountId="acct-1" fanId={FAN} onSend={onSend} />);
    mode = "ok";
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(onSend).not.toHaveBeenCalled();
    expect(await screen.findByText("Draft changed — nothing sent")).toBeVisible();
    expect(sendCalls()).toHaveLength(1);
    expect(textbox().value).toBe("hello");
    await user.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Send in English" }));
    expect(onSend).toHaveBeenCalledWith({ text: "hello", clickedAt: expect.any(Number) });
  });

  it("Retry translates the current intent when the detected language changes", async () => {
    mode = "fail";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });
    const { Composer } = await import("./Composer");

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await screen.findByText("Translation failed — nothing sent.");
    rerender(<Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage="fr" />);
    mode = "ok";
    await user.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledExactlyOnceWith({ text: "[fr] hello", clickedAt: expect.any(Number) }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([{ canSend: false }, { disabled: true }])(
    "delivery refuses when the live send gate closes during translation (%j)",
    async (gate) => {
      mode = "hold";
      const user = userEvent.setup();
      const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });
      const { Composer } = await import("./Composer");
      await user.type(textbox(), "hello");
      await user.keyboard("{Enter}");
      await waitFor(() => expect(sendCalls()).toHaveLength(1));
      rerender(<Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage="de" {...gate} />);
      await release();

      expect(onSend).not.toHaveBeenCalled();
      expect(await screen.findByText("Sending is unavailable — nothing sent")).toBeVisible();
      expect(textbox().value).toBe("hello");
    },
  );

  it("Send in English after a failure sends the untranslated draft", async () => {
    mode = "fail";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await user.click(await screen.findByRole("button", { name: "Send in English" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello", clickedAt: expect.any(Number) });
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

    await user.click(screen.getByRole("button", { name: "Translation" }));
    const popover = within(screen.getByRole("region", { name: "Translate my message" }));
    const sw = popover.getByRole("switch", { name: "Send replies in the fan's language" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(popover.getByRole("combobox", { name: "Translate into" })).toHaveDisplayValue("German (detected)");
    await user.click(sw);
    await user.click(screen.getByRole("button", { name: "Translation" }));
    expect(sw).toHaveAttribute("aria-checked", "false");

    await user.type(textbox(), "hello");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hello", clickedAt: expect.any(Number) });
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

  it("an expired schedule never falls through to an immediate send", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });
    await user.type(textbox(), "later");
    await pickSendAt(user, 5);
    await user.click(screen.getByRole("button", { name: "Schedule in German" }));
    await waitFor(() => expect(sendCalls()).toHaveLength(1));

    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10 * 60_000);
    try {
      await release();
      expect(await screen.findByText("Scheduled time passed — nothing sent")).toBeVisible();
      expect(onSend).not.toHaveBeenCalled();
    } finally {
      clock.mockRestore();
    }
  });

  it("a schedule that passed before the click is refused, never sent now", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN });
    await user.type(textbox(), "later");
    await pickSendAt(user, 5);
    await user.click(textbox());
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10 * 60_000);
    try {
      await user.keyboard("{Enter}");
      expect(await screen.findByText("Scheduled time passed — nothing sent")).toBeVisible();
      expect(onSend).not.toHaveBeenCalled();
    } finally {
      clock.mockRestore();
    }
  });

  it("a changed quote aborts the captured send", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de",
      quoted: { messageId: 1, authorName: "Fan", preview: "first" } });
    const { Composer } = await import("./Composer");
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    rerender(<Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage="de"
      quoted={{ messageId: 2, authorName: "Fan", preview: "second" }} />);
    await release();
    expect(await screen.findByText("Draft changed — nothing sent")).toBeVisible();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("an equivalent draft replacement still sends after translation", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, api } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    act(() => api.current!.applyTemplate({
      source: "local", text: "hello", displayText: "hello", mediaCount: 0, price: 0, lockedText: false,
      isWelcome: false, media: [], previews: [], taggedUsers: [],
    }));
    await release();

    await waitFor(() => expect(onSend).toHaveBeenCalledExactlyOnceWith({ text: "[de] hello", clickedAt: expect.any(Number) }));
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
    expect(await screen.findByText("Draft changed — nothing sent")).toBeVisible();
  });

  it("a switch to another Fan during the fetch sends the translation to the first Fan and clears its draft", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await act(() => new Promise((r) => setTimeout(r, 1_300)));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    rerender(<Composer key="b" accountId="acct-1" fanId={FAN + 1} onSend={onSend} detectedLanguage="de" />);
    await release();

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[de] hello", clickedAt: expect.any(Number) });
    await waitFor(() => expect(readChatDraft("acct-1", FAN)).toBe(""));
    expect(textbox().value).toBe("");
  });

  it("back on that Fan while it still translates: Translating…, no second send, then the composer empties", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    rerender(<Composer key="b" accountId="acct-1" fanId={FAN + 1} onSend={onSend} detectedLanguage="de" />);
    rerender(<Composer key="c" accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage="de" />);

    expect(textbox().value).toBe("hello");
    expect(textbox()).toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: "Translating…" })).toBeDisabled();
    fireEvent.keyDown(textbox(), { key: "Enter" });
    expect(sendCalls()).toHaveLength(1);
    await release();

    await waitFor(() => expect(textbox().value).toBe(""));
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0][0].text).toBe("[de] hello");
  });

  it("a failed translation after a switch sends nothing, keeps the draft and names the Fan", async () => {
    mode = "hold";
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: FAN, fanName: "Mia", detectedLanguage: "de" });

    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(sendCalls()).toHaveLength(1));
    rerender(<Composer key="b" accountId="acct-1" fanId={FAN + 1} onSend={onSend} detectedLanguage="de" />);
    await act(async () => { pending.splice(0).forEach((r) => r({ results: [null] })); });

    expect(await screen.findByText(/Not sent to Mia — the translation failed/)).toBeVisible();
    expect(onSend).not.toHaveBeenCalled();
    expect(readChatDraft("acct-1", FAN)).toBe("hello");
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

describe("the Fan's detected language", () => {
  it("blocks pending detection and keeps the detected send language when reading changes", async () => {
    resetTranslationsForTests();
    localStorage.setItem("chatterly:translate-en", "1");
    const messages = [1, 2].map((id) => msg({ id, text: `fan says ${id}`, fromUser: { id: 42 } }));
    let finishDetection = () => {};
    relayPost.mockImplementation((path: string, body?: unknown) => {
      if (path !== "/admin/translate") return Promise.resolve({});
      const { texts, target, hint } = body as { texts: string[]; target: string; hint?: string };
      if (hint === "en") return Promise.resolve({ results: [{ text: "Hallo", lang: "en" }] });
      if (target !== "en") return new Promise(() => {});
      return new Promise((resolve) => {
        finishDetection = () => resolve({ results: texts.map((text) => ({ text, lang: "de" })) });
      });
    });
    const onSend = vi.fn();
    function Thread() {
      const { language: detectedLanguage, detecting } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <><HeaderTranslate accountId="acct-1" /><Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage={detectedLanguage} detecting={detecting} /></>;
    }
    const user = userEvent.setup();
    renderWithProviders(<Thread />);
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByText(/Detecting the fan’s language/)).toBeVisible();
    await act(async () => finishDetection());
    expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Translation settings" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Translate messages from fans into" }), "fr");
    await user.click(screen.getByRole("button", { name: "Send in German" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: "Hallo" })));
  });

  it("warns once a hung detection times out; only Send as written sends the original", async () => {
    resetTranslationsForTests();
    relayPost.mockImplementation((path: string) => path === "/admin/translate"
      ? new Promise(() => {}) : Promise.resolve({}));
    const messages = [msg({ id: 1, text: "fan says hello", fromUser: { id: 42 } })];
    const onSend = vi.fn();
    function Thread() {
      const { language, detecting, failed } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage={language} detecting={detecting} detectionFailed={failed} />;
    }

    vi.useFakeTimers();
    try {
      renderWithProviders(<Thread />, translationReadyClient());
      const type = (value: string) => fireEvent.change(textbox(), { target: { value } });
      const enter = (repeat = false) => fireEvent.keyDown(textbox(), { key: "Enter", repeat });
      type("hello");
      enter();
      expect(screen.getByText(/pick a language in the translation strip/)).toBeVisible();
      expect(onSend).not.toHaveBeenCalled();
      await act(async () => vi.advanceTimersByTimeAsync(SEND_TRANSLATE_TIMEOUT_MS));
      enter();
      expect(screen.getByRole("alert")).toHaveTextContent(/Couldn’t detect the fan’s language — nothing sent/);
      enter(true);
      enter(true);
      enter();
      type("");
      type("hello");
      enter();
      expect(screen.getByRole("alert")).toHaveTextContent(/nothing sent/);
      expect(onSend).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Send as written" }));
      await act(async () => {});
      expect(onSend).toHaveBeenCalledOnce();
      expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: "hello" }));
    } finally {
      vi.useRealTimers();
    }
  });

  it("new fan messages during a stalled detection keep the first deadline", async () => {
    resetTranslationsForTests();
    relayPost.mockImplementation((path: string) => path === "/admin/translate"
      ? new Promise(() => {}) : Promise.resolve({}));
    const fan = (id: number) => msg({ id, text: `fan says ${id}`, fromUser: { id: 42 } });
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { detecting, failed } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <output>{failed ? "failed" : detecting ? "detecting" : "idle"}</output>;
    }

    vi.useFakeTimers();
    try {
      const { rerender } = renderWithProviders(<Thread messages={[fan(1)]} />, translationReadyClient());
      expect(screen.getByText("detecting")).toBeVisible();
      await act(async () => vi.advanceTimersByTimeAsync(SEND_TRANSLATE_TIMEOUT_MS - 1_000));
      rerender(<Thread messages={[fan(1), fan(2)]} />);
      await act(async () => vi.advanceTimersByTimeAsync(1_000));
      expect(screen.getByText("failed")).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });

  it("an English thread with one failed lookup sends as usual; the warning clears once detection recovers", async () => {
    resetTranslationsForTests();
    let failing = new Set(["fan 3"]);
    relayPost.mockImplementation((path: string, body?: unknown) => path === "/admin/translate"
      ? Promise.resolve({
        results: (body as { texts: string[] }).texts.map((text) => (failing.has(text) ? null : { text, lang: "en" })),
      })
      : Promise.resolve({}));
    const fan = (id: number) => msg({ id, text: `fan ${id}`, fromUser: { id: 42 } });
    const onSend = vi.fn();
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { language, detecting, failed } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage={language} detecting={detecting} detectionFailed={failed} />;
    }
    const user = userEvent.setup();
    const { rerender } = renderWithProviders(<Thread messages={[fan(1), fan(2), fan(3), fan(4)]} />, translationReadyClient());
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/translate", expect.anything(), expect.anything()));
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledOnce());
    expect(screen.queryByRole("alert")).toBeNull();

    failing = new Set(["fan 5", "fan 6"]);
    rerender(<Thread messages={[fan(5), fan(6)]} />);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/translate", expect.objectContaining({ texts: ["fan 5", "fan 6"] }), expect.anything()));
    await user.type(textbox(), "again");
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(/Couldn’t detect the fan’s language/);
    failing = new Set();
    resetTranslationsForTests();
    rerender(<Thread messages={[fan(5), fan(6), fan(7)]} />);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(onSend).toHaveBeenCalledOnce();
  });

  it("warns instead of sending the original when detection came back empty", async () => {
    resetTranslationsForTests();
    relayPost.mockImplementation((path: string, body?: unknown) => path === "/admin/translate"
      ? Promise.resolve({ results: (body as { texts: string[] }).texts.map(() => null) }) : Promise.resolve({}));
    const messages = [msg({ id: 1, text: "fan says hello", fromUser: { id: 42 } }), msg({ id: 2, text: "fan says hi", fromUser: { id: 42 } })];
    const onSend = vi.fn();
    function Thread() {
      const { language, detecting, failed } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <Composer accountId="acct-1" fanId={FAN} onSend={onSend} detectedLanguage={language} detecting={detecting} detectionFailed={failed} />;
    }
    const user = userEvent.setup();
    renderWithProviders(<Thread />, translationReadyClient());
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/translate", expect.anything(), expect.anything()));
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(/Couldn’t detect the fan’s language/);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("a German Fan stays German through short replies, a pending re-detection and a remount", async () => {
    resetTranslationsForTests();
    localStorage.setItem("chatterly:translate-en", "1");
    const langs: Record<string, string> = { ok: "en", ja: "et", mmm: "en", haha: "en" };
    relayPost.mockImplementation((path: string, body?: unknown) => {
      if (path !== "/admin/translate") return Promise.resolve({});
      const { texts } = body as { texts: string[] };
      if (texts.includes("lol")) return new Promise(() => {});
      return Promise.resolve({ results: texts.map((text) => ({ text, lang: langs[text] ?? "de" })) });
    });
    const german = ["Ich habe heute an dich gedacht", "Was machst du heute Abend so", "Deine Bilder sind wunderschön"]
      .map((text, i) => msg({ id: i + 1, text, fromUser: { id: 42 } }));
    const tail = ["ok", "ja", "mmm", "haha"].map((text, i) => msg({ id: i + 10, text, fromUser: { id: 42 } }));
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { language, detecting } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <output>{detecting ? "detecting" : language ?? "none"}</output>;
    }
    const { rerender, unmount } = renderWithProviders(<Thread messages={[...german, ...tail]} />);
    await waitFor(() => expect(screen.getByText("de")).toBeVisible());
    rerender(<Thread messages={[...german, ...tail, msg({ id: 20, text: "lol", fromUser: { id: 42 } })]} />);
    expect(screen.getByText("de")).toBeVisible();
    unmount();
    renderWithProviders(<Thread messages={tail} />);
    await waitFor(() => expect(screen.getByText("de")).toBeVisible());
  });

  it("a short-text guess drives the button but is never remembered; long texts are, under one capped key", async () => {
    resetTranslationsForTests();
    localStorage.setItem("chatterly:translate-en", "1");
    const langs: Record<string, string> = { ok: "en", ja: "et", jo: "et", haha: "en" };
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((text) => ({ text, lang: langs[text] ?? "de" })) }
      : {}));
    const say = (id: number, text: string) => msg({ id, text, fromUser: { id: 42 } });
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { language } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <output>{language ?? "none"}</output>;
    }
    const short = [say(1, "ja"), say(2, "jo")];
    const { rerender } = renderWithProviders(<Thread messages={short} />);
    await waitFor(() => expect(screen.getByText("et")).toBeVisible());
    expect(localStorage.getItem(REMEMBERED_FAN_LANGUAGES_KEY)).toBeNull();
    rerender(<Thread messages={[...short, say(3, "Ich habe heute an dich gedacht"), say(4, "ok"), say(5, "haha")]} />);
    await waitFor(() => expect(screen.getByText("none")).toBeVisible());
    rerender(<Thread messages={[...short, say(3, "Ich habe heute an dich gedacht"), say(6, "Was machst du heute Abend so"), say(4, "ok")]} />);
    await waitFor(() => expect(screen.getByText("de")).toBeVisible());
    expect(JSON.parse(localStorage.getItem(REMEMBERED_FAN_LANGUAGES_KEY) ?? "{}")).toEqual({ [`acct-1:${FAN}`]: "de" });
    expect(Object.keys(localStorage).filter((k) => k.startsWith("mp:fan-lang-auto:"))).toEqual([]);
  });

  it("an English majority of long texts turns a remembered language off", async () => {
    resetTranslationsForTests();
    localStorage.setItem("chatterly:translate-en", "1");
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((text) => ({ text, lang: text.startsWith("Ich") ? "de" : "en" })) }
      : {}));
    const say = (id: number, text: string) => msg({ id, text, fromUser: { id: 42 } });
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { language } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <output>{language ?? "none"}</output>;
    }
    const german = [say(1, "Ich habe an dich gedacht"), say(2, "Ich vermisse dich so sehr")];
    const { rerender } = renderWithProviders(<Thread messages={german} />);
    await waitFor(() => expect(screen.getByText("de")).toBeVisible());
    rerender(<Thread messages={[...german, say(3, "how was your day today"), say(4, "you look amazing tonight"), say(5, "send me more pics please")]} />);
    await waitFor(() => expect(screen.getByText("none")).toBeVisible());
  });

  it("comes from the Fan's own translated messages only, and never becomes the thread's translate hint", async () => {
    resetTranslationsForTests();
    localStorage.removeItem("chatterly:translate-en");
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `EN ${t}`, lang: t.startsWith("fan") ? "de" : "es" })) }
      : {}));
    const fan = (id: number) => msg({ id, text: `fan says ${id}`, fromUser: { id: 42 } });
    const creator = (id: number) => msg({ id, text: `creator says ${id}`, fromUser: { id: 555 } });
    function Thread({ messages }: { messages: ReturnType<typeof msg>[] }) {
      const { language: detectedLanguage } = useDetectedFanLanguage(messages, 555, "acct-1", FAN);
      return <output>{detectedLanguage ?? "unknown"}</output>;
    }
    const { rerender } = renderWithProviders(<Thread messages={[creator(1), creator(2), creator(3)]} />);
    expect(screen.getByText("unknown")).toBeVisible();

    const history = Array.from({ length: 110 }, (_, index) => fan(index + 4));
    rerender(<Thread messages={[creator(1), creator(2), creator(3), ...history, creator(114)]} />);
    await waitFor(() => expect(screen.getByText("de")).toBeVisible());
    const requests = () => relayPost.mock.calls.filter(([p]) => p === "/admin/translate").map(([, body]) => body);
    expect(requests()).toEqual([{ texts: history.slice(-10).map((m) => m.text), target: "en" }]);

    rerender(<Thread messages={[...history, creator(115)]} />);
    expect(requests()).toHaveLength(1);
    expect(screen.getByText("de")).toBeVisible();
  });
});
