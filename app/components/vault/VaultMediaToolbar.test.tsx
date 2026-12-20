import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import VaultMediaToolbar from "@/components/vault/VaultMediaToolbar";

afterEach(cleanup);

describe("VaultMediaToolbar sort menu keyboard", () => {
  it("ArrowDown twice lands on the second item and Escape gives focus back to the trigger", () => {
    render(
      <VaultMediaToolbar search="" onSearch={vi.fn()} sort="newest" onSort={vi.fn()} type="all" onType={vi.fn()}
        typeCounts={null} loadedCount={0} onRefresh={vi.fn()} onSelectAll={vi.fn()} selectMode={false}
        onToggleSelect={vi.fn()} />,
    );
    const trigger = screen.getByRole("button", { name: "Recent" });
    trigger.focus();
    fireEvent.click(trigger);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getAllByRole("menuitemradio")[1]);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });
});
