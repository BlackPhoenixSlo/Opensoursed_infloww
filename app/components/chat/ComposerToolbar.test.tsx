import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import {
  expectDomOrder, pickSendAt, relayPost, renderComposer, resetComposerHarness, routeRelay,
} from "./composerTestHarness";
import { MP } from "@/lib/messagesPro";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { Composer } from "./Composer";
import { QueryClient } from "@tanstack/react-query";

const ownerCache = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acct-1", platform: "onlyfans" }], active_account_id: null });
  return c;
};

beforeEach(() => resetComposerHarness());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

describe("Composer toolbar: the three rows", () => {
  it('"Composer buttons" holds emoji, ⚙, the quick emojis, AI, Scripts, PPV and ⏱ in order and no textbox; "Composer toolbar" holds its controls in order', async () => {
    await renderComposer({}, ownerCache());

    const row1 = screen.getByRole("toolbar", { name: "Composer buttons" });
    const buttons = within(row1);
    const quick = within(buttons.getByRole("group", { name: "Quick emojis" })).getAllByRole("button");
    const row1Buttons = [
      buttons.getByRole("button", { name: "Emoji picker" }),
      buttons.getByRole("button", { name: "Emoji favourites" }),
      ...quick,
      buttons.getByRole("button", { name: "AI" }),
      buttons.getByRole("button", { name: "Scripts" }),
      buttons.getByRole("button", { name: "PPV" }),
      buttons.getByRole("button", { name: "Timed message" }),
    ];
    expect(quick).toHaveLength(8);
    expectDomOrder(row1Buttons);
    expect(buttons.getAllByRole("button")).toEqual(row1Buttons);
    expect(buttons.queryByRole("textbox")).not.toBeInTheDocument();

    const toolbar = within(screen.getByRole("toolbar", { name: "Composer toolbar" }));
    const toolbarButtons = [
      toolbar.getByRole("button", { name: "Upload" }),
      toolbar.getByRole("button", { name: "GIF" }),
      toolbar.getByRole("button", { name: "Vault" }),
      toolbar.getByRole("button", { name: "Schedule" }),
      toolbar.getByRole("button", { name: "Tag other Creators" }),
      toolbar.getByRole("button", { name: "Aa" }),
      toolbar.getByRole("button", { name: "Translation" }),
      toolbar.getByRole("button", { name: "Send" }),
    ];
    expectDomOrder(toolbarButtons);
    expect(toolbar.getAllByRole("button")).toEqual(toolbarButtons);
    expect(toolbar.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it('the textbox is row 2: after "Composer buttons" and before "Composer toolbar"', async () => {
    await renderComposer({}, ownerCache());

    const row1 = screen.getByRole("toolbar", { name: "Composer buttons" });
    const row3 = screen.getByRole("toolbar", { name: "Composer toolbar" });
    expect(row1.contains(textbox()) || row3.contains(textbox())).toBe(false);
    expectDomOrder([row1, textbox(), row3]);
  });

  it('the PPV row opens between row 2 and row 3: after the textbox and the reply strip, before "Composer toolbar"; the notices stay above row 1 (C10)', async () => {
    const user = userEvent.setup();
    await renderComposer({
      quoted: { messageId: 1, preview: "Synthetic quote", authorName: "fan" },
      canSend: false, cannotSendReason: "Fan unsubscribed",
    }, ownerCache());

    await user.click(screen.getByRole("button", { name: "PPV" }));
    const row1 = screen.getByRole("toolbar", { name: "Composer buttons" });
    const row3 = screen.getByRole("toolbar", { name: "Composer toolbar" });
    const ppvRow = await screen.findByRole("group", { name: "PPV row" });
    const replyStrip = screen.getByText(/Replying to: Synthetic quote/);
    for (const el of [ppvRow, replyStrip]) {
      expect(row1.contains(el) || row3.contains(el) || el.contains(textbox())).toBe(false);
    }
    expectDomOrder([screen.getByText(/Fan unsubscribed/), row1, textbox(), replyStrip, ppvRow, row3]);
    expect(ppvRow.parentElement).toBe(row3.parentElement);
    expect(ppvRow.className.split(/\s+/)).toEqual(expect.arrayContaining(["px-4", "gap-2"]));
  });

  it("AI, Scripts and PPV keep their names, and each label is screen-reader text only below a 480px Thread", async () => {
    await renderComposer({ fanId: 501 }, ownerCache());

    const row1 = within(screen.getByRole("toolbar", { name: "Composer buttons" }));
    for (const name of ["AI", "Scripts", "PPV"]) {
      const pill = row1.getByRole("button", { name });
      const label = within(pill).getByText(name);
      expect(label).not.toBe(pill);
      expect(label.className.split(/\s+/)).toEqual(expect.arrayContaining(["sr-only", "@min-[480px]:not-sr-only"]));
    }
    expect(row1.getByRole("button", { name: "PPV" })).toHaveAttribute("aria-pressed", "false");
  });

  it("below md GIF stays hidden in row 3; the @ tag button shows at every width", async () => {
    await renderComposer({}, ownerCache());

    const wrapper = screen.getByRole("button", { name: "GIF" }).closest(".hidden");
    expect(wrapper?.className.split(/\s+/)).toEqual(expect.arrayContaining(["hidden", "md:contents"]));
    expect(screen.getByRole("button", { name: "Tag other Creators" }).closest(".hidden")).toBeNull();
  });

  it("a blocked chat shows the reason and Send is disabled", async () => {
    const user = userEvent.setup();
    await renderComposer({ canSend: false, cannotSendReason: "Fan unsubscribed" }, ownerCache());

    expect(screen.getByText(/Fan unsubscribed/)).toBeInTheDocument();
    await user.type(textbox(), "hi");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("Send is disabled for an empty draft, enabled after typing, and its title is the keyboard hint", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    const send = screen.getByRole("button", { name: "Send" });
    expect(send).toBeDisabled();
    expect(send).toHaveClass("bg-[var(--inf-send-idle,var(--color-bg-elev-2))]", "text-[var(--inf-send-idle-text,var(--color-fg-dim))]");
    await user.type(textbox(), "hi");
    expect(send).toBeEnabled();
    expect(send).not.toHaveClass("bg-[var(--inf-send-idle,var(--color-bg-elev-2))]");
    expect(send).toHaveAttribute("title", "Enter to send · Shift+Enter for newline");
    expect(screen.queryByText("Enter to send · Shift+Enter for newline")).not.toBeInTheDocument();
  });
});

describe("Composer toolbar: Upload, @ and Aa", () => {
  it("Vault opens the Vault picker", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    expect(screen.queryByRole("dialog", { name: "Vault picker stub" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Vault" }));
    expect(screen.getByRole("dialog", { name: "Vault picker stub" })).toBeInTheDocument();
  });

  it('Upload, titled "Upload from computer", opens the file chooser and not the Vault picker', async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());
    const click = vi.spyOn(HTMLInputElement.prototype, "click");

    const upload = screen.getByRole("button", { name: "Upload" });
    expect(upload).toHaveAttribute("title", "Upload from computer");
    await user.click(upload);

    const input = screen.getByLabelText("Upload from computer");
    expect(input).toHaveAttribute("type", "file");
    expect(input).toHaveAttribute("multiple");
    expect(input).toHaveAttribute("accept", "image/*,video/*,audio/*");
    expect(click).toHaveBeenCalledTimes(1);
    expect(click.mock.contexts[0]).toBe(input);
    expect(screen.queryByRole("dialog", { name: "Vault picker stub" })).not.toBeInTheDocument();
    click.mockRestore();
  });

  it('the @ icon is "Tag other Creators", there is no separate tag icon and no "Mention this fan" (TODO.md A5)', async () => {
    await renderComposer({}, ownerCache());

    const toolbar = screen.getByRole("toolbar", { name: "Composer toolbar" });
    const tag = within(toolbar).getByRole("button", { name: "Tag other Creators" });
    expect(tag.querySelector("svg.lucide-at-sign")).not.toBeNull();
    expect(toolbar.querySelector("svg.lucide-tag")).toBeNull();
    expect(screen.queryByRole("button", { name: "Mention" })).not.toBeInTheDocument();
    expect(screen.queryByTitle(/Mention this fan/)).not.toBeInTheDocument();
  });

  it('"Aa" toggles OF\'s formatting toolbar: pressed state, title, and the box becomes the rich editor', async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    const aa = screen.getByRole("button", { name: "Aa" });
    expect(aa).not.toHaveAttribute("aria-disabled");
    expect(aa).toHaveAttribute("aria-pressed", "false");
    expect(aa).toHaveAttribute("title", "Text formatting (bold, italic, colour, size)");
    expect(aa).toHaveClass("text-[var(--inf-composer-glyph,var(--color-fg-dim))]");
    await user.click(aa);
    expect(aa).toHaveAttribute("aria-pressed", "true");
    expect(aa).toHaveAttribute("title", "Hide text formatting");
    expect(await screen.findByRole("toolbar", { name: "Text formatting" })).toBeInTheDocument();
    expect(textbox()).not.toBeInstanceOf(HTMLTextAreaElement);
  });

  it("the AI pill is Infloww's teal-grey with a bot glyph, the Scripts pill its grey, and emoji a line smiley (page-parity 07 CP9, CP10)", async () => {
    await renderComposer({}, ownerCache());

    const row1 = within(screen.getByRole("toolbar", { name: "Composer buttons" }));
    const ai = row1.getByRole("button", { name: "AI" });
    expect(ai).toHaveClass("bg-[var(--inf-ai-pill,var(--color-bg-elev-2))]");
    expect(ai.querySelector("svg")).toHaveClass("lucide-bot");
    expect(row1.getByRole("button", { name: "Scripts" })).toHaveClass("bg-[var(--inf-scripts-pill,var(--color-bg-elev-2))]");
    expect(row1.getByRole("button", { name: "Emoji picker" }).querySelector("svg")).toHaveClass("lucide-smile");
  });
});

describe("Composer toolbar: keyboard", () => {
  it("Enter sends", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await user.type(textbox(), "hi{Enter}");

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "hi", clickedAt: expect.any(Number) });
  });

  it("Shift+Enter inserts a newline and does not send", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await user.type(textbox(), "a{Shift>}{Enter}{/Shift}b");

    expect(textbox().value).toBe("a\nb");
    expect(onSend).not.toHaveBeenCalled();
  });
});

