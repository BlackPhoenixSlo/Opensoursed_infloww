import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { pickSendAt, relayPost, renderComposer, resetComposerHarness } from "./composerTestHarness";

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const sendButton = () => screen.getByRole("button", { name: "Send" });

beforeEach(() => resetComposerHarness());
afterEach(() => {
  cleanup();
  relayPost.mockReset();
  relayPost.mockImplementation(() => Promise.resolve({}));
});

async function renderJumpComposer(props: { jump?: boolean; fanId?: number } = {}) {
  const log: string[] = [];
  const onSent = vi.fn(() => { log.push("warm"); });
  const onJump = vi.fn(() => { log.push("jump"); });
  const afterSend = (jump: boolean) => (jump ? onJump() : onSent());
  const r = await renderComposer({
    ...(props.fanId ? { fanId: props.fanId } : {}), ...(props.jump === false ? {} : { afterSend }),
  });
  r.onSend.mockImplementation(async (args) => { log.push(`send ${args.text}`); });
  return { ...r, onSent, onJump, log };
}

describe("Composer: Alt+Enter sends, then the next unread", () => {
  it.each([
    { case: "Alt+Enter", keys: "{Alt>}{Enter}{/Alt}", log: ["send hi", "jump"] },
    { case: "Enter", keys: "{Enter}", log: ["send hi", "warm"] },
    { case: "Ctrl+Alt+Enter is no jump", keys: "{Control>}{Alt>}{Enter}{/Alt}{/Control}", log: ["send hi", "warm"] },
  ])("$case", async ({ keys, log: want }) => {
    const user = userEvent.setup();
    const { log } = await renderJumpComposer();
    await user.type(textbox(), "hi");
    await user.keyboard(keys);
    await waitFor(() => expect(log).toEqual(want));
    expect(textbox().value).toBe("");
  });

  it("Option+Enter on a Mac inserts nothing: the key is claimed before the textarea sees it", async () => {
    const { onSend, onJump } = await renderJumpComposer();
    fireEvent.change(textbox(), { target: { value: "hi" } });
    const ev = fireEvent.keyDown(textbox(), { key: "Enter", altKey: true });
    expect(ev).toBe(false);
    await waitFor(() => expect(onJump).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].text).toBe("hi");
  });

  it("a held Enter sends once: auto-repeat never sends or jumps", async () => {
    const { onSend, onJump, onSent } = await renderJumpComposer();
    fireEvent.change(textbox(), { target: { value: "hi" } });
    fireEvent.keyDown(textbox(), { key: "Enter", altKey: true, repeat: true });
    fireEvent.keyDown(textbox(), { key: "Enter", repeat: true });
    fireEvent.keyDown(textbox(), { key: "Enter", ctrlKey: true, repeat: true });
    await Promise.resolve();
    expect(onSend).not.toHaveBeenCalled();
    expect(onJump).not.toHaveBeenCalled();
    expect(onSent).not.toHaveBeenCalled();
    expect(textbox().value).toBe("hi");
  });

  it("without an after-send target Alt+Enter sends like Enter", async () => {
    const user = userEvent.setup();
    const { log, onSend } = await renderJumpComposer({ jump: false });
    await user.type(textbox(), "hi");
    await user.keyboard("{Alt>}{Enter}{/Alt}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(log).toEqual(["send hi"]);
  });

  it("an IME's Alt+Enter, an empty composer and the open \"/\" list send nothing and stay", async () => {
    const user = userEvent.setup();
    const { onSend, onJump, onSent } = await renderJumpComposer();
    await user.click(textbox());
    await user.keyboard("{Alt>}{Enter}{/Alt}");
    await user.type(textbox(), "/hi");
    await user.keyboard("{Alt>}{Enter}{/Alt}");
    await user.clear(textbox());
    await user.type(textbox(), "konnichiwa");
    fireEvent.keyDown(textbox(), { key: "Enter", altKey: true, isComposing: true });
    fireEvent.keyDown(textbox(), { key: "Enter", altKey: true, keyCode: 229 });
    expect(onSend).not.toHaveBeenCalled();
    expect(onJump).not.toHaveBeenCalled();
    expect(onSent).not.toHaveBeenCalled();
  });

  it("send not delayed by warm or jump: both start only after the send was called, never awaiting it", async () => {
    const user = userEvent.setup();
    const { onSend, onSent, onJump, log } = await renderJumpComposer();
    onSend.mockImplementation((args) => { log.push(`send ${args.text}`); return new Promise<void>(() => {}); });
    await user.type(textbox(), "one{Enter}");
    await waitFor(() => expect(log).toEqual(["send one", "warm"]));
    expect(onSent.mock.invocationCallOrder[0]).toBeGreaterThan(onSend.mock.invocationCallOrder[0]);
    cleanup();

    const again = await renderJumpComposer({ fanId: 501 });
    again.onSend.mockImplementation((args) => { again.log.push(`send ${args.text}`); return new Promise<void>(() => {}); });
    await user.type(textbox(), "two");
    await user.keyboard("{Alt>}{Enter}{/Alt}");
    await waitFor(() => expect(again.log).toEqual(["send two", "jump"]));
    expect(again.onJump.mock.invocationCallOrder[0]).toBeGreaterThan(again.onSend.mock.invocationCallOrder[0]);
    expect(onJump).not.toHaveBeenCalled();
  });

  it("a scheduled Alt+Enter jumps once it is enqueued; a refused one stays, restored", async () => {
    const user = userEvent.setup();
    const { onSend, onJump } = await renderJumpComposer();
    onSend.mockImplementationOnce(() => Promise.reject(new Error("relay said no")));
    await user.type(textbox(), "later");
    await pickSendAt(user, 5);
    await user.click(textbox());
    await user.keyboard("{Alt>}{Enter}{/Alt}");
    expect(await screen.findByText(/Not scheduled — relay said no/)).toBeInTheDocument();
    expect(onJump).not.toHaveBeenCalled();
    expect(textbox().value).toBe("later");

    await user.keyboard("{Alt>}{Enter}{/Alt}");
    await waitFor(() => expect(onJump).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[1][0].scheduledAt).toBeTruthy();
  });

  it("a throwing warm leaves a scheduled send scheduled: no draft restore, no double-send", async () => {
    const user = userEvent.setup();
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    const { onSend, onSent } = await renderJumpComposer();
    onSent.mockImplementation(() => { throw new Error("warm broke"); });
    await user.type(textbox(), "later");
    await pickSendAt(user, 5);
    await user.click(textbox());
    await user.keyboard("{Enter}");
    expect(await screen.findByText(/Scheduled · sending in/)).toBeInTheDocument();
    expect(screen.queryByText(/Not scheduled/)).toBeNull();
    expect(textbox().value).toBe("");
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(logged).toHaveBeenCalled();
    logged.mockRestore();
  });

  it("the Send button lists Alt+Enter only where it jumps", async () => {
    await renderJumpComposer();
    expect(sendButton()).toHaveAttribute("title",
      "Enter to send · Shift+Enter for newline · ⌥/Alt+Enter to send, then the next unread");
    cleanup();
    await renderJumpComposer({ jump: false });
    expect(sendButton()).toHaveAttribute("title", "Enter to send · Shift+Enter for newline");
  });
});
