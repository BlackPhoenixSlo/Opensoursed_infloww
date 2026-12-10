import { useRef, useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { EMOJI_LIST, EmojiQuickRow, QUICK_EMOJIS } from "./EmojiBar";
import { EmojiPickerButton, insertAtCursor } from "./EmojiPickerButton";
import { CATEGORIES } from "./emojiData";

afterEach(() => window.localStorage.clear());

function Harness({ initial = "", messagesPro }: { initial?: string; messagesPro?: boolean }) {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLTextAreaElement | null>(null);
  const insert = (e: string) => { if (ref.current) insertAtCursor(ref.current, value, e, setValue); };
  return (
    <>
      <textarea aria-label="draft" ref={ref} value={value} onChange={(e) => setValue(e.target.value)} />
      <div data-testid="quick"><EmojiQuickRow onInsert={insert} /></div>
      <EmojiPickerButton onInsert={insert} messagesPro={messagesPro} />
    </>
  );
}

const draft = () => screen.getByLabelText("draft") as HTMLTextAreaElement;
const openPicker = () => fireEvent.click(screen.getByLabelText("Emoji picker"));
const search = () => screen.getByPlaceholderText("Search emoji…");
const gridButtons = () => screen.getAllByRole("button")
  .filter((b) => b.title.startsWith("Insert ") && !screen.getByTestId("quick").contains(b));
const quickButtons = () => within(screen.getByTestId("quick")).getAllByRole("button").map((b) => b.textContent);

describe("EmojiBar", () => {
  it("re-exports the emoji data", () => {
    expect(QUICK_EMOJIS[0]).toBe("❤️");
    expect(EMOJI_LIST.length).toBe(CATEGORIES.reduce((n, c) => n + c.items.length, 0));
  });

  it("quick row renders the defaults with no recents", () => {
    render(<Harness />);
    expect(quickButtons()).toEqual([...QUICK_EMOJIS, ...QUICK_EMOJIS.slice(0, 5)]);
  });

  it("search filters the picker by keyword", async () => {
    render(<Harness />);
    openPicker();
    fireEvent.change(await screen.findByPlaceholderText("Search emoji…"), { target: { value: "eggplant" } });
    expect(screen.getAllByRole("button", { name: "🍆" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "🐶" })).toBeNull();
    fireEvent.change(search(), { target: { value: "zzzzqq" } });
    expect(screen.getByText(/No emoji match/)).toBeInTheDocument();
  });

  it("a pick replaces the selection at the caret, closes, and leads the quick row", async () => {
    render(<Harness initial="hello world" />);
    draft().setSelectionRange(0, 5);
    openPicker();
    fireEvent.change(await screen.findByPlaceholderText("Search emoji…"), { target: { value: "puppy" } });
    fireEvent.click(screen.getByRole("button", { name: "🐶" }));
    expect(draft().value).toBe("🐶 world");
    await waitFor(() => expect(draft().selectionStart).toBe("🐶".length));
    expect(draft().selectionEnd).toBe("🐶".length);
    expect(screen.queryByPlaceholderText("Search emoji…")).toBeNull();
    const quick = quickButtons();
    expect(quick).toHaveLength(13);
    expect([quick[0], quick[8]]).toEqual(["🐶", "🐶"]);
  });

  it("reopening keeps the tab and clears the search; recents tab shows the pick", async () => {
    render(<Harness />);
    openPicker();
    fireEvent.click(await screen.findByTitle("animals"));
    fireEvent.change(search(), { target: { value: "cat" } });
    openPicker();
    openPicker();
    expect(await screen.findByPlaceholderText("Search emoji…")).toHaveValue("");
    expect(screen.getByTitle("animals")).toHaveClass("bg-bg-elev-1");
    fireEvent.click(gridButtons().find((b) => b.textContent === "🐶")!);
    openPicker();
    fireEvent.click(await screen.findByTitle("Recent"));
    expect(gridButtons().map((b) => b.textContent)).toEqual(["🐶"]);
  });

  it("Messages Pro opens on Favourites when some are saved", async () => {
    window.localStorage.setItem("chatterly:emoji_favourites", JSON.stringify(["💋", "🔥"]));
    render(<Harness messagesPro />);
    openPicker();
    expect(await screen.findByLabelText("Favourites")).toHaveAttribute("aria-pressed", "true");
  });

  it("outside Messages Pro there is no Favourites tab", async () => {
    window.localStorage.setItem("chatterly:emoji_favourites", JSON.stringify(["💋"]));
    render(<Harness />);
    openPicker();
    await screen.findByPlaceholderText("Search emoji…");
    expect(screen.queryByLabelText("Favourites")).toBeNull();
  });
});
