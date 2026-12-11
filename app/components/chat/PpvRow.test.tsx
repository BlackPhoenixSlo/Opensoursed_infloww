import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import {
  FIXTURE_MEDIA, expectDomOrder, pickSendAt, renderComposer, resetComposerHarness,
} from "./composerTestHarness";

beforeEach(() => resetComposerHarness());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function priceInputs() {
  return screen.getAllByRole("textbox", { name: "PPV price" }) as HTMLInputElement[];
}

const ppvPill = () =>
  within(screen.getByRole("toolbar", { name: "Composer buttons" })).getByRole("button", { name: "PPV" });
const ppvRow = () => screen.queryByRole("group", { name: "PPV row" });
const rowTiles = () =>
  within(screen.getByRole("group", { name: "PPV row" }))
    .getAllByRole("button", { name: "Remove attachment" })
    .map((x) => x.parentElement as HTMLElement);

describe("PPV row: the pill and the row", () => {
  it('the "PPV" pill toggles aria-pressed and the "PPV row"; the row holds PPV, $, lock text, at and Clear in order', async () => {
    const user = userEvent.setup();
    await renderComposer();

    expect(ppvPill()).toHaveAttribute("aria-pressed", "false");
    expect(ppvRow()).not.toBeInTheDocument();
    await user.click(ppvPill());
    expect(ppvPill()).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByRole("group", { name: "PPV row" })).toBeInTheDocument();
    await user.click(ppvPill());
    expect(ppvPill()).toHaveAttribute("aria-pressed", "false");
    expect(ppvRow()).not.toBeInTheDocument();

    await user.click(ppvPill());
    await user.click(screen.getByRole("button", { description: "Schedule send for later" }));
    const row = within(ppvRow()!);
    expectDomOrder([
      row.getByText("PPV"),
      row.getByRole("textbox", { name: "PPV price" }),
      row.getByRole("checkbox", { name: "lock text" }),
      row.getByText("at"),
      row.getByRole("button", { name: "Clear" }),
    ]);
  });

  it("applyTemplate with a price and two media opens the row with two 64px (80px desktop) tiles", async () => {
    const { api } = await renderComposer();

    act(() => api.current!.applyTemplate({
      source: "local", text: "Synthetic set", displayText: "Synthetic set", mediaCount: 2,
      price: 18, lockedText: false, isWelcome: false, media: FIXTURE_MEDIA,
      previews: [], taggedUsers: [],
    }));

    expect(await screen.findByRole("group", { name: "PPV row" })).toBeInTheDocument();
    expect(priceInputs()[0].value).toBe("18");
    const tiles = rowTiles();
    expect(tiles).toHaveLength(2);
    for (const tile of tiles) expect(tile).toHaveClass("size-16", "md:size-20");
  });

  it("clicking a photo tile opens the image lightbox, a video tile the video player, and ✕ removes without opening", async () => {
    const user = userEvent.setup();
    const { api } = await renderComposer();
    act(() => api.current!.applyTemplate({
      source: "local", text: "Synthetic set", displayText: "Synthetic set", mediaCount: 2,
      price: 18, lockedText: false, isWelcome: false,
      media: [FIXTURE_MEDIA[0], { ...FIXTURE_MEDIA[1], files: { full: { url: "https://cdn/clip.mp4" } } }],
      previews: [], taggedUsers: [],
    }));

    await user.click(await screen.findByRole("button", { name: "Preview attachment 1" }));
    expect(await screen.findByRole("dialog", { name: "Image" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Image" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Preview attachment 2" }));
    expect(await screen.findByRole("dialog", { name: "Video preview" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close (Esc)" }));
    expect(screen.queryByRole("dialog", { name: "Video preview" })).not.toBeInTheDocument();

    await user.click(rowTiles()[0].querySelector("button")!);
    expect(rowTiles()).toHaveLength(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens a fresh photo claim directly from its local blob", async () => {
    const user = userEvent.setup();
    const { api } = await renderComposer();
    act(() => api.current!.applyTemplate({
      source: "local", text: "", displayText: "", mediaCount: 1,
      price: 18, lockedText: false, isWelcome: false,
      media: [{ id: -1, type: "photo", _localPreview: "blob:fresh-photo" }],
      previews: [], taggedUsers: [],
    }));

    await user.click(await screen.findByRole("button", { name: "Preview attachment 1" }));
    const dialog = await screen.findByRole("dialog", { name: "Image" });
    expect(dialog.querySelector("img")).toHaveAttribute("src", "blob:fresh-photo");
  });

  it('while the row holds media the "PPV" pill is aria-disabled, says Clear closes it, and a click keeps the row', async () => {
    const user = userEvent.setup();
    await renderComposer();

    await user.click(screen.getByRole("button", { name: /vault/i }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    expect(ppvPill()).toHaveAttribute("aria-disabled", "true");
    expect(ppvPill()).not.toBeDisabled();
    expect(ppvPill()).toHaveAttribute("title", expect.stringMatching(/Clear empties and closes it/));
    await user.click(ppvPill());
    expect(ppvRow()).toBeInTheDocument();
    expect(ppvPill()).toHaveAttribute("aria-pressed", "true");
  });

  it('"Clear" empties the row, keeps the text and hides the row', async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hi");
    await user.click(screen.getByRole("button", { name: /vault/i }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    await user.click(screen.getByRole("checkbox", { name: "lock text" }));
    await user.click(screen.getByRole("button", { description: "Schedule send for later" }));
    await pickSendAt(user, 30);
    await user.click(screen.getByRole("button", { name: "More free previews" }));

    await user.click(within(ppvRow()!).getByRole("button", { name: "Clear" }));

    expect(ppvRow()).not.toBeInTheDocument();
    expect(ppvPill()).toHaveAttribute("aria-pressed", "false");
    expect((screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement).value).toBe("hi");
    await user.click(ppvPill());
    expect(priceInputs()[0].value).toBe("");
    expect(screen.getByRole("checkbox", { name: "lock text" })).not.toBeChecked();
    expect(within(ppvRow()!).queryByText("at")).not.toBeInTheDocument();
    expect(within(ppvRow()!).queryByRole("button", { name: "Remove attachment" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { description: "Schedule send for later" }));
    expect((screen.getByLabelText("Send at") as HTMLInputElement).value).toBe("");
    await user.click(screen.getByRole("button", { description: "Schedule send for later" }));

    await user.click(screen.getByRole("button", { name: /vault/i }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({
      text: "hi", price: 25, lockedText: false, attached: FIXTURE_MEDIA,
      clickedAt: expect.any(Number),
    });
  });
});

describe("PPV row: price and lock text", () => {
  it('"hi" at 12.5 with lock text ticked sends text, price and locked text; lock text starts unticked', async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await user.click(ppvPill());
    await user.type(priceInputs()[0], "12.5");
    const lock = screen.getByRole("checkbox", { name: "lock text" });
    expect(lock).not.toBeChecked();
    await user.click(lock);
    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hi");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "hi", price: 12.5, lockedText: true, clickedAt: expect.any(Number) });
  });

  it("with an empty price the send carries no price", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hi");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toEqual({ text: "hi", clickedAt: expect.any(Number) });
    expect(onSend.mock.calls[0][0]).not.toHaveProperty("price");
  });
});

describe("PPV row: vault media and free previews", () => {
  async function pickFixtureMedia(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole("button", { name: /vault/i }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
  }

  it("Enter previews the tile and activates the remove button independently", async () => {
    const user = userEvent.setup();
    await renderComposer();
    await pickFixtureMedia(user);

    screen.getByRole("button", { name: "Preview attachment 1" }).focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");

    screen.getAllByRole("button", { name: "Remove attachment" })[0].focus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(rowTiles()).toHaveLength(1);
  });

  it("two picked media at $10 and $25 price the send at 25 and carry both in pick order", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await pickFixtureMedia(user);
    expect(ppvRow()).toBeInTheDocument();
    expect(priceInputs()).toHaveLength(1);
    expect(rowTiles()).toHaveLength(2);
    for (const input of priceInputs()) expect(Number(input.value)).toBe(25);
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].attached?.map((m) => m.id)).toEqual([9102, 9101]);
    expect(onSend).toHaveBeenCalledWith({
      text: "", price: 25, lockedText: false, attached: FIXTURE_MEDIA,
      clickedAt: expect.any(Number),
    });
  });

  it("with one free preview the send carries the first media's id as the preview", async () => {
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await pickFixtureMedia(user);
    await user.click(screen.getByRole("button", { name: "More free previews" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0].attached?.map((m) => m.id)).toEqual([9102, 9101]);
    expect(onSend).toHaveBeenCalledWith({
      text: "", price: 25, lockedText: false, previews: [9102], attached: FIXTURE_MEDIA,
      clickedAt: expect.any(Number),
    });
  });
});

describe("PPV row: schedule", () => {
  it('a future "at" relabels Send to "Schedule" and the send carries scheduledAt', async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-13T10:00:00.000Z"));
    const user = userEvent.setup();
    const { onSend } = await renderComposer();

    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hi");
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { description: "Schedule send for later" }));
    await pickSendAt(user, 30);

    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", {
      name: "Schedule", description: "Enter to send · Shift+Enter for newline",
    }));

    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith({ text: "hi", scheduledAt: "2026-10-13T10:30:00.000Z" });
  });
});

