import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), uploadFile: vi.fn() } };
});

import SensitiveWordsPage from "@/components/growth/SensitiveWordsPage";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;

const WORDS = ["apple", "avocado", "banana", "#tag"];

beforeEach(() => {
  get.mockResolvedValue({ words: WORDS });
  post.mockResolvedValue({ total: 1, success_count: 1, fail_count: 0, failed: [] });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function renderPage() {
  renderWithProviders(<SensitiveWordsPage />);
  await screen.findByRole("listitem", { name: "apple" });
}

describe("SensitiveWordsPage", () => {
  it("renders Infloww's 16 / 500 title", async () => {
    await renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Sensitive words" }).className).toContain("font-medium");
  });

  it("marks the open letter tab with aria-selected and keeps one Tab stop", async () => {
    await renderPage();
    const a = screen.getByRole("tab", { name: "A" });
    const b = screen.getByRole("tab", { name: "B" });
    expect(a).toHaveAttribute("aria-selected", "true");
    expect(a).toHaveAttribute("tabindex", "0");
    expect(b).toHaveAttribute("aria-selected", "false");
    expect(b).toHaveAttribute("tabindex", "-1");

    fireEvent.click(b);
    expect(b).toHaveAttribute("aria-selected", "true");
    expect(a).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("listitem", { name: "banana" })).toBeInTheDocument();
    expect(screen.queryByRole("listitem", { name: "apple" })).toBeNull();
  });

  it("moves between letters with the arrow keys, wrapping at the ends", async () => {
    await renderPage();
    const a = screen.getByRole("tab", { name: "A" });
    a.focus();
    fireEvent.keyDown(a, { key: "ArrowRight" });
    const b = screen.getByRole("tab", { name: "B" });
    expect(b).toHaveAttribute("aria-selected", "true");
    expect(b).toHaveFocus();

    fireEvent.keyDown(b, { key: "ArrowLeft" });
    fireEvent.keyDown(screen.getByRole("tab", { name: "A" }), { key: "ArrowLeft" });
    const special = screen.getByRole("tab", { name: "Special symbol" });
    expect(special).toHaveAttribute("aria-selected", "true");
    expect(special).toHaveFocus();
    expect(screen.getByRole("listitem", { name: "#tag" })).toBeInTheDocument();
  });

  it("shows Edit and Delete in a floating pill while keeping the word readable", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();

    fireEvent.focus(card);
    const wordText = within(card).getByText("apple");
    expect(wordText).not.toHaveClass("invisible");
    const edit = within(card).getByRole("button", { name: "Edit" });
    expect(within(card).getByRole("button", { name: "Delete" })).toBeInTheDocument();

    fireEvent.blur(card, { relatedTarget: edit });
    expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();

    fireEvent.blur(card, { relatedTarget: document.body });
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();
  });

  function tap(card: HTMLElement) {
    fireEvent.pointerDown(card, { pointerType: "touch" });
    fireEvent.mouseEnter(card);
    fireEvent.focus(card);
    fireEvent.click(card);
  }

  it("opens Edit and Delete on tap and closes on outside pointerdown", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    tap(card);
    expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("closes on a second tap of the same card despite emulated hover and focus", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    tap(card);
    expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    tap(card);
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("Escape closes a focused card's pill and blurs the card", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    act(() => card.focus());
    expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(card).not.toHaveFocus();
  });

  it("a mouse click does not latch the pill open after the pointer leaves", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    fireEvent.mouseEnter(card);
    fireEvent.pointerDown(card, { pointerType: "mouse" });
    act(() => card.focus());
    fireEvent.click(card);
    expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    fireEvent.mouseLeave(card);
    expect(within(card).queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("Edit on a tapped card opens the editor once", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    tap(card);
    const edit = within(card).getByRole("button", { name: "Edit" });
    fireEvent.pointerDown(edit, { pointerType: "touch" });
    fireEvent.click(edit);
    expect(screen.getAllByRole("dialog", { name: "Edit Sensitive Word" })).toHaveLength(1);
  });

  it("keyboard Delete keeps the pill and focus on the card", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "apple" });
    act(() => card.focus());
    const del = within(card).getByRole("button", { name: "Delete" });
    act(() => del.focus());
    fireEvent.click(del);
    expect(within(card).getByRole("button", { name: "Delete" })).toHaveFocus();
  });

  it("supports drag-and-drop file selection in ImportDialog", async () => {
    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Import from Excel" }));
    const dialog = screen.getByRole("dialog", { name: "Import from Excel" });
    const dropzone = within(dialog).getByRole("button", { name: /Upload/i });
    const file = new File(["xlsx"], "words.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    fireEvent.dragOver(dropzone, { dataTransfer: { files: [file] } });
    fireEvent.drop(dropzone, { dataTransfer: { files: [file] } });
    expect(within(dialog).getByText("words.xlsx")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Import" })).toBeEnabled();
  });

  it.each([
    ["a non-.xlsx file", new File(["a,b"], "words.csv", { type: "text/csv" }), "Choose an .xlsx file"],
    ["an .xlsx over 2 MB", new File([new Uint8Array(2 * 1024 * 1024 + 1)], "big.xlsx"), "The file is larger than 2 MB"],
  ])("ImportDialog refuses %s dropped on it", async (_l, file, msg) => {
    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Import from Excel" }));
    const dialog = screen.getByRole("dialog", { name: "Import from Excel" });
    fireEvent.drop(within(dialog).getByRole("button", { name: /Upload/i }), { dataTransfer: { files: [file] } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(msg);
    expect(within(dialog).queryByText(file.name)).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Import" })).toBeDisabled();
  });

  it("deletes the focused card's word", async () => {
    await renderPage();
    const card = screen.getByRole("listitem", { name: "avocado" });
    fireEvent.focus(card);
    fireEvent.click(within(card).getByRole("button", { name: "Delete" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/admin/sensitive-words/delete", { words: ["avocado"] }));
  });

  it("counts every listed word in Total, not just the open tab's", async () => {
    await renderPage();
    expect(screen.getByText("Total: 4")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "B" }));
    expect(screen.getByText("Total: 4")).toBeInTheDocument();
  });

  it("shows the empty state for a letter with no words", async () => {
    await renderPage();
    fireEvent.click(screen.getByRole("tab", { name: "Z" }));
    expect(screen.getByText("No data")).toBeInTheDocument();
  });

  it("shows each letter's word count (titled), dims the empty letters, and counts only search matches", async () => {
    await renderPage();
    const a = screen.getByRole("tab", { name: "A" });
    expect(a).toHaveAttribute("title", "2 words");
    expect(a.textContent).toBe("A2");
    expect(screen.getByRole("tab", { name: "Special symbol" })).toHaveAttribute("title", "1 word");
    const z = screen.getByRole("tab", { name: "Z" });
    expect(z).toHaveAttribute("title", "0 words");
    expect(z.textContent).toBe("Z");
    expect(z).toHaveClass("text-muted");
    fireEvent.change(screen.getByLabelText("Search sensitive words"), { target: { value: "avo" } });
    expect(a).toHaveAttribute("title", "1 word");
    expect(screen.getByRole("tab", { name: "B" })).toHaveAttribute("title", "0 words");
  });

  it("opens on the first letter that has words", async () => {
    get.mockResolvedValue({ words: ["cherry", "zebra"] });
    renderWithProviders(<SensitiveWordsPage />);
    await screen.findByRole("listitem", { name: "cherry" });
    expect(screen.getByRole("tab", { name: "C" })).toHaveAttribute("aria-selected", "true");
  });

  it("offers Add Sensitive Word on an empty list, opening the Add dialog", async () => {
    get.mockResolvedValue({ words: [] });
    renderWithProviders(<SensitiveWordsPage />);
    await screen.findByText("No sensitive words yet");
    const ctas = screen.getAllByRole("button", { name: "Add Sensitive Word" });
    expect(ctas).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Add word" })).toBeNull();
    fireEvent.click(ctas[1]);
    expect(screen.getByRole("dialog", { name: "Add Sensitive Word" })).toBeInTheDocument();
  });

  it("opens the Add dialog and saves the typed word", async () => {
    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Add Sensitive Word" }));
    const dialog = screen.getByRole("dialog", { name: "Add Sensitive Word" });
    fireEvent.change(within(dialog).getByLabelText("Sensitive word 1"), { target: { value: "cherry" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/admin/sensitive-words/add", { words: ["cherry"] }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("refuses an empty row in the Add dialog", async () => {
    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Add Sensitive Word" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Please enter a sensitive word")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });
});
