import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";

let mockProfiles: { tags: string[]; profiles: Record<string, { tag?: string }> } = { tags: [], profiles: {} };

vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));
vi.mock("@/hooks/useRosterCounts", () => ({ useRosterCounts: () => ({}) }));
vi.mock("@/hooks/useOfNotifCount", () => ({ useOfNotifCount: () => ({ count: 0 }) }));
vi.mock("@/hooks/useViewLease", () => ({ useOnScreenLease: () => () => {} }));
const pageCreator = vi.hoisted(() => vi.fn());
vi.mock("@/contexts/PageCreatorContext", () => ({ usePageCreator: pageCreator }));
vi.mock("@/lib/creatorProfiles", () => ({ useCreatorProfiles: () => mockProfiles }));

import { GrowthRailFrame } from "@/components/growth/GrowthFrame";
import { CreatorRail } from "@/components/shell/CreatorRail";
import type { AccountMeta } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { CreatorColumn } from "./CreatorColumn";

afterEach(cleanup);

const ACCOUNTS: AccountMeta[] = [
  { id: "a1", nickname: "Mary", has_session: true, is_active: true, proxy_down: false },
  { id: "a2", nickname: "Jade", has_session: true, is_active: true, proxy_down: false },
];

const mount = (ui: React.ReactElement) => renderWithProviders(ui, makeTestQueryClient());