describe("Composer toolbar: GIF and tags", () => {
  it("one picked GIF sends its GIF id", async () => {
    routeRelay("/giphy/proxy/gifs/trending", () => ({
      data: [{
        type: "gif", id: "gif-synthetic-1", title: "Synthetic wave",
        images: { original: { url: "https://gif.test/1.gif" } },
      }],
      pagination: { total_count: 1, offset: 0 },
    }));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await user.click(screen.getByRole("button", { name: "GIF" }));
    await user.click(await screen.findByRole("button", { name: "Synthetic wave" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "", giphyId: "gif-synthetic-1", clickedAt: expect.any(Number) });
  });

  async function pickCreator(user: ReturnType<typeof userEvent.setup>) {
    routeRelay("/posts/tagged-friend-users", () => ({
      items: [{ id: 7001, user: { id: 7001, name: "Creator Synthetic", username: "creator_synth" } }],
      hasMore: false,
    }));
    await user.click(screen.getByRole("button", { name: "Tag other Creators" }));
    const popover = within(await screen.findByRole("region", { name: "Tag other Creators" }));
    await user.click(await popover.findByRole("button", { name: /Creator Synthetic/ }));
    return popover;
  }

  it("one tagged Creator sends taggedUsers", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    const popover = await pickCreator(user);
    await user.click(popover.getByRole("button", { name: "Add" }));
    await user.type(textbox(), "hi");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "hi", taggedUsers: [7001], clickedAt: expect.any(Number) });
  });

  it('"Tag other Creators" stages picks until "Add", which shows the chip and closes the popover', async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    const popover = await pickCreator(user);
    expect(popover.getByText("Tag other Creators")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Creator Synthetic" })).not.toBeInTheDocument();

    await user.click(popover.getByRole("button", { name: "Add" }));

    expect(screen.getByRole("button", { name: "Remove Creator Synthetic" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Tag other Creators" })).not.toBeInTheDocument();
  });

  it('a pick without "Add" is not sent', async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await pickCreator(user);
    await user.type(textbox(), "hi");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "hi", clickedAt: expect.any(Number) });
  });

  it('omits the dead "More" / "Release form" controls from Tag other Creators', async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    await user.click(screen.getByRole("button", { name: "Tag other Creators" }));
    const popover = within(await screen.findByRole("region", { name: "Tag other Creators" }));
    expect(popover.queryByRole("button", { name: "More" })).toBeNull();
    expect(popover.queryByRole("button", { name: "Release form" })).toBeNull();
  });
});

