import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { QueryClient } from "@tanstack/react-query";
import { translateForSend } from "./OutboundTranslation";
import { SEND_TRANSLATE_TIMEOUT_MS } from "./outboundSend";
import { fanLanguageKey } from "@/lib/fanLanguage";
import { relayPost, renderComposer, resetComposerHarness, translationReadyClient } from "./composerTestHarness";

const FAN = 200000001;
const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const strip = () => screen.queryByRole("region", { name: "Translate my message" });
const SETTLE = { timeout: 5_000 };
const translateCalls = () => relayPost.mock.calls.filter(([path]) => path === "/admin/translate");

beforeEach(() => {
  resetComposerHarness();
  relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(
    path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `[es] ${t}`, lang: "en" })) }
      : {},
  ));
});
afterEach(() => {
  cleanup();
  relayPost.mockReset();
  relayPost.mockImplementation(() => Promise.resolve({}));
});

describe("OutboundTranslation", () => {
  it("aborts stalled translation so Retry starts a fresh request", async () => {
    const qc = new QueryClient();
    relayPost.mockImplementationOnce(() => new Promise(() => {}));
    vi.useFakeTimers();
    try {
      const first = translateForSend(qc, "acct-1", "es", ["hello"]);
      const failed = expect(first).rejects.toThrow("translation timed out");
      await vi.advanceTimersByTimeAsync(SEND_TRANSLATE_TIMEOUT_MS);
      await failed;
      expect((translateCalls()[0][3] as AbortSignal).aborted).toBe(true);
      await expect(translateForSend(qc, "acct-1", "es", ["hello"])).resolves.toEqual(["[es] hello"]);
      expect(translateCalls()).toHaveLength(2);
    } finally {
      qc.clear();
      vi.useRealTimers();
    }
  });

  it("Retry sends after a timeout with the preview closed", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const client = translationReadyClient();
    vi.useFakeTimers();
    try {
      const { onSend } = await renderComposer({ fanId: FAN }, client);
      fireEvent.click(screen.getByRole("button", { name: "Close translation" }));
      fireEvent.change(textbox(), { target: { value: "hello" } });
      await act(async () => vi.advanceTimersByTimeAsync(1_200));
      relayPost.mockImplementationOnce(() => new Promise(() => {}));
      fireEvent.keyDown(textbox(), { key: "Enter" });
      await act(async () => vi.advanceTimersByTimeAsync(SEND_TRANSLATE_TIMEOUT_MS));
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      await act(async () => vi.advanceTimersByTimeAsync(0));
      expect(translateCalls()).toHaveLength(2);
      expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: "[es] hello" }));
    } finally {
      vi.useRealTimers();
    }
  });

  it("a send joins the in-flight preview request instead of asking again", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const client = translationReadyClient();
    const user = userEvent.setup();
    let finishPreview!: (value: { results: { text: string; lang: string }[] }) => void;
    relayPost.mockImplementationOnce(() => new Promise((resolve) => { finishPreview = resolve; }));
    await renderComposer({ fanId: FAN }, client);
    await user.type(textbox(), "hello");
    await waitFor(() => expect(translateCalls()).toHaveLength(1), SETTLE);

    const send = translateForSend(client, "acct-1", "es", ["hello"]);
    await act(async () => { finishPreview({ results: [{ text: "hola", lang: "en" }] }); });
    await expect(send).resolves.toEqual(["hola"]);
    expect(translateCalls()).toHaveLength(1);
  });

  it("Enter before the pause ends: the preview that settles during the send reuses the send request", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    let finishSend!: (value: { results: { text: string; lang: string }[] }) => void;
    vi.useFakeTimers();
    try {
      const { onSend } = await renderComposer({ fanId: FAN }, translationReadyClient());
      relayPost.mockImplementationOnce(() => new Promise((resolve) => { finishSend = resolve; }));
      fireEvent.change(textbox(), { target: { value: "see you soon" } });
      fireEvent.keyDown(textbox(), { key: "Enter" });
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(translateCalls()).toHaveLength(1);
      await act(async () => { finishSend({ results: [{ text: "hasta pronto", lang: "en" }] }); });
      await act(async () => vi.advanceTimersByTimeAsync(0));
      expect(onSend).toHaveBeenCalledOnce();
      expect(onSend.mock.calls[0][0]).toEqual({ text: "hasta pronto", clickedAt: expect.any(Number) });
      expect(translateCalls()).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a stalled preview shared by a send times out and Retry starts a fresh request", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const client = translationReadyClient();
    vi.useFakeTimers();
    try {
      await renderComposer({ fanId: FAN }, client);
      relayPost.mockImplementationOnce(() => new Promise(() => {}));
      fireEvent.change(textbox(), { target: { value: "hello" } });
      await act(async () => vi.advanceTimersByTimeAsync(1_200));
      const send = translateForSend(client, "acct-1", "es", ["hello"]);
      const failed = expect(send).rejects.toThrow("translation timed out");
      await act(async () => vi.advanceTimersByTimeAsync(SEND_TRANSLATE_TIMEOUT_MS + 1));
      await failed;

      expect(translateCalls()).toHaveLength(1);
      expect((translateCalls()[0][3] as AbortSignal).aborted).toBe(true);
      fireEvent.click(within(strip()!).getByRole("button", { name: "Retry" }));
      await act(async () => vi.advanceTimersByTimeAsync(1));
      expect(strip()).toHaveTextContent("[es] hello");
      expect(translateCalls()).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("typing in bursts asks once per pause; Enter inside the pause still sends the translation", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    vi.useFakeTimers();
    try {
      const { onSend } = await renderComposer({ fanId: FAN }, translationReadyClient());
      const type = (value: string) => fireEvent.change(textbox(), { target: { value } });
      const partials = ["cos i want to be t", "cos i want to be the", "cos i want to be the reasin",
        "cos i want to be the reasi", "cos i want to be the reason", "cos i want to be the reason you"];
      for (const partial of partials) {
        type(partial);
        await act(async () => vi.advanceTimersByTimeAsync(1_100));
      }
      expect(translateCalls()).toEqual([]);
      await act(async () => vi.advanceTimersByTimeAsync(100));
      expect(translateCalls().map(([, body]) => body)).toEqual([{ texts: [partials.at(-1)], target: "es", hint: "en" }]);

      type("see you soon");
      fireEvent.keyDown(textbox(), { key: "Enter" });
      await act(async () => vi.advanceTimersByTimeAsync(0));
      expect(onSend).toHaveBeenCalledOnce();
      expect(onSend.mock.calls[0][0]).toEqual({ text: "[es] see you soon", clickedAt: expect.any(Number) });
      expect(translateCalls().map(([, body]) => body)).toEqual([
        { texts: [partials.at(-1)], target: "es", hint: "en" },
        { texts: ["see you soon"], target: "es", hint: "en" },
      ]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Alt+T opens the strip; the Fan's language is kept and the draft is translated into it; Use translation replaces the draft", async () => {
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN }, translationReadyClient());
    expect(strip()).toBeNull();

    await user.click(textbox());
    await user.keyboard("{Alt>}t{/Alt}");
    expect(strip()).not.toBeNull();
    await user.selectOptions(screen.getByRole("combobox", { name: "Translate into" }), "es");
    expect(localStorage.getItem(fanLanguageKey("acct-1", FAN))).toBe("es");

    await user.type(textbox(), "see you soon");
    await waitFor(() => expect(screen.getByText("[es] see you soon")).toBeInTheDocument(), SETTLE);
    expect(translateCalls().at(-1)).toEqual(["/admin/translate", { texts: ["see you soon"], target: "es", hint: "en" }, { accountId: "acct-1" }, expect.any(AbortSignal)]);

    await user.click(screen.getByRole("button", { name: "Use translation" }));
    expect(textbox().value).toBe("[es] see you soon");

    cleanup();
    await renderComposer({ fanId: FAN });
    await waitFor(() => expect(strip()).not.toBeNull());
  });

  it("previews the detected language without requiring a manual selection", async () => {
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN, detectedLanguage: "de" });
    await user.click(screen.getByRole("button", { name: "Translation" }));
    expect(screen.getByRole("combobox", { name: "Translate into" })).toHaveDisplayValue("German (detected)");
    await user.type(textbox(), "hello");
    await waitFor(() => expect(screen.getByRole("button", { name: "Use translation" })).toBeEnabled(), SETTLE);
    expect(translateCalls()).toEqual([["/admin/translate", { texts: ["hello"], target: "de", hint: "en" },
      { accountId: "acct-1" }, expect.any(AbortSignal)]]);
  });

  it("Send translation and Ctrl+Enter send the translation in place of the draft", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN });

    await user.type(textbox(), "hello");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send translation" })).toBeEnabled(), SETTLE);
    await user.click(screen.getByRole("button", { name: "Send translation" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "[es] hello", clickedAt: expect.any(Number) });
    expect(textbox().value).toBe("");

    cleanup();
    const again = await renderComposer({ fanId: FAN });
    await user.type(textbox(), "bye");
    await waitFor(() => expect(screen.getByText("[es] bye")).toBeInTheDocument(), SETTLE);
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(again.onSend).toHaveBeenCalledTimes(1));
    expect(again.onSend.mock.calls[0][0]).toEqual({ text: "[es] bye", clickedAt: expect.any(Number) });
  });

  it("a held Ctrl+Shift+Enter never sends the translation that lands while it repeats", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN });
    await user.type(textbox(), "bye");
    await waitFor(() => expect(screen.getByText("[es] bye")).toBeInTheDocument(), SETTLE);
    fireEvent.keyDown(textbox(), { key: "Enter", ctrlKey: true, shiftKey: true, repeat: true });
    fireEvent.keyDown(textbox(), { key: "Enter", metaKey: true, shiftKey: true, repeat: true });
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe("bye");
  });

  it("while the strip is open, Ctrl+Enter with no translation ready sends nothing (never the untranslated draft)", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "es");
    relayPost.mockImplementation((path: string) => (path === "/admin/translate" ? new Promise(() => {}) : Promise.resolve({})));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: FAN });

    await user.type(textbox(), "hello");
    await waitFor(() => expect(translateCalls()).toHaveLength(1), SETTLE);
    await user.keyboard("{Control>}{Enter}{/Control}");
    await user.keyboard("{Meta>}{Enter}{/Meta}");
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe("hello");
  });

  it("the composer's Translation button opens and closes the strip in one click and shows it pressed while open", async () => {
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN });
    const button = screen.getByRole("button", { name: "Translation" });
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).toHaveAttribute("title", "Translation (⌥/Alt+T)");
    expect(button).toHaveAttribute("aria-pressed", "false");
    await user.click(button);
    expect(strip()).not.toBeNull();
    expect(button).toHaveAttribute("aria-pressed", "true");
    await user.click(button);
    expect(strip()).toBeNull();
    expect(button).toHaveAttribute("aria-pressed", "false");
  });

  it("a failed translation says so and Retry asks again", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", FAN), "de");
    let fail = true;
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(
      path === "/admin/translate"
        ? { results: (body as { texts: string[] }).texts.map((t) => (fail ? null : { text: `[de] ${t}`, lang: "en" })) }
        : {},
    ));
    const user = userEvent.setup();
    await renderComposer({ fanId: FAN });

    await user.type(textbox(), "want to see");
    await waitFor(() => expect(screen.getByText("Translation failed.")).toBeInTheDocument(), SETTLE);
    expect(screen.getByRole("button", { name: "Send translation" })).toBeDisabled();

    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByText("[de] want to see")).toBeInTheDocument(), SETTLE);
    expect(screen.queryByText("Translation failed.")).toBeNull();
  });
});
