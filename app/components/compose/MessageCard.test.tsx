import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { renderWithProviders as render } from "@/test-utils";
import type { VaultMedia } from "@/lib/relay";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

const getSpy = vi.hoisted(() => vi.fn());
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: (...a: unknown[]) => getSpy(...a) } };
});

import { MessageCard, ppvLabel, type MessageCardProps } from "./MessageCard";

const media = (n: number) => Array.from({ length: n }, (_, i) => ({ id: i + 1, type: "photo" }) as VaultMedia);

function mount(p: Partial<MessageCardProps> = {}) {
  const props: MessageCardProps = {
    accountId: "acct1",
    text: "",
    onText: vi.fn(),
    paid: {
      attached: [], onAttached: vi.fn(), onOpenVaultPicker: vi.fn(),
      price: "", onPrice: vi.fn(), numericPrice: 0,
      previewCount: 0, onPreviewCount: vi.fn(), lockedText: false, onLockedText: vi.fn(),
    },
    tags: { selected: [], onChange: vi.fn() },
    onAa: vi.fn(),
    ...p,
  };
  render(<MessageCard {...props} />);
  return props;
}

afterEach(() => { cleanup(); getSpy.mockReset(); window.localStorage.clear(); });

describe("MessageCard", () => {
  it("renders Collection sidebar, First message, Aa, emoji row, price, Select tile, PPV count, Tag Creators", () => {
    const p = mount();
    expect(screen.getByRole("button", { name: "Message" })).toHaveAttribute("aria-expanded", "true");
    expect(within(screen.getByRole("list", { name: "Collection" })).getByText("Collection1")).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("heading", { name: "Collection1" })).toBeInTheDocument();
    expect(screen.getByText("First message")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Enter your message...")).toBe(screen.getByLabelText("Message"));
    expect(screen.getByRole("button", { name: "Aa" })).toBeInTheDocument();
    expect(screen.getAllByTitle(/^Insert /).length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Message price:")).toHaveAttribute("placeholder", "0.00");
    expect(screen.getByText("0 of 0 selected as PPV")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Select" }));
    expect(p.paid!.onOpenVaultPicker).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Tag other Creator(s)")).toBeNull();
    expect(screen.getByRole("button", { name: "Tag creator" })).toBeInTheDocument();
  });

  it.each([
    ["0 media", 0, 0, 0, "0 of 0 selected as PPV"],
    ["3 media free", 3, 0, 1, "0 of 3 selected as PPV"],
    ["3 media $5 with 1 preview", 3, 5, 1, "2 of 3 selected as PPV"],
    ["3 media $5 no preview", 3, 5, 0, "3 of 3 selected as PPV"],
    ["previews over the count clamp", 2, 5, 9, "0 of 2 selected as PPV"],
  ])("PPV count: %s", (_n, n, price, previews, want) => {
    expect(ppvLabel(media(n), price, previews)).toBe(want);
  });

  it("an emoji from the quick row lands in the text", () => {
    const p = mount({ text: "hi" });
    fireEvent.click(screen.getAllByTitle(/^Insert /)[0]);
    const next = vi.mocked(p.onText).mock.calls[0][0];
    expect(next).not.toBe("hi");
    expect(next.replace(/\p{Extended_Pictographic}\uFE0F?/gu, "")).toBe("hi");
  });

  it("price typed goes through the sanitizer; Lock text only when priced", () => {
    const p = mount();
    fireEvent.change(screen.getByLabelText("Message price:"), { target: { value: "5a" } });
    expect(p.paid!.onPrice).toHaveBeenCalledWith("5");
    expect(screen.queryByLabelText(/Lock the text too/)).toBeNull();
    cleanup();
    mount({ paid: { ...p.paid!, price: "5", numericPrice: 5 } });
    expect(screen.getByLabelText(/Lock the text too/)).toBeInTheDocument();
  });

  it("picking a Creator in Tag other Creator(s) hands its choice up", async () => {
    getSpy.mockResolvedValue({ items: [{ id: 77, user: { id: 77, name: "Mia", username: "mia" } }], hasMore: false });
    const p = mount();
    fireEvent.click(screen.getByRole("button", { name: "Tag creator" }));
    fireEvent.click(await screen.findByRole("button", { name: /Mia/ }));
    expect(p.tags!.onChange).toHaveBeenCalledWith([expect.objectContaining({ id: 77 })]);
  });

  it("no paid/tags/Aa props (all-models, priority): those rows are gone", () => {
    mount({ paid: undefined, tags: undefined, onAa: undefined });
    expect(screen.queryByLabelText("Message price:")).toBeNull();
    expect(screen.queryByText(/selected as PPV/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Select" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Tag creator" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Aa" })).toBeNull();
    expect(screen.getByPlaceholderText("Enter your message...")).toBeInTheDocument();
  });

  it.each([false, true])("our extras carry the ExtraTag only when labelExtras=%s", (labelExtras) => {
    mount({
      labelExtras, tools: <button type="button">GIF</button>,
      paid: {
        attached: [], onAttached: vi.fn(), onOpenVaultPicker: vi.fn(), price: "5", onPrice: vi.fn(), numericPrice: 5,
        previewCount: 0, onPreviewCount: vi.fn(), lockedText: false, onLockedText: vi.fn(),
      },
    });
    for (const el of [screen.getByRole("button", { name: "GIF" }), screen.getByLabelText(/Lock the text too/)]) {
      expect(el.closest(`[title="${EXTRA_LABEL}"]`) !== null).toBe(labelExtras);
    }
  });

  it("thumbs sit beside the Select tile", async () => {
    mount({
      paid: {
        attached: media(2), onAttached: vi.fn(), onOpenVaultPicker: vi.fn(), price: "", onPrice: vi.fn(), numericPrice: 0,
        previewCount: 0, onPreviewCount: vi.fn(), lockedText: false, onLockedText: vi.fn(),
      },
    });
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(2));
    expect(screen.getByRole("button", { name: "Select" })).toBeInTheDocument();
    expect(screen.getByText("0 of 2 selected as PPV")).toBeInTheDocument();
  });
});