describe("PPV row: Infloww's price field and the free-preview divider", () => {
  const DIVIDER = "Items left of this line are free previews; items right are PPV-locked";

  it('the price field is still named "PPV price" and its "$" is a prefix inside the field\'s 85px box, 5px in, radius 4px', async () => {
    const user = userEvent.setup();
    await renderComposer();

    await user.click(ppvPill());
    const price = priceInputs()[0];
    const box = price.parentElement as HTMLElement;
    expect(box.firstChild?.textContent).toBe("$");
    expect(box.textContent).toBe("$");
    expect(box.className.split(/\s+/)).toEqual(
      expect.arrayContaining(["w-21.25", "pl-1.25", "rounded-[4px]", "border"]));
    expect(price.className.split(/\s+/)).not.toContain("border");
  });

  it("the divider shows only while the draft is priced with at least one free and one paid tile", async () => {
    const user = userEvent.setup();
    await renderComposer();

    await user.click(screen.getByRole("button", { name: /vault/i }));
    await user.click(await screen.findByRole("button", { name: "Confirm fixture media" }));
    expect(screen.queryByTitle(DIVIDER)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "More free previews" }));
    const divider = within(ppvRow()!).getByTitle(DIVIDER);
    const [free, paid] = rowTiles();
    expectDomOrder([free, divider, paid]);

    await user.click(screen.getByRole("button", { name: "More free previews" }));
    expect(screen.queryByTitle(DIVIDER)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Fewer free previews" }));
    expect(screen.getByTitle(DIVIDER)).toBeInTheDocument();
    await user.clear(priceInputs()[0]);
    expect(screen.queryByTitle(DIVIDER)).not.toBeInTheDocument();
  });
});