async function pickScript(user: ReturnType<typeof userEvent.setup>, name: RegExp) {
  await user.click(await screen.findByRole("button", { name }));
  await waitFor(() => expect(screen.queryByRole("button", { name })).not.toBeInTheDocument());
}

describe('Composer toolbar: "Scripts"', () => {
  it('"Scripts": step 1 of a two-step Script loads text, price and media, and after Send step 2 is suggested', async () => {
    const step = (n: number, text: string) => ({
      id: 8800 + n, account_id: "acct-1", title: `Synthetic step ${n}`, text,
      price: 15, locked_text: false, media: [{ id: 9200 + n, type: "photo" }],
      script_id: "synthetic-script", script_step: n,
    });
    routeRelay("/admin/saved-replies", () => ({
      list: [step(1, "Synthetic opener"), step(2, "Synthetic follow-up")],
    }));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());

    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await pickScript(user, /Synthetic opener/);

    expect(textbox().value).toBe("Synthetic opener");
    for (const input of screen.getAllByRole("textbox", { name: "PPV price" })) {
      expect((input as HTMLInputElement).value).toBe("15");
    }
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({
      text: "Synthetic opener", price: 15, lockedText: false,
      attached: [{ id: 9201, type: "photo", files: null }], savedReplyId: 8801,
      script: { scriptId: "synthetic-script", scriptStep: 1 },
      clickedAt: expect.any(Number),
    });
    expect(await screen.findByText(/Next in “synthetic-script” · step 2/)).toBeInTheDocument();
  });

  it("double-clicking a Script sends it once, as a pick and Send would", async () => {
    routeRelay("/admin/saved-replies", () => ({
      list: [{
        id: 8801, account_id: "acct-1", title: "Synthetic step 1", text: "Synthetic opener",
        price: 15, locked_text: false, media: [{ id: 9201, type: "photo" }],
        script_id: "synthetic-script", script_step: 1,
      }],
    }));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());

    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await user.dblClick(await screen.findByRole("button", { name: /Synthetic opener/ }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({
      text: "Synthetic opener", price: 15, lockedText: false,
      attached: [{ id: 9201, type: "photo", files: null }], savedReplyId: 8801,
      script: { scriptId: "synthetic-script", scriptStep: 1 },
      clickedAt: expect.any(Number),
    });
    expect(screen.queryByRole("button", { name: /Synthetic opener/ })).not.toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 300));
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(textbox().value).toBe("");
  });

  function serveQuickScript(extra: object = {}) {
    routeRelay("/admin/saved-replies", () => ({
      list: [{
        id: 8801, account_id: "acct-1", title: "Quick script", text: "Synthetic quick script",
        price: 15, locked_text: false, media: [{ id: 9201, type: "photo" }],
        script_id: "synthetic-script", script_step: 1, ...extra,
      }],
    }));
  }

  it.each(["outside press", "fan change", "Creator change"])("cancels a queued script insert on %s", async (event) => {
    serveQuickScript();
    const user = userEvent.setup();
    const { onSend, rerender } = await renderComposer({ fanId: 501 });
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    const script = await screen.findByRole("button", { name: /Synthetic quick script/ });
    fireEvent.click(script);
    if (event === "outside press") fireEvent.pointerDown(textbox());
    else if (event === "fan change") rerender(<Composer accountId="acct-1" fanId={502} onSend={onSend} />);
    else rerender(<Composer accountId="acct-2" fanId={501} onSend={onSend} />);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 300)); });
    expect(textbox().value).toBe("");
    expect(onSend).not.toHaveBeenCalled();
  });

  it.each(["fan", "Creator", "same recipient"])("binds paid script confirmation to the %s", async (change) => {
    serveQuickScript({ removed_media_ids: [9201] });
    const user = userEvent.setup();
    const onSend = vi.fn();
    const { rerender } = await renderComposer({ fanId: 501, onSend });
    const withConfirm = (accountId: string, fanId: number) => (
      <>
        <Composer accountId={accountId} fanId={fanId} onSend={onSend} />
        <IfConfirmHost />
      </>
    );
    rerender(withConfirm("acct-1", 501));
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await user.dblClick(await screen.findByRole("button", { name: /Synthetic quick script/ }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm" });
    expect(within(dialog).getByText(/Send it anyway\?/)).toBeInTheDocument();
    if (change === "fan") rerender(withConfirm("acct-1", 502));
    if (change === "Creator") rerender(withConfirm("acct-2", 501));
    await user.click(within(dialog).getByRole("button", { name: "OK" }));
    if (change === "same recipient") {
      expect(onSend).toHaveBeenCalledTimes(1);
      expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ price: 15, text: "Synthetic quick script" }));
    } else {
      expect(onSend).not.toHaveBeenCalled();
      expect(textbox().value).toBe("");
    }
  });

  it.each([
    ["double-click", "pending"], ["double-click", "failed"],
    ["click then Send", "pending"], ["click then Send", "failed"],
  ])("%s sends a vault-media script without waiting for a %s bought check", async (how, check) => {
    serveQuickScript();
    routeRelay("/admin/vault/fan-history?", () => new Promise(() => {}));
    relayPost.mockImplementation((path: string) => {
      if (path !== "/admin/vault/fan-history/sync") return Promise.resolve({});
      return check === "failed" ? Promise.reject(new Error("sync 502")) : new Promise(() => {});
    });
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    const script = await screen.findByRole("button", { name: /Synthetic quick script/ });
    if (how === "double-click") await user.dblClick(script);
    else {
      await user.click(script);
      await waitFor(() => expect(textbox().value).toBe("Synthetic quick script"));
      await user.click(screen.getByRole("button", { name: "Send" }));
    }
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1), { timeout: 1000 });
    expect(onSend).toHaveBeenCalledWith(expect.objectContaining({
      price: 15, attached: [expect.objectContaining({ id: 9201 })],
    }));
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync").length).toBeGreaterThan(0);
  });

  it("a slash pick of a vault-media script starts fan-history/sync in the background and inserts at once", async () => {
    serveQuickScript();
    relayPost.mockImplementation((path: string) =>
      path === "/admin/vault/fan-history/sync" ? new Promise(() => {}) : Promise.resolve({}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });
    await user.type(textbox(), "/quick");
    await screen.findByRole("button", { name: /Synthetic quick script/ });
    await user.keyboard("{Enter}");
    await waitFor(() => expect(textbox().value).toBe("Synthetic quick script"));
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync")).toHaveLength(1);
    expect(onSend).not.toHaveBeenCalled();
  });

  const payloads: unknown[] = [];
  it.each([
    ["partly bought", () => ({ by_media: { 9201: { was_purchased: true } } })],
    ["all bought", () => ({ by_media: { 9201: { was_purchased: true }, 9202: { was_purchased: true } } })],
    ["still loading", () => new Promise(() => {})],
    ["failed", () => Promise.reject(new Error("offline"))],
  ])("double-click sends the same way when the bought history is %s", async (_name, history) => {
    routeRelay("/admin/saved-replies", () => ({
      list: [{
        id: 8801, account_id: "acct-1", title: "Bundle", text: "Synthetic bundle",
        price: 15, locked_text: false, media: [{ id: 9201, type: "photo" }, { id: 9202, type: "photo" }],
        script_id: "synthetic-script", script_step: 1,
      }],
    }));
    const vaultRead = vi.fn(history as () => unknown);
    routeRelay("/admin/vault/fan-history?", vaultRead);
    const user = userEvent.setup();
    const onSend = vi.fn();
    const { rerender } = await renderComposer({ fanId: 501, onSend });
    rerender(<><Composer accountId="acct-1" fanId={501} onSend={onSend} /><IfConfirmHost /></>);
    await waitFor(() => expect(vaultRead).toHaveBeenCalled());
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await user.dblClick(await screen.findByRole("button", { name: /Synthetic bundle/ }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("dialog", { name: "Confirm" })).not.toBeInTheDocument();
    const { clickedAt: _clickedAt, ...payload } = onSend.mock.calls[0][0];
    payloads.push(payload);
    expect(payload).toEqual(payloads[0]);
  });

  it("starts fan-history/sync on pointer-down of the Vault button", async () => {
    await renderComposer({ fanId: 501 });
    expect(relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync")).toHaveLength(0);
    fireEvent.pointerDown(screen.getByRole("button", { name: "Vault" }));
    await waitFor(() =>
      expect(relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync")).toHaveLength(1));
  });

  it.each(["Vault", "Scripts"])("resting on the %s button starts one fan-history/sync; passing over it starts none", async (name) => {
    await renderComposer({ fanId: 501 });
    const syncs = () => relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync").length;
    const button = screen.getByRole("button", { name });
    vi.useFakeTimers();
    fireEvent.pointerEnter(button);
    await act(() => vi.advanceTimersByTimeAsync(60));
    fireEvent.pointerLeave(button);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(syncs()).toBe(0);
    fireEvent.pointerEnter(button);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(syncs()).toBe(1);
    fireEvent.pointerDown(button);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(syncs()).toBe(1);
  });

  it("inserts without sending with sensitive words", async () => {
    serveQuickScript();
    const wordRead = vi.fn(() => ({ words: ["QUICK SCRIPT"] }));
    routeRelay("/admin/sensitive-words?", wordRead);
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 });
    await waitFor(() => expect(wordRead).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await user.dblClick(await screen.findByRole("button", { name: /Synthetic quick script/ }));

    expect(await screen.findByText("Sensitive words — inserted, not sent")).toBeInTheDocument();
    expect(textbox().value).toBe("Synthetic quick script");
    expect(onSend).not.toHaveBeenCalled();
  });

  it("shows a refusal when a double-clicked script cannot be sent", async () => {
    serveQuickScript();
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501, canSend: false });
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await user.dblClick(await screen.findByRole("button", { name: /Synthetic quick script/ }));
    expect(await screen.findByText("Sending is unavailable — nothing sent")).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("two templates at the next step show one chip each, by title; tapping one loads that one (4.16)", async () => {
    const reply = (id: number, step: number, title: string, text: string) => ({
      id, account_id: "acct-1", title, text, price: 0, locked_text: false, media: [],
      script_id: "synthetic-script", script_step: step,
    });
    routeRelay("/admin/saved-replies", () => ({
      list: [
        reply(8811, 1, "Synthetic opener", "Synthetic opener"),
        reply(8812, 2, "Bought", "Synthetic thanks"),
        reply(8813, 2, "Not bought", "Synthetic nudge"),
      ],
    }));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());

    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await pickScript(user, /Synthetic opener/);
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));

    expect(await screen.findByText(/Next in “synthetic-script” · step 2\.1$/)).toBeInTheDocument();
    expect(screen.getByText(/Next in “synthetic-script” · step 2\.2$/)).toBeInTheDocument();
    expect(screen.getByText("Bought:")).toBeInTheDocument();
    await user.click(screen.getByText("Not bought:"));
    expect(textbox().value).toBe("Synthetic nudge");
  });
});