describe("CreatorColumn All Creators header dropdown", () => {
  it("renders a single All Creators trigger when groups are supplied and filters by tag", () => {
    const pick = vi.fn();
    const { rerender } = mount(
      <CreatorColumn
        accounts={ACCOUNTS}
        value="a1"
        onChange={() => {}}
        groups={{ tags: ["VIP", "New"], value: "", pick }}
      />,
    );
    const triggers = screen.getAllByRole("button", { name: "All Creators" });
    expect(triggers).toHaveLength(1);
    expect(triggers[0]).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(triggers[0]);
    expect(triggers[0]).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "VIP" }));
    expect(pick).toHaveBeenCalledWith("VIP");

    rerender(
      <CreatorColumn
        accounts={[ACCOUNTS[1]]}
        value="a2"
        onChange={() => {}}
        groups={{ tags: ["VIP", "New"], value: "VIP", pick }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "VIP" }));
    fireEvent.click(screen.getByRole("button", { name: "All Creators" }));
    expect(pick).toHaveBeenCalledWith("");
  });

  it("enables the existing header menu with All Creators label on S4S rails and jumps to a creator", () => {
    const onChange = vi.fn();
    mount(
      <CreatorColumn
        variant="s4s"
        accounts={ACCOUNTS}
        value="a1"
        onChange={onChange}
        marks={{ a1: { optedIn: true, pending: 2 }, a2: { optedIn: false, pending: 0 } }}
      />,
    );
    const triggers = screen.getAllByRole("button", { name: "All Creators" });
    expect(triggers).toHaveLength(1);

    fireEvent.click(triggers[0]);
    const buttons = screen.getAllByRole("button", { name: "Jade" });
    fireEvent.click(buttons[0]);
    expect(onChange).toHaveBeenCalledWith("a2");
  });

  it("renders a single All Creators dropdown when headerMenu is enabled without tags", () => {
    const onChange = vi.fn();
    mount(
      <CreatorColumn
        accounts={ACCOUNTS}
        value="a1"
        onChange={onChange}
        headerMenu
      />,
    );
    const trigger = screen.getByRole("button", { name: "All Creators" });
    fireEvent.click(trigger);
    expect(screen.getAllByRole("button", { name: "All Creators" })).toHaveLength(2);
    const jadeButtons = screen.getAllByRole("button", { name: "Jade" });
    fireEvent.click(jadeButtons[0]);
    expect(onChange).toHaveBeenCalledWith("a2");
  });

  it("keeps arrow keys inside the open dropdown from focusing roster rows", () => {
    mount(<CreatorColumn accounts={ACCOUNTS} value="a1" onChange={vi.fn()} headerMenu />);
    const trigger = screen.getByRole("button", { name: "All Creators" });
    fireEvent.click(trigger);
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger);
  });

  it("never duplicates the header trigger when all menu is already active", () => {
    const pickAll = vi.fn();
    mount(
      <CreatorColumn
        accounts={ACCOUNTS}
        value="a1"
        onChange={() => {}}
        all={{ on: false, pick: pickAll }}
      />,
    );
    const expandedTriggers = screen.getAllByRole("button").filter((b) => b.hasAttribute("aria-expanded"));
    expect(expandedTriggers).toHaveLength(1);
    expect(expandedTriggers[0]).toHaveTextContent("All creators");
  });

  it("clears active search when jumping to a hidden creator from the S4S dropdown", () => {
    vi.useFakeTimers();
    try {
      function Harness() {
        const [value, setValue] = useState("a1");
        return (
          <CreatorColumn
            variant="s4s"
            accounts={ACCOUNTS}
            value={value}
            onChange={setValue}
            marks={{ a1: { optedIn: true, pending: 2 }, a2: { optedIn: false, pending: 0 } }}
          />
        );
      }
      mount(<Harness />);
      const search = screen.getByRole("textbox", { name: "Search creators" });
      fireEvent.change(search, { target: { value: "Mary" } });
      act(() => { vi.advanceTimersByTime(350); });
      expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1);
      expect(screen.getAllByTestId("of-creator-row")[0]).toHaveTextContent("Mary");

      fireEvent.click(screen.getByRole("button", { name: "All Creators" }));
      fireEvent.click(screen.getByRole("button", { name: "Jade" }));

      expect(search).toHaveValue("");
      const rows = screen.getAllByTestId("of-creator-row");
      expect(rows).toHaveLength(2);
      expect(rows[1]).toHaveTextContent("Jade");
      expect(rows[1]).toHaveAttribute("aria-current", "true");

      act(() => { vi.advanceTimersByTime(350); });
      expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("GrowthRailFrame header menu", () => {
  it("offers creator jumps only, never a tag filter that could hide the write target", () => {
    mockProfiles = { tags: ["VIP"], profiles: { a2: { tag: "VIP" } } };
    function Harness() {
      const [accountId, setAccountId] = useState<string | null>("a1");
      return (
        <GrowthRailFrame
          title="Smart lists"
          creator={{ accounts: ACCOUNTS, accountId, setAccountId, loading: false }}
        >
          <span data-testid="target">{accountId}</span>
        </GrowthRailFrame>
      );
    }
    mount(<Harness />);
    expect(screen.getAllByRole("button", { name: "All Creators" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "All Creators" }));
    expect(screen.queryByRole("button", { name: "VIP" })).toBeNull();
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    expect(screen.getByTestId("target")).toHaveTextContent("a1");
  });

  it("keeps the active creator unchanged when a background roster refresh removes it", () => {
    mockProfiles = { tags: [], profiles: {} };
    const setSpy = vi.fn();
    const submitted: Array<string | null> = [];
    function Harness({ accounts }: { accounts: AccountMeta[] }) {
      const [accountId, setAccountId] = useState<string | null>("a2");
      return (
        <GrowthRailFrame
          title="Promotion"
          creator={{
            accounts,
            accountId,
            setAccountId: (id) => {
              setSpy(id);
              setAccountId(id);
            },
            loading: false,
          }}
        >
          <button type="button" onClick={() => submitted.push(accountId)}>
            Submit draft
          </button>
        </GrowthRailFrame>
      );
    }
    const { rerender } = mount(<Harness accounts={ACCOUNTS} />);
    rerender(<Harness accounts={[ACCOUNTS[0]]} />);

    expect(setSpy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Submit draft" }));
    expect(submitted).toEqual(["a2"]);
  });
});

describe("CreatorRail header dropdown", () => {
  it("renders a single All Creators header dropdown and switches creators from it", () => {
    const onChange = vi.fn();
    mount(
      <CreatorRail creators={{ accounts: ACCOUNTS, value: "a1", onChange }}>
        <div>body</div>
      </CreatorRail>,
    );
    const triggers = screen.getAllByRole("button", { name: "All Creators" });
    expect(triggers).toHaveLength(1);
    expect(triggers[0]).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(triggers[0]);
    const jadeButtons = screen.getAllByRole("button", { name: "Jade" });
    fireEvent.click(jadeButtons[0]);
    expect(onChange).toHaveBeenCalledWith("a2");
  });

  it("does not add a duplicate dropdown trigger when all row variant is active", () => {
    const pickAll = vi.fn();
    mount(
      <CreatorRail creators={{ accounts: ACCOUNTS, value: "a1", onChange: () => {}, all: { pick: pickAll, variant: "row" } }}>
        <div>body</div>
      </CreatorRail>,
    );
    expect(screen.getByTestId("of-all-creators-row")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All Creators" })).toBeNull();
  });

  it("renders only an IfCreatorSelect in header-select mode and returns null when empty", () => {
    const onChange = vi.fn();
    mount(
      <CreatorRail mode="header-select" creators={{ accounts: ACCOUNTS, value: "a1", onChange }} />,
    );
    expect(screen.queryByTestId("of-creator-column")).toBeNull();
    const combo = screen.getByRole("combobox", { name: "Creator" });
    expect(combo.textContent).toContain("Mary");
    fireEvent.click(combo);
    fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: /Jade/ }));
    expect(onChange).toHaveBeenCalledWith("a2");
    expect(pageCreator).toHaveBeenLastCalledWith("a1");
    cleanup();

    mount(
      <CreatorRail mode="header-select" creators={{ accounts: [], value: null, onChange }} />,
    );
    expect(screen.queryByRole("combobox", { name: "Creator" })).toBeNull();
  });
});
