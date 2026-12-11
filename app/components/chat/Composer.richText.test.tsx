import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
const platform = vi.hoisted(() => ({ current: "onlyfans" as "onlyfans" | "fansly" | "fanvue" | null }));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { relayPost, resetComposerHarness, routeRelay } from "./composerTestHarness";
import type { SavedReply } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { QueryClient } from "@tanstack/react-query";
import { richTextEditorMod } from "./chatChunks";

beforeAll(async () => {
  await Promise.all([import("./Composer"), import("./TemplatePicker"), richTextEditorMod.preload()]);
});

const seeded = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  if (platform.current) c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acc", platform: platform.current }], active_account_id: null });
  return c;
};

const HTML = '<p><span class="m-editor-fc__blue-1"><strong>Hey</strong></span> babe</p><p>line two</p>';
const row = (id: number, text: string, over: Partial<SavedReply> = {}): SavedReply => ({
  id, account_id: "acc", title: "Rich", text, price: 0, locked_text: false, media: [],
  script_id: null, script_step: null, ...over,
});

let saved: SavedReply[];
const onSend = vi.fn(async (_a: { text: string; savedReplyId?: number }): Promise<undefined> => undefined);
beforeEach(() => {
  resetComposerHarness();
  window.sessionStorage.clear();
  saved = [row(1, HTML)];
  routeRelay("/admin/saved-replies", () => ({ list: saved }));
});
afterEach(() => { cleanup(); onSend.mockClear(); });

async function mount(fanId: number, detectedLanguage?: string) {
  const { Composer } = await import("./Composer");
  return renderWithProviders(<Composer accountId="acc" fanId={fanId} onSend={onSend} detectedLanguage={detectedLanguage}
    placeholder="Message fan…" />, seeded());
}
const box = () => screen.getByPlaceholderText("Message fan…") as HTMLElement;
const boxText = () => { const b = box(); return b instanceof HTMLTextAreaElement ? b.value : b.innerText ?? b.textContent; };
async function pick(title = "Rich") {
  fireEvent.click(screen.getByTitle("Insert saved template"));
  fireEvent.click(await screen.findByText(title));
}
async function enter() {
  await act(async () => { fireEvent.keyDown(box(), { key: "Enter" }); });
  await waitFor(() => expect(onSend).toHaveBeenCalled());
}
const formatted = () => box().querySelector("span.m-editor-fc__blue-1 strong");
function typeInBox(value: string) {
  const b = box();
  if (b instanceof HTMLTextAreaElement) return fireEvent.change(b, { target: { value } });
  b.innerHTML = value ? `<p>${value}</p>` : "";
  fireEvent.input(b);
}
const aa = () => screen.queryByRole("button", { name: "Aa" });
const fmtBar = () => screen.queryByRole("toolbar", { name: "Text formatting" });