describe('Composer toolbar: "/" + keyword searches Scripts', () => {
  const step = (n: number, text: string) => ({
    id: 8800 + n, account_id: "acct-1", title: `Synthetic step ${n}`, text,
    price: 15, locked_text: false, media: [{ id: 9200 + n, type: "photo" }],
    script_id: "synthetic-script", script_step: n,
  });
  const routeScripts = () => routeRelay("/admin/saved-replies", () => ({
    list: [step(1, "Synthetic opener"), step(2, "Synthetic follow-up")],
  }));
  const STEP_1_SEND = {
    text: "Synthetic opener", price: 15, lockedText: false,
    attached: [{ id: 9201, type: "photo", files: null }], savedReplyId: 8801,
    script: { scriptId: "synthetic-script", scriptStep: 1 }, clickedAt: expect.any(Number),
  };

  it('"/opener" lists only the matching Script with focus kept in the textbox; Enter loads its text, price and media without a send, and Send then carries what a "Scripts" pick and Send carry', async () => {
    routeScripts();
    const user = userEvent.setup();
    const pill = await renderComposer({ fanId: 501 }, ownerCache());
    await user.click(screen.getByRole("button", { name: "Scripts" }));
    await pickScript(user, /Synthetic opener/);
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(pill.onSend).toHaveBeenCalledTimes(1));
    const pillArgs = pill.onSend.mock.calls[0][0];
    expect(pillArgs).toEqual(STEP_1_SEND);
    cleanup();
    resetComposerHarness();

    routeScripts();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());
    await user.type(textbox(), "/opener");

    expect(await screen.findByRole("button", { name: /Synthetic opener/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Synthetic follow-up/ })).not.toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 60));
    expect(textbox()).toHaveFocus();

    await user.keyboard("{Enter}");

    expect(textbox().value).toBe("Synthetic opener");
    for (const input of screen.getAllByRole("textbox", { name: "PPV price" })) {
      expect((input as HTMLInputElement).value).toBe("15");
    }
    expect(screen.queryByRole("button", { name: /Synthetic opener/ })).not.toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual(STEP_1_SEND);
  });

  it('"/" alone lists every Script', async () => {
    routeScripts();
    const user = userEvent.setup();
    await renderComposer({ fanId: 501 }, ownerCache());

    await user.type(textbox(), "/");

    expect(await screen.findByText("Synthetic opener")).toBeInTheDocument();
    expect(screen.getByText("Synthetic follow-up")).toBeInTheDocument();
  });

  it("Escape closes the list while extending the token, reopens on backspace below it, and closes only the list", async () => {
    routeScripts();
    const user = userEvent.setup();
    await renderComposer({ fanId: 501 }, ownerCache());
    await user.type(textbox(), "/synth");
    await screen.findByText("Synthetic opener");
    const windowEscape = vi.fn((e: KeyboardEvent) => { if (e.key === "Escape") return e.key; });
    window.addEventListener("keydown", windowEscape);

    await user.keyboard("{Escape}");

    window.removeEventListener("keydown", windowEscape);
    expect(windowEscape).not.toHaveBeenCalled();
    expect(screen.queryByText("Synthetic opener")).not.toBeInTheDocument();
    expect(textbox().value).toBe("/synth");

    await user.type(textbox(), "e");
    expect(screen.queryByText("Synthetic opener")).not.toBeInTheDocument();

    await user.type(textbox(), "{Backspace}{Backspace}");
    expect(await screen.findByText("Synthetic opener")).toBeInTheDocument();
  });

  it('Enter with no match sends nothing; Send still sends the "/word" draft as typed', async () => {
    routeScripts();
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());
    await user.type(textbox(), "/nomatch");
    expect(await screen.findByText("No data")).toBeInTheDocument();

    await user.keyboard("{Enter}");

    expect(textbox().value).toBe("/nomatch");
    expect(onSend).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "/nomatch", clickedAt: expect.any(Number) });
  });

  it('with "/opener" as the draft, Enter on a focused Send sends "/opener" as typed and loads no Script', async () => {
    routeScripts();
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());
    await user.type(textbox(), "/opener");
    await screen.findByRole("button", { name: /Synthetic opener/ });

    screen.getByRole("button", { name: "Send" }).focus();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "/opener", clickedAt: expect.any(Number) });
    expect(textbox().value).not.toBe("Synthetic opener");
    expect(screen.queryByRole("textbox", { name: "PPV price" })).not.toBeInTheDocument();
  });

  it('a draft not starting with "/" opens no list and sends on Enter; Shift+Enter still adds a newline', async () => {
    routeScripts();
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 501 }, ownerCache());

    await user.type(textbox(), "/opener{Shift>}{Enter}{/Shift}x");
    expect(textbox().value).toBe("/opener\nx");
    expect(screen.queryByRole("button", { name: /Synthetic opener/ })).not.toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();

    await user.clear(textbox());
    await user.type(textbox(), "see /opener{Enter}");

    expect(screen.queryByRole("button", { name: /Synthetic opener/ })).not.toBeInTheDocument();
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "see /opener", clickedAt: expect.any(Number) });
  });
});

