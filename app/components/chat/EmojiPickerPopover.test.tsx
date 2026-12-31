import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LS_FAVOURITES_KEY, saveFavourites } from "@/lib/emojiFavourites";
import { dropStoredCaches } from "@/lib/storageSync";
import { CATEGORIES } from "./emojiData";
import { EmojiPickerButton } from "./EmojiPickerButton";
import { LS_RECENTS_KEY } from "./emojiRecents";

const star = () => screen.queryByRole("button", { name: "Favourites" });
const grid = () => screen.getAllByTitle(/^Insert (?!saved)/).map((b) => b.textContent);
const first = CATEGORIES[0].items.map(([e]) => e);

async function open(messagesPro = true) {
  render(<EmojiPickerButton onInsert={vi.fn()} messagesPro={messagesPro} />);
  fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
  await screen.findByPlaceholderText("Search emoji…");
}

beforeEach(() => { localStorage.clear(); dropStoredCaches(); });
afterEach(() => { cleanup(); localStorage.clear(); dropStoredCaches(); });

describe("the open emoji picker reads the stored favourites", () => {
  it("favourites saved while it is open show up, here and from another window, without moving the tab", async () => {
    await open();
    expect(star()).toBeNull();
    act(() => saveFavourites(["💋"]));
    expect(star()?.getAttribute("aria-pressed")).toBe("false");
    expect(grid()).toEqual(first);
    fireEvent.click(star()!);
    expect(grid()).toEqual(["💋"]);
    localStorage.setItem(LS_FAVOURITES_KEY, JSON.stringify(["🔥", "💋"]));
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: LS_FAVOURITES_KEY })); });
    expect(grid()).toEqual(["🔥", "💋"]);
  });

  it("opens on the Favourites tab when some are saved, only on Messages Pro", async () => {
    saveFavourites(["💋"]);
    await open();
    expect(star()?.getAttribute("aria-pressed")).toBe("true");
    expect(grid()).toEqual(["💋"]);
    cleanup();
    await open(false);
    expect(star()).toBeNull();
    expect(grid()).toEqual(first);
  });

  const fromOtherWindow = (key: string, list: string[]) => act(() => {
    localStorage.setItem(key, JSON.stringify(list));
    window.dispatchEvent(new StorageEvent("storage", { key }));
  });
  const highlighted = (title: string) => screen.getByTitle(title).className.split(" ").includes("bg-bg-elev-1");

  it.each([["Favourites", LS_FAVOURITES_KEY], ["Recent", LS_RECENTS_KEY]])(
    "%s emptied while open moves to the first category, and a later save does not jump the grid back", async (title, key) => {
      localStorage.setItem(key, JSON.stringify(["💋"]));
      await open();
      fireEvent.click(screen.getByTitle(title));
      expect(grid()).toEqual(["💋"]);
      fromOtherWindow(key, []);
      expect(grid()).toEqual(first);
      expect(highlighted(CATEGORIES[0].id)).toBe(true);
      fromOtherWindow(key, ["🔥"]);
      expect(grid()).toEqual(first);
      expect(highlighted(title)).toBe(false);
    });

  it.each([["Favourites", LS_FAVOURITES_KEY], ["Recent", LS_RECENTS_KEY]])(
    "%s remembered from last time but empty now opens on the first category", async (title, key) => {
      localStorage.setItem(key, JSON.stringify(["💋"]));
      await open();
      fireEvent.click(screen.getByTitle(title));
      fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
      expect(screen.queryByPlaceholderText("Search emoji…")).toBeNull();
      fromOtherWindow(key, []);
      fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
      await screen.findByPlaceholderText("Search emoji…");
      expect(highlighted(CATEGORIES[0].id)).toBe(true);
      expect(grid()).toEqual(first);
    });
});