describe("a formatted script in the chat composer", () => {
  afterEach(() => { platform.current = "onlyfans"; });

  it("picked: the box is the rich editor showing it formatted, no duplicate preview, and Enter sends its markup", async () => {
    await mount(7);
    await pick();
    await waitFor(() => expect(formatted()?.textContent).toBe("Hey"));
    expect(box().isContentEditable || box().getAttribute("contenteditable")).toBeTruthy();
    expect(document.querySelector("[data-rich-preview]")).toBeNull();
    expect(fmtBar()).toBeNull();
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe(HTML);
  });

  it("translates the text of a formatted draft and keeps its markup", async () => {
    relayPost.mockImplementation(async (path, body) => path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((text) => ({ text: text.trim().toUpperCase() })) }
      : {});
    try {
      await mount(7, "de");
      await pick();
      expect(await screen.findByRole("button", { name: "Send in German" })).toBeEnabled();
      await enter();
      expect(onSend.mock.calls[0][0].text).toBe(HTML.replace("Hey", "HEY").replace("babe", "BABE").replace("line two", "LINE TWO"));
    } finally {
      relayPost.mockImplementation(async () => ({}));
    }
  });

  it("survives a chat switch and back: still formatted", async () => {
    const a = await mount(7);
    await pick();
    await waitFor(() => expect(formatted()).not.toBeNull());
    a.unmount();
    const b = await mount(8);
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    b.unmount();
    await mount(7);
    await waitFor(() => expect(formatted()?.textContent).toBe("Hey"));
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe(HTML);
  });

  it("a mount without rich text (Fansly fallback, cold accounts cache) keeps the stored markup for the next", async () => {
    const a = await mount(7);
    await pick();
    await waitFor(() => expect(formatted()).not.toBeNull());
    a.unmount();
    platform.current = "fansly";
    const b = await mount(7);
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    b.unmount();
    platform.current = "onlyfans";
    await mount(7);
    await waitFor(() => expect(formatted()?.textContent).toBe("Hey"));
  });

  it("a plain send while rich text is off drops the stored markup with its text (the same words typed later stay plain)", async () => {
    const a = await mount(7);
    await pick();
    await waitFor(() => expect(formatted()).not.toBeNull());
    a.unmount();
    platform.current = "fansly";
    const b = await mount(7);
    const words = boxText();
    await enter();
    fireEvent.change(box(), { target: { value: words } });
    b.unmount();
    platform.current = "onlyfans";
    await mount(7);
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    expect(formatted()).toBeNull();
  });

  it('"Aa" shows the toolbar in the rich editor; off again with no formatting the plain textarea is back', async () => {
    await mount(7);
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    expect(aa()).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(aa()!);
    await waitFor(() => expect(fmtBar()).not.toBeNull());
    expect(aa()).toHaveAttribute("aria-pressed", "true");
    expect(box()).not.toBeInstanceOf(HTMLTextAreaElement);
    fireEvent.click(aa()!);
    await waitFor(() => expect(fmtBar()).toBeNull());
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
  });

  it('"Aa" off with formatting present: the toolbar hides, the formatting stays and is sent', async () => {
    await mount(7);
    fireEvent.click(aa()!);
    await pick();
    await waitFor(() => expect(formatted()).not.toBeNull());
    fireEvent.click(aa()!);
    await waitFor(() => expect(fmtBar()).toBeNull());
    expect(formatted()).not.toBeNull();
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe(HTML);
  });

  it("a pick over a typed draft sends its Script link", async () => {
    await mount(7);
    typeInBox("typed first");
    await pick();
    await waitFor(() => expect(formatted()?.textContent).toBe("Hey"));
    await enter();
    expect(onSend.mock.calls[0][0]).toMatchObject({ text: HTML, savedReplyId: 1 });
  });

  it("a pick cleared to nothing (no media) and retyped sends no Script link", async () => {
    await mount(7);
    await pick();
    await waitFor(() => expect(formatted()).not.toBeNull());
    typeInBox("");
    await waitFor(() => expect(boxText()?.trim()).toBe(""));
    typeInBox("new words");
    await waitFor(() => expect(boxText()?.trim()).toBe("new words"));
    await enter();
    expect(onSend.mock.calls[0][0].text).toContain("new words");
    expect(onSend.mock.calls[0][0]).not.toHaveProperty("savedReplyId");
  });

  it("plain textarea: an unformatted pick cleared to nothing (no media) and retyped sends no Script link", async () => {
    saved = [row(2, "plain words", { title: "Plain" })];
    await mount(7);
    await pick("Plain");
    await waitFor(() => expect(boxText()).toBe("plain words"));
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    fireEvent.change(box(), { target: { value: "" } });
    fireEvent.change(box(), { target: { value: "new words" } });
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe("new words");
    expect(onSend.mock.calls[0][0]).not.toHaveProperty("savedReplyId");
  });

  it("plain textarea: an unformatted pick, edited, sends its Script link", async () => {
    saved = [row(2, "plain words", { title: "Plain" })];
    await mount(7);
    await pick("Plain");
    await waitFor(() => expect(boxText()).toBe("plain words"));
    fireEvent.change(box(), { target: { value: "plain words babe" } });
    await enter();
    expect(onSend.mock.calls[0][0]).toMatchObject({ text: "plain words babe", savedReplyId: 2 });
  });

  it("a plain typed message stays in the textarea and goes out byte-identical", async () => {
    await mount(7);
    fireEvent.change(box(), { target: { value: "hi <3 & co" } });
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe("hi <3 & co");
  });

  it("a cold accounts cache on the OnlyFans sidebar keeps Aa", async () => {
    platform.current = null;
    await mount(7);
    expect(aa()).toHaveAttribute("aria-pressed", "false");
  });

  it.each(["fansly", "fanvue"] as const)("%s: no Aa, no toolbar, and a picked formatted script goes in as its plain text", async (p) => {
    platform.current = p;
    await mount(7);
    expect(aa()).toBeNull();
    await pick();
    await waitFor(() => expect(boxText()).toBe("Hey babe\nline two"));
    expect(box()).toBeInstanceOf(HTMLTextAreaElement);
    await enter();
    expect(onSend.mock.calls[0][0].text).toBe("Hey babe\nline two");
  });

  it("the Next in bubble shows a formatted step as text, never its tags", async () => {
    saved = [
      row(1, "step one", { title: null, script_id: "Promo", script_step: 1 }),
      row(2, HTML, { title: null, script_id: "Promo", script_step: 2 }),
    ];
    window.localStorage.setItem("chatterly:scriptCursor:acc:7", JSON.stringify({ scriptId: "Promo", step: 1 }));
    await mount(7);
    const bubble = await screen.findByTitle("Tap to load this step into the composer");
    await waitFor(() => expect(bubble.textContent).toContain("Hey babe line two"));
    expect(bubble.textContent).not.toContain("<p>");
  });
});
