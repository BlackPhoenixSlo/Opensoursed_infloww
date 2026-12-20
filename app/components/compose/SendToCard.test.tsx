import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import type { FanList } from "@/components/audience/fanLists";
import type { SmartList } from "@/hooks/useSmartLists";

import { SendToCard } from "./SendToCard";

const VIP = { id: 501, name: "VIP", type: "custom", usersCount: 3 } as FanList;
const RENEW = { id: 502, name: "Renew On", type: "custom", usersCount: 143 } as FanList;
const WHALES = { id: 7, name: "Whales" } as SmartList;

afterEach(cleanup);

function mount(over: Partial<Parameters<typeof SendToCard>[0]> = {}) {
  const props = {
    customLists: [VIP, RENEW],
    listsLoading: false,
    includes: new Set(["fans", "following"]),
    excludes: new Set<string>(),
    onToggleInclude: vi.fn(),
    onToggleExclude: vi.fn(),
    ...over,
  };
  render(<SendToCard {...props} />);
  return props;
}

const col = (name: "Include" | "Exclude") => within(screen.getByRole("group", { name }));

describe("SendToCard", () => {
  it("shows Include and Exclude columns with N fans in the list rows", () => {
    mount();
    expect(col("Include").getByRole("checkbox", { name: /^VIP\s*3 fans in the list$/ })).toBeInTheDocument();
    expect(col("Exclude").getByRole("checkbox", { name: /^Renew On\s*143 fans in the list$/ })).toBeInTheDocument();
    expect(col("Include").getByRole("checkbox", { name: /^All fans/ })).toBeChecked();
    expect(col("Exclude").getByRole("checkbox", { name: /^All fans/ })).not.toBeChecked();
    expect(col("Exclude").getByRole("checkbox", { name: /^Following/ })).not.toBeChecked();
  });

  it("lays Include and Exclude side by side from sm up", () => {
    mount();
    const grid = screen.getByRole("group", { name: "Include" }).parentElement!;
    expect(grid).toHaveClass("grid-cols-1", "sm:grid-cols-2");
    expect(grid).toContainElement(screen.getByRole("group", { name: "Exclude" }));
  });

  it.each([
    ["Include", "ren", ["Renew On"], ["VIP", "All fans", "Following"]],
    ["Include", "FOLL", ["Following"], ["VIP", "Renew On", "All fans"]],
    ["Exclude", "vi", ["VIP"], ["Renew On", "All fans", "Following"]],
    ["Exclude", "FOLL", ["Following"], ["VIP", "Renew On", "All fans"]],
  ] as const)("%s search %s filters its own column only", (side, q, shown, hidden) => {
    mount();
    fireEvent.change(col(side).getByPlaceholderText("input search text"), { target: { value: q } });
    for (const n of shown) expect(col(side).getByRole("checkbox", { name: new RegExp(`^${n}`) })).toBeInTheDocument();
    for (const n of hidden) expect(col(side).queryByRole("checkbox", { name: new RegExp(`^${n}`) })).toBeNull();
    const other = side === "Include" ? "Exclude" : "Include";
    expect(col(other).getByRole("checkbox", { name: /^VIP/ })).toBeInTheDocument();
  });

  it("collapses and expands from its header", () => {
    mount();
    const header = screen.getByRole("button", { name: "Send to" });
    expect(header).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("group", { name: "Include" })).toBeNull();
    fireEvent.click(header);
    expect(col("Include").getByRole("checkbox", { name: /^VIP/ })).toBeInTheDocument();
  });

  it.each([
    ["Include", /^Following/, "onToggleInclude", "following"],
    ["Include", /^VIP/, "onToggleInclude", "501"],
    ["Exclude", /^All fans/, "onToggleExclude", "fans"],
    ["Exclude", /^Following/, "onToggleExclude", "following"],
    ["Exclude", /^VIP/, "onToggleExclude", "501"],
  ] as const)("%s %s calls %s(%s)", (side, name, cb, id) => {
    const p = mount();
    fireEvent.click(col(side).getByRole("checkbox", { name }));
    expect(p[cb]).toHaveBeenCalledWith(id);
    for (const other of ["onToggleInclude", "onToggleExclude"] as const) {
      if (other !== cb) expect(p[other]).not.toHaveBeenCalled();
    }
  });

  it("Smart Lists render on both sides when given and toggle their own callbacks", () => {
    const onToggleSmartInclude = vi.fn();
    const onToggleSmartExclude = vi.fn();
    mount({
      smart: {
        lists: [WHALES], include: new Set([7]), exclude: new Set(),
        onToggleInclude: onToggleSmartInclude, onToggleExclude: onToggleSmartExclude,
      },
    });
    expect(col("Include").getByRole("checkbox", { name: /^Whales/ })).toBeChecked();
    fireEvent.click(col("Exclude").getByRole("checkbox", { name: /^Whales/ }));
    expect(onToggleSmartExclude).toHaveBeenCalledWith(7);
    expect(onToggleSmartInclude).not.toHaveBeenCalled();
  });

  it("showLists false without smart hides custom and Smart Lists, system audiences stay", () => {
    mount({ showLists: false });
    expect(col("Include").getByRole("checkbox", { name: /^All fans/ })).toBeInTheDocument();
    expect(col("Exclude").getByRole("checkbox", { name: /^All fans/ })).toBeInTheDocument();
    expect(col("Exclude").getByRole("checkbox", { name: /^Following/ })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /^VIP/ })).toBeNull();
    expect(screen.queryByRole("checkbox", { name: /^Whales/ })).toBeNull();
  });

  it("systemExcludes false hides All fans and Following under Exclude only", () => {
    mount({ systemExcludes: false });
    expect(col("Include").getByRole("checkbox", { name: /^All fans/ })).toBeInTheDocument();
    expect(col("Exclude").queryByRole("checkbox", { name: /^All fans/ })).toBeNull();
    expect(col("Exclude").queryByRole("checkbox", { name: /^Following/ })).toBeNull();
    expect(col("Exclude").getByRole("checkbox", { name: /^VIP/ })).toBeInTheDocument();
  });
});
