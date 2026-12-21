import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import VaultMediaToolbar from "@/components/vault/VaultMediaToolbar";

afterEach(cleanup);

function renderToolbar(over: Partial<Parameters<typeof VaultMediaToolbar>[0]> = {}) {
  const props = {
    search: "",
    onSearch: vi.fn(),
    sort: "newest" as const,
    onSort: vi.fn(),
    type: "all" as const,
    onType: vi.fn(),
    typeCounts: null,
    loadedCount: 0,
    onRefresh: vi.fn(),
    onSelectAll: vi.fn(),
    selectMode: false,
    onToggleSelect: vi.fn(),
    ...over,
  };
  render(<VaultMediaToolbar {...props} />);
  return props;
}

describe("VaultMediaToolbar", () => {
  it("shows the folder title, a search input and a Newest/Oldest sort select", () => {
    const props = renderToolbar({ title: "Beach day" });
    expect(screen.getByText("Beach day")).toHaveClass("uppercase");
    const sort = screen.getByRole("combobox", { name: "Sort" }) as HTMLSelectElement;
    expect([...sort.options].map((o) => o.textContent)).toEqual(["Newest", "Oldest"]);
    fireEvent.change(sort, { target: { value: "oldest" } });
    expect(props.onSort).toHaveBeenCalledWith("oldest");
    fireEvent.change(screen.getByPlaceholderText("Search media…"), { target: { value: "red" } });
    expect(props.onSearch).toHaveBeenCalledWith("red");
    expect(screen.queryByText("Recent")).toBeNull();
    expect(screen.queryByText("Media:")).toBeNull();
  });

  it("type pills are pressed by type and empty types are disabled", () => {
    const props = renderToolbar({ type: "photo", typeCounts: { photo: 3, video: 0 } });
    expect(screen.getByRole("button", { name: "Photo" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Video" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(props.onType).toHaveBeenCalledWith("all");
  });
});
