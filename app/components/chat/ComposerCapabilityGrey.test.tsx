import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { pickSendAt, relayGet, relayPost, renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { resetPlatformForTests, setPlatform } from "@/lib/platform";
import { RelayError } from "@/lib/relay";
import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import type { PickedTemplate } from "./TemplatePicker";

beforeEach(() => resetComposerHarness());
afterEach(() => cleanup());

const lockedPaid: PickedTemplate = {
  source: "local", text: "x", displayText: "x", mediaCount: 1, price: 9, lockedText: true,
  isWelcome: false, media: [{ id: 5, type: "photo" }], previews: [], taggedUsers: [],
};

function clientOn(platform: string, accountId = "acct-1") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: accountId, platform } as ChatterFlatAccountDTO]);
  return client;
}

const tagButton = () =>
  within(screen.getByRole("toolbar", { name: "Composer toolbar" })).getByRole("button", { name: "Tag other Creators" });

describe("Composer lock text and tag Creators by Platform", () => {
  it.each([
    ["fanvue", "Fanvue has no locked text", "Fanvue has no tagged users"],
    ["fansly", "Fansly has no locked text", "Fansly has no tagged users"],
  ])("%s: both stay on screen, greyed with the reason, and the lock still shows the draft's state", async (platform, lock, tag) => {
    const user = userEvent.setup();
    const { api } = await renderComposer({}, clientOn(platform));
    act(() => api.current!.applyTemplate(lockedPaid));

    const box = within(await screen.findByRole("group", { name: "PPV row" })).getByRole("checkbox", { name: "lock text" });
    expect(box).toHaveAttribute("aria-disabled", "true");
    expect(box).toBeChecked();
    expect(box).toHaveAttribute("title", lock);
    expect(tagButton()).toHaveAttribute("aria-disabled", "true");
    expect(tagButton()).toHaveAttribute("title", tag);

    await user.click(box);
    expect(box).toBeChecked();
    expect(screen.getByText(lock)).toHaveAttribute("role", "status");
    await user.click(tagButton());
    expect(screen.getByText(tag)).toHaveAttribute("role", "status");
    expect(screen.queryByRole("region", { name: "Tag other Creators" })).not.toBeInTheDocument();
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("tagged-friend-users"))).toBe(false);
  });

  it("shows OnlyFans lock, tags and GIF controls while the roster loads", async () => {
    const { api } = await renderComposer({}, new QueryClient());
    act(() => api.current!.applyTemplate(lockedPaid));
    const lock = await screen.findByRole("checkbox", { name: "lock text" });
    for (const control of [lock, tagButton(), gifButton()]) {
      expect(control).not.toHaveAttribute("aria-disabled", "true");
    }
  });

  it("onlyfans: lock text and the tag button stay live", async () => {
    const user = userEvent.setup();
    const { api } = await renderComposer({}, clientOn("onlyfans"));
    act(() => api.current!.applyTemplate(lockedPaid));

    const box = within(await screen.findByRole("group", { name: "PPV row" })).getByRole("checkbox", { name: "lock text" });
    expect(box).toBeEnabled();
    expect(box).not.toHaveAttribute("title");
    await user.click(box);
    expect(box).not.toBeChecked();
    expect(tagButton()).toBeEnabled();
    expect(tagButton()).toHaveAttribute("title", "Tag other Creators");
  });
});