describe("Composer toolbar: what the \"+\" Extras overflow held (TODO.md A2, A3)", () => {
  it("attaching media opens the PPV row with its price and shows free previews inline, enabled only with a price > 0", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());
    const ppvRow = () => screen.queryByRole("group", { name: "PPV row" });

    expect(ppvRow()).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Vault" }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));

    const row = within(ppvRow()!);
    expect(screen.getByRole("button", { name: "PPV" })).toHaveAttribute("aria-pressed", "true");
    const price = row.getByRole("textbox", { name: "PPV price" });
    const previews = within(row.getByRole("group", { name: "Free previews" }));
    expect(previews.getByText("0/2")).toBeInTheDocument();
    expect(previews.getByRole("button", { name: "More free previews" })).toBeEnabled();

    await user.clear(price);
    expect(previews.getByRole("button", { name: "More free previews" })).toBeDisabled();
    await user.type(price, "5");
    await user.click(previews.getByRole("button", { name: "More free previews" }));
    expect(previews.getByText("1/2")).toBeInTheDocument();
  });

  it("without media there is no free previews stepper", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    await user.click(screen.getByRole("button", { name: "PPV" }));
    await user.type(screen.getByRole("textbox", { name: "PPV price" }), "5");
    expect(screen.queryByRole("group", { name: "Free previews" })).not.toBeInTheDocument();
  });

  it("price 0 on attached media sends it for free (A3)", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await user.click(screen.getByRole("button", { name: "Vault" }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    const price = screen.getByRole("textbox", { name: "PPV price" });
    await user.clear(price);
    await user.type(price, "0");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].price).toBeUndefined();
    expect(onSend.mock.calls[0][0].attached).toHaveLength(2);
  });

  it('⏱ "+15m" turns schedule mode on and sets "at" to now plus 15 minutes without sending', async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-13T10:00:00.000Z"));
    const user = userEvent.setup();
    const { onSend } = await renderComposer({}, ownerCache());

    await user.type(textbox(), "hi");
    await pickSendAt(user, 15);

    expect(screen.queryByRole("region", { name: "Timed message" })).not.toBeInTheDocument();
    const at = screen.getByLabelText("Send at") as HTMLInputElement;
    expect(new Date(at.value).toISOString()).toBe("2026-10-13T10:15:00.000Z");
    expect(screen.getByRole("button", {
      name: "Schedule", description: "Enter to send · Shift+Enter for newline",
    })).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("a quick emoji inserts itself into the draft", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    await user.type(textbox(), "hi");
    const quick = within(screen.getByRole("group", { name: "Quick emojis" })).getAllByRole("button");
    await user.click(quick[0]);

    expect(textbox().value).toBe(`hi${quick[0].textContent}`);
  });
});

