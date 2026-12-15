import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { IfConfirmHost } from "@/components/ui/ifConfirm";
import type { OFMessage } from "@/lib/relayTypes";

import { renderComposer, resetComposerHarness } from "./composerTestHarness";
import { findPriorSend } from "./priorSend";

beforeEach(() => resetComposerHarness());
afterEach(() => cleanup());

const LINE = "mmm gut zu wissen dass du mich das machen lässt";
const SENT = "Mmm gut zu wissen dass du mich das machen lässt 😘";
const history: OFMessage[] = [
  { id: 1, text: `<p>${SENT}</p>`, fromUser: { id: 100 } as OFMessage["fromUser"], createdAt: new Date(Date.now() - 60_000).toISOString(), media: [] },
  { id: 2, text: "ok", fromUser: { id: 100 } as OFMessage["fromUser"], createdAt: new Date().toISOString(), media: [] },
];
const priorSend = (text: string) => findPriorSend(text, history, 100, { 1: {
  employee_id: 3, display_name: "003", automation_kind: null, sender_name: null, color: null,
} });
const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

async function setup() {
  render(<IfConfirmHost />);
  const user = userEvent.setup();
  const { onSend } = await renderComposer({ fanId: 501, fanName: "Anna", priorSend });
  return { user, onSend };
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
});
