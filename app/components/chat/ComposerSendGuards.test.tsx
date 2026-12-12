import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { renderComposer, resetComposerHarness } from "./composerTestHarness";

beforeEach(() => resetComposerHarness());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;
const sendButton = () => screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;

describe("Composer: send guards", () => {
  it("a price under $3 says \"Minimum $3 USD or free\" and holds Send; $3 or free sends", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });
    await user.type(textbox(), "unlock me");
    await user.click(screen.getByRole("button", { name: "PPV" }));
    const [price] = await screen.findAllByRole("textbox", { name: "PPV price" });

    await user.type(price, "2.5");
    expect(screen.getByRole("alert").textContent).toBe("⚠ Minimum $3 USD or free");
    expect(sendButton().disabled).toBe(true);
    await user.type(textbox(), "{Enter}");
    expect(onSend).not.toHaveBeenCalled();

    await user.clear(price);
    await user.type(price, "3");
    expect(sendButton().disabled).toBe(true);
    expect(sendButton().title).toBe("Add media or lock the text to set a price");
    await user.click(screen.getByRole("checkbox", { name: "lock text" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(sendButton());
    await waitFor(() => expect(onSend).toHaveBeenCalledWith({ text: "unlock me", price: 3, lockedText: true, clickedAt: expect.any(Number) }));
  });

  it("back-to-back sends both go at once, no wait between them", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });

    await user.type(textbox(), "one{Enter}");
    await user.type(textbox(), "two{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
    expect(onSend).toHaveBeenLastCalledWith({ text: "two", clickedAt: expect.any(Number) });
    expect(textbox().value).toBe("");
    expect(screen.queryByText(/Wait 3 seconds/)).toBeNull();
  });

  it("the draft clears at once on Send", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });
    await user.type(textbox(), "go{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(textbox().value).toBe(""));
  });
});