describe("Composer toolbar: popover placement", () => {
  const classes = (el: HTMLElement) => el.className.split(/\s+/);

  it("⚙'s panel carries popStart's classes: its left edge on ⚙'s, 8px above (C13)", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    await user.click(screen.getByRole("button", { name: "Emoji favourites" }));
    const panel = classes(await screen.findByRole("region", { name: "Emoji favourites" }));
    expect(MP.ours.ComposerToolbar.popStart.split(" ")).toEqual(["left-0", "mb-2"]);
    expect(panel).toEqual(expect.arrayContaining(MP.ours.ComposerToolbar.popStart.split(" ")));
    expect(panel).not.toContain("right-0");
  });

  it("⚙'s panel is never taller than the room above ⚙, so a tall composer on a phone keeps its head on screen", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());
    const gear = screen.getByRole("button", { name: "Emoji favourites" });
    vi.spyOn(gear.parentElement!, "getBoundingClientRect").mockReturnValue({ top: 300 } as DOMRect);

    await user.click(gear);
    const panel = await screen.findByRole("region", { name: "Emoji favourites" });
    expect(panel.style.maxHeight).toBe("284px");
  });

  it("⏱ keeps the shared pop: their right edge on the trigger's, 8px above", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());

    for (const name of ["Timed message"]) {
      await user.click(screen.getByRole("button", { name }));
      const panel = classes(screen.getByRole("region", { name }));
      expect(panel).toEqual(expect.arrayContaining(["right-0", "mb-2"]));
      expect(panel).not.toContain("left-0");
      await user.click(screen.getByRole("button", { name }));
    }
  });
});