describe("Composer lock and tags across roster changes and remounts", () => {
  it("an open tag picker closes when the roster greys tagged users", async () => {
    const user = userEvent.setup();
    const client = clientOn("onlyfans");
    await renderComposer({}, client);
    await user.click(tagButton());
    expect(await screen.findByRole("region", { name: "Tag other Creators" })).toBeInTheDocument();

    act(() => client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acct-1", platform: "fanvue" } as ChatterFlatAccountDTO]));
    await waitFor(() => expect(tagButton()).toHaveAttribute("aria-disabled", "true"));
    expect(screen.queryByRole("region", { name: "Tag other Creators" })).not.toBeInTheDocument();
  });

  it("lock and tags reset with the price on a remount (Creator switch and back) while the text survives", async () => {
    const user = userEvent.setup();
    const client = clientOn("onlyfans");
    const first = await renderComposer({}, client);
    act(() => first.api.current!.applyTemplate({ ...lockedPaid, taggedUsers: [77] }));
    const box = within(await screen.findByRole("group", { name: "PPV row" })).getByRole("checkbox", { name: "lock text" });
    expect(box).toBeChecked();
    first.unmount();

    const second = await renderComposer({}, client);
    expect(screen.getByRole("textbox")).toHaveValue("x");
    expect(screen.queryByRole("group", { name: "PPV row" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(second.onSend).toHaveBeenCalledTimes(1);
    const args = second.onSend.mock.calls[0][0];
    expect([args.text, args.price, args.lockedText ?? false, args.taggedUsers ?? []]).toEqual(["x", undefined, false, []]);
  });
});

const gifButton = () => within(screen.getByRole("toolbar", { name: "Composer toolbar" })).getByRole("button", { name: "GIF" });
const gifCalls = () => relayGet.mock.calls.filter(([p]) => String(p).includes("/giphy/"));

describe("Composer GIF picker by Platform", () => {
  it("fanvue: the GIF button greys with the reason and opens no search", async () => {
    const user = userEvent.setup();
    await renderComposer({}, clientOn("fanvue"));

    expect(gifButton()).toHaveAttribute("aria-disabled", "true");
    expect(gifButton()).toHaveAttribute("title", "Fanvue has no GIF search");
    await user.click(gifButton());
    expect(screen.getByText("Fanvue has no GIF search")).toHaveAttribute("role", "status");
    expect(screen.queryByPlaceholderText("Search GIFs…")).not.toBeInTheDocument();
    expect(gifCalls()).toEqual([]);
  });

  it.each(["onlyfans", "fansly"])("%s: the GIF button stays live and opens the picker", async (platform) => {
    const user = userEvent.setup();
    await renderComposer({}, clientOn(platform));

    expect(gifButton()).toBeEnabled();
    expect(gifButton()).toHaveAttribute("title", "Send a GIF");
    await user.click(gifButton());
    await waitFor(() => expect(gifCalls().length).toBeGreaterThan(0));
  });

  it("fanvue: a template's GIF keeps its chip and sends by id", async () => {
    const user = userEvent.setup();
    const { api, onSend } = await renderComposer({}, clientOn("fanvue"));
    act(() => api.current!.applyTemplate({ ...lockedPaid, price: 0, lockedText: false, media: [], gifId: "g-tpl", gifUrl: "u" }));

    expect(screen.getAllByRole("button", { name: "Remove GIF" })).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toMatchObject({ giphyId: "g-tpl" });
  });

  it("GIFs picked before the roster greys the picker keep their chips; the first and the trailing GIF both send", async () => {
    routeRelay("/giphy/proxy/gifs/trending", () => ({
      data: ["a", "b"].map((id) => ({ type: "gif", id: `gif-${id}`, title: `Synthetic ${id}`, images: { original: { url: `https://gif.test/${id}.gif` } } })),
      pagination: { total_count: 2, offset: 0 },
    }));
    const user = userEvent.setup();
    const client = clientOn("onlyfans");
    const { onSend } = await renderComposer({}, client);
    for (const title of ["Synthetic a", "Synthetic b"]) {
      await user.click(gifButton());
      await user.click(await screen.findByRole("button", { name: title }));
    }
    await user.click(gifButton());
    expect(await screen.findByRole("button", { name: "Synthetic a" })).toBeInTheDocument();

    act(() => client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acct-1", platform: "fanvue" } as ChatterFlatAccountDTO]));
    await waitFor(() => expect(gifButton()).toHaveAttribute("aria-disabled", "true"));
    expect(screen.queryByRole("button", { name: "Synthetic a" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove GIF" })).toHaveLength(2);

    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
    expect(onSend.mock.calls.map(([a]) => a)).toEqual([{ text: "", giphyId: "gif-a", clickedAt: expect.any(Number) }, { text: "", giphyId: "gif-b" }]);
  });
});

const ppvButton = () => within(screen.getByRole("toolbar", { name: "Composer buttons" })).getByRole("button", { name: "PPV" });
const mediaButtons = () => {
  const bar = within(screen.getByRole("toolbar", { name: "Composer toolbar" }));
  return [ppvButton(), bar.getByRole("button", { name: "Upload" }), bar.getByRole("button", { name: "Vault" })];
};

describe("Composer PPV, upload and vault by Platform", () => {
  const off = "privacy.com.br has no photo, video or PPV messages";

  it("privacy: PPV, upload and vault grey with the reason and open nothing", async () => {
    const user = userEvent.setup();
    await renderComposer({}, clientOn("privacy"));

    for (const control of mediaButtons()) {
      expect(control).toHaveAttribute("aria-disabled", "true");
      expect(control).toHaveAttribute("title", off);
      await user.click(control);
      expect(screen.getByText(off)).toHaveAttribute("role", "status");
    }
    expect(screen.queryByRole("group", { name: "PPV row" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Vault picker stub" })).not.toBeInTheDocument();
  });

  const historySyncs = () => relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync").length;

  it.each([["privacy", 0], ["onlyfans", 1]])("%s: pressing Vault warms the fan's vault history %i time(s)", async (platform, want) => {
    await renderComposer({}, clientOn(platform));
    const vault = within(screen.getByRole("toolbar", { name: "Composer toolbar" })).getByRole("button", { name: "Vault" });
    const before = historySyncs();
    fireEvent.pointerDown(vault);
    await waitFor(() => expect(historySyncs() - before).toBe(want));
  });

  it("privacy: a script with media greys Send with the reason and sends nothing", async () => {
    const user = userEvent.setup();
    const { api, onSend } = await renderComposer({}, clientOn("privacy"));
    act(() => api.current!.applyTemplate({ ...lockedPaid, price: 0, lockedText: false }));

    const send = await screen.findByRole("button", { name: "Send" });
    expect(send).toBeDisabled();
    expect(send).toHaveAttribute("title", off);
    await user.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
  });

  it.each(["onlyfans", "fansly", "fanvue"])("%s: PPV, upload and vault stay live", async (platform) => {
    const user = userEvent.setup();
    await renderComposer({}, clientOn(platform));

    for (const control of mediaButtons()) {
      expect(control).toBeEnabled();
      expect(control).not.toHaveAttribute("aria-disabled");
    }
    await user.click(ppvButton());
    expect(await screen.findByRole("group", { name: "PPV row" })).toBeInTheDocument();
  });
});

describe("Composer sends from a template or script by Platform", () => {
  const off = "privacy.com.br has no photo, video or PPV messages";
  const send = () => screen.getByRole("button", { name: "Send" });
  const message = () => screen.getByPlaceholderText(/quickly search scripts/);
  const openTimed = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(screen.getByRole("button", { name: "Timed message" }));
    return screen.findByRole("button", { name: "Start" });
  };

  it("privacy: a paid template greys Send and the timed send, and clearing it frees both", async () => {
    const user = userEvent.setup();
    const { api, onSend } = await renderComposer({}, clientOn("privacy"));
    act(() => api.current!.applyTemplate(lockedPaid));

    expect(send()).toBeDisabled();
    expect(send()).toHaveAttribute("title", off);
    const start = await openTimed(user);
    expect(start).toBeDisabled();
    expect(start).toHaveAttribute("title", off);
    await user.click(screen.getByRole("button", { name: "+5m" }));
    await user.type(message(), "{Enter}");
    expect(onSend).not.toHaveBeenCalled();

    await user.click(await screen.findByRole("button", { name: "Clear" }));
    expect(send()).toBeEnabled();
    expect(await openTimed(user)).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "+5m" }));
    await user.type(message(), "{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toMatchObject({ text: "x", scheduledAt: expect.any(String) });
    expect(onSend.mock.calls[0][0].price).toBeUndefined();
    expect(onSend.mock.calls[0][0].attached ?? []).toEqual([]);
  });

  it("privacy: a script step with only a photo is freed by removing the photo", async () => {
    const user = userEvent.setup();
    const { api } = await renderComposer({}, clientOn("privacy"));
    act(() => api.current!.applyTemplate({ ...lockedPaid, price: 0, lockedText: false }));
    expect(send()).toHaveAttribute("title", off);
    expect(send()).toBeDisabled();
    await user.click(await screen.findByRole("button", { name: "Remove attachment" }));
    expect(send()).toBeEnabled();
  });

  it.each<[string, () => QueryClient]>([
    ["onlyfans", () => clientOn("onlyfans")], ["fansly", () => clientOn("fansly")], ["fanvue", () => clientOn("fanvue")],
    ["a roster still loading", () => new QueryClient()], ["a roster without this Creator", () => clientOn("onlyfans", "acct-2")],
  ])("%s: a paid template with a photo sends", async (_name, client) => {
    const user = userEvent.setup();
    const { api, onSend } = await renderComposer({}, client());
    act(() => api.current!.applyTemplate(lockedPaid));
    expect(send()).toBeEnabled();
    await user.click(send());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toMatchObject({ price: 9 });
  });

  it("a loading roster never blocks a paid send, whatever Platform the sidebar shows", async () => {
    setPlatform("privacy");
    onTestFinished(() => { window.localStorage.clear(); resetPlatformForTests(); });
    const user = userEvent.setup();
    const { api, onSend } = await renderComposer({}, new QueryClient());
    expect(ppvButton()).toHaveAttribute("title", off);
    act(() => api.current!.applyTemplate(lockedPaid));
    expect(send()).toBeEnabled();
    await user.click(send());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
  });

  it.each([
    ["privacy", "platform_lacks:price", off],
    ["fanvue", "platform_lacks:tagged_users", "Fanvue has no tagged users"],
    ["fansly", "not_built:schedule_message", "Not available on Fansly yet"],
    ["onlyfans", "platform_lacks:price", "This platform has no photo, video or PPV messages"],
  ])("a %s schedule refused with %s after a chat switch names the Creator it was sent for", async (platform, detail, want) => {
    const user = userEvent.setup();
    const { Composer } = await import("./Composer");
    const { api, onSend, rerender } = await renderComposer({ fanId: 1, fanName: "Fan One" }, clientOn(platform));
    let refuse!: (err: Error) => void;
    onSend.mockImplementationOnce(() => new Promise<void>((_, reject) => { refuse = reject; }));
    act(() => api.current!.applyTemplate({ ...lockedPaid, price: 0, lockedText: false, media: [] }));
    await pickSendAt(user, 5);
    await user.type(message(), "{Enter}");
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    rerender(<Composer key={2} accountId="acct-2" fanId={2} fanName="Fan 2" onSend={onSend} />);
    await act(async () => refuse(new RelayError(501, { detail }, detail)));
    expect(await screen.findByText(new RegExp(`Not scheduled in the chat with Fan One — ${want}: `))).toBeInTheDocument();
  });

  it("a paid schedule sent before the roster loads is refused by the Relay with the Platform's reason", async () => {
    const user = userEvent.setup();
    const client = new QueryClient();
    const { api, onSend } = await renderComposer({}, client);
    onSend.mockImplementationOnce(async () => {
      act(() => client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acct-1", platform: "privacy" } as ChatterFlatAccountDTO]));
      throw new RelayError(501, { detail: "platform_lacks:price" }, "platform_lacks:price");
    });
    act(() => api.current!.applyTemplate(lockedPaid));
    await pickSendAt(user, 5);
    await user.type(message(), "{Enter}");
    expect(await screen.findByText(`⚠ Not scheduled — ${off}`)).toBeInTheDocument();
  });
});
