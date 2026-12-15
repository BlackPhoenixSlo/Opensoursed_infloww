import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { readChatDraft } from "@/lib/chatDrafts";
import type { OFMessage } from "@/lib/relayTypes";

import { relayPost, renderComposer, resetComposerHarness, translationReadyClient } from "./composerTestHarness";
import { findPriorSend } from "./priorSend";
import { readRefusedOffers } from "./refusedOffers";

beforeEach(() => resetComposerHarness());
afterEach(() => cleanup());

const LINE = "mmm gut zu wissen dass du mich das machen lässt";
const SENT = "Mmm gut zu wissen dass du mich das machen lässt 😘";
const UNCERTAIN = "das ist eine wirklich lange nachricht die unsicher war";
const history: OFMessage[] = [
  { id: 1, text: `<p>${SENT}</p>`, fromUser: { id: 100 } as OFMessage["fromUser"], createdAt: new Date(Date.now() - 60_000).toISOString(), media: [] },
  { id: 2, text: "ok", fromUser: { id: 100 } as OFMessage["fromUser"], createdAt: new Date().toISOString(), media: [] },
  { id: 3, text: `<p>${UNCERTAIN}</p>`, fromUser: { id: 100 } as OFMessage["fromUser"], createdAt: new Date(Date.now() - 120_000).toISOString(), media: [], _failed: true, _failedUncertain: true },
];
const priorSend = (text: string) => findPriorSend(text, history, 100, { 1: {
  employee_id: 3, display_name: "003", automation_kind: null, sender_name: null, color: null,
} });
const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

async function setup(extra: Parameters<typeof renderComposer>[0] = {}, client?: Parameters<typeof renderComposer>[1]) {
  render(<IfConfirmHost />);
  const user = userEvent.setup();
  const res = await renderComposer({ fanId: 501, fanName: "Anna", priorSend, ...extra }, client);
  return { user, ...res };
}

describe("Composer: already-sent warning", () => {
  it("a long line already sent asks first; Enter cancels and keeps the draft", async () => {
    const { user, onSend } = await setup();
    await user.type(textbox(), `${LINE}!!{Enter}`);
    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector("strong")?.textContent).toBe("Sent");
    expect(dialog.querySelector("em")?.textContent).toBe(`"${SENT}"`);
    expect(dialog.textContent).toContain("1 min ago by 003");
    expect(dialog.textContent).toContain("Send again?");
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel" })).toBe(document.activeElement));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe(`${LINE}!!`);
  });

  it("Send anyway sends it", async () => {
    const { user, onSend } = await setup();
    await user.type(textbox(), `${LINE}{Enter}`);
    await user.click(await screen.findByRole("button", { name: "Send anyway" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: LINE })));
  });

  it("a short text sent before goes straight out", async () => {
    const { user, onSend } = await setup();
    await user.type(textbox(), "ok{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("checks the translated text when auto-translation is on", async () => {
    relayPost.mockResolvedValueOnce({ results: [{ text: LINE, lang: "en" }] });
    const { user, onSend } = await setup({ detectedLanguage: "de" }, translationReadyClient());
    await user.type(textbox(), "mmm good to know you let me do that{Enter}");
    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector("strong")?.textContent).toBe("Sent");
    expect(dialog.querySelector("em")?.textContent).toBe(`"${SENT}"`);
    await user.click(screen.getByRole("button", { name: "Send anyway" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: LINE })));
  });

  it("rechecks canSend after Send anyway so an unsendable chat does not dispatch", async () => {
    const { user, onSend, rerender, api } = await setup();
    const { Composer } = await import("./Composer");
    await user.type(textbox(), `${LINE}{Enter}`);
    await screen.findByRole("dialog");
    rerender(<Composer accountId="acct-1" fanId={501} fanName="Anna" onSend={onSend} composerApiRef={api} priorSend={priorSend} canSend={false} />);
    await user.click(screen.getByRole("button", { name: "Send anyway" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onSend).not.toHaveBeenCalled();
    expect(textbox().value).toBe(LINE);
  });

  it("labels an uncertain prior send honestly", async () => {
    const { user } = await setup();
    await user.type(textbox(), `${UNCERTAIN}{Enter}`);
    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector("strong")?.textContent).toBe("May have been sent");
  });

  it("ignores a second submit while the confirm is already open", async () => {
    const { user, onSend } = await setup();
    await user.type(textbox(), `${LINE}{Enter}`);
    await screen.findByRole("dialog");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(onSend).not.toHaveBeenCalled();
  });

  it("refusing a paid away-send duplicate preserves price and clears plain local draft", async () => {
    let resolveTranslate!: (v: unknown) => void;
    relayPost.mockImplementationOnce(() => new Promise((r) => { resolveTranslate = r; }));
    const { user, onSend, unmount } = await setup({ detectedLanguage: "de" }, translationReadyClient());
    await user.click(screen.getByRole("button", { name: "PPV" }));
    const [price] = await screen.findAllByRole("textbox", { name: "PPV price" });
    await user.type(price, "15");
    await user.click(screen.getByRole("checkbox", { name: "lock text" }));
    await user.type(textbox(), "mmm good to know you let me do that{Enter}");
    unmount();
    resolveTranslate({ results: [{ text: LINE, lang: "en" }] });
    await waitFor(() => expect(readRefusedOffers().offers).toHaveLength(1));
    expect(readRefusedOffers().offers[0]).toMatchObject({
      kind: "send",
      why: "already sent to this fan",
      text: "mmm good to know you let me do that",
      draft: expect.objectContaining({ price: "15", lockedText: true }),
    });
    expect(readChatDraft("acct-1", 501)).toBe("");
    expect(onSend).not.toHaveBeenCalled();
  });
});