describe("Composer toolbar: emoji favourites", () => {
  it("⚙ starts from the quick emojis; Save makes the picks the quick emoji row, which persists (TODO.md A1)", async () => {
    const user = userEvent.setup();
    await renderComposer({}, ownerCache());
    const quickRow = () =>
      within(screen.getByRole("group", { name: "Quick emojis" })).getAllByRole("button").map((b) => b.textContent);
    const defaults = quickRow();
    expect(defaults).toHaveLength(8);

    await user.click(screen.getByRole("button", { name: "Emoji favourites" }));
    const editor = within(screen.getByRole("region", { name: "Emoji favourites" }));
    expect(editor.getByText("8/40")).toBeInTheDocument();
    const toggles = within(editor.getByRole("group", { name: "Emojis" })).getAllByRole("button");
    const extra = toggles.find((t) => !defaults.includes(t.textContent))!;
    await user.click(extra);
    await user.click(editor.getByRole("button", { name: "Save" }));

    const saved = [...defaults, extra.textContent];
    expect(quickRow()).toEqual(saved);
    expect(JSON.parse(localStorage.getItem("chatterly:emoji_favourites") ?? "null")).toEqual(saved);

    cleanup();
    await renderComposer({}, ownerCache());
    await waitFor(() => expect(quickRow()).toEqual(saved));
    await user.click(within(screen.getByRole("group", { name: "Quick emojis" })).getAllByRole("button")[8]);
    expect(textbox().value).toBe(extra.textContent);
  });

  describe("from an empty saved list", () => {
    beforeEach(() => localStorage.setItem("chatterly:emoji_favourites", "[]"));

    async function pickForty(user: ReturnType<typeof userEvent.setup>) {
      await user.click(screen.getByRole("button", { name: "Emoji favourites" }));
      const editor = within(screen.getByRole("region", { name: "Emoji favourites" }));
      const toggles = within(editor.getByRole("group", { name: "Emojis" })).getAllByRole("button");
      const order = toggles.slice(0, 40).reverse();
      for (const toggle of order) await user.click(toggle);
      return { editor, toggles, picked: order.map((t) => t.textContent) };
    }

    it("at 40/40 the 41st toggle is disabled, and removing one frees it", async () => {
      const user = userEvent.setup();
      await renderComposer({}, ownerCache());

      const { editor, toggles } = await pickForty(user);

      expect(editor.getByText("40/40")).toBeInTheDocument();
      expect(toggles[40]).toBeDisabled();
      expect(toggles[0]).toHaveAttribute("aria-pressed", "true");
      await user.click(toggles[0]);
      expect(editor.getByText("39/40")).toBeInTheDocument();
      expect(toggles[40]).toBeEnabled();
    });

    it('"Save" writes the 40 favourites in pick order and closes the editor; "Cancel" discards', async () => {
      const user = userEvent.setup();
      await renderComposer({}, ownerCache());

      const { editor, picked } = await pickForty(user);
      await user.click(editor.getByRole("button", { name: "Save" }));

      expect(JSON.parse(localStorage.getItem("chatterly:emoji_favourites") ?? "null")).toEqual(picked);
      expect(screen.queryByRole("region", { name: "Emoji favourites" })).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Emoji favourites" }));
      const reopened = within(screen.getByRole("region", { name: "Emoji favourites" }));
      expect(reopened.getByText("40/40")).toBeInTheDocument();
      await user.click(within(reopened.getByRole("group", { name: "Emojis" })).getAllByRole("button")[0]);
      await user.click(reopened.getByRole("button", { name: "Cancel" }));
      expect(JSON.parse(localStorage.getItem("chatterly:emoji_favourites") ?? "null")).toHaveLength(40);
    });

    it('reopening the emoji picker shows "Favourites" first', async () => {
      const user = userEvent.setup();
      await renderComposer({}, ownerCache());
      const picker = screen.getByRole("button", { name: "Emoji picker" });

      await user.click(picker);
      expect(screen.queryByRole("button", { name: "Favourites" })).not.toBeInTheDocument();
      await user.click(picker);

      const { editor, picked } = await pickForty(user);
      await user.click(editor.getByRole("button", { name: "Save" }));
      await user.click(picker);

      const favourites = screen.getByRole("button", { name: "Favourites" });
      expect(favourites).toHaveAttribute("aria-pressed", "true");
      expectDomOrder([favourites, screen.getByTitle("flirty")]);
      const grid = favourites.parentElement!.nextElementSibling as HTMLElement;
      expect(within(grid).getAllByRole("button").map((b) => b.textContent)).toEqual(picked);
    });
  });
});
