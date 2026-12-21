import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const roster = vi.hoisted(() => ({
  accounts: [] as Array<{ id: string; nickname?: string }>,
  all: [] as Array<{ id: string; nickname?: string }>,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => roster.accounts,
  useAccounts: () => ({ data: { accounts: roster.all } }),
}));

import { AccountChips } from "@/components/AccountChips";

const TWO = [
  { id: "8000149", nickname: "ava" },
  { id: "8000186", nickname: "blake" },
];

beforeEach(() => {
  roster.accounts = TWO;
  roster.all = TWO;
});
afterEach(cleanup);

describe("AccountChips", () => {
  it("renders nothing when there is only one account to pick", () => {
    roster.accounts = [{ id: "8000149", nickname: "ava" }];
    const { container } = render(<AccountChips accountId="8000149" onChange={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("still renders when the ONE pickable account is not the selected one", () => {
    roster.accounts = [{ id: "8000186", nickname: "blake" }];
    render(<AccountChips accountId="8000149" onChange={() => {}} />);
    expect(screen.getByRole("button", { name: "blake" })).toBeTruthy();
  });

  it("renders nothing when the roster has not loaded", () => {
    roster.accounts = [];
    const { container } = render(<AccountChips accountId={null} onChange={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("gives every account a chip, labelled by nickname and falling back to the id", () => {
    roster.accounts = [{ id: "8000149", nickname: "ava" }, { id: "8000186" }];
    render(<AccountChips accountId="8000149" onChange={() => {}} />);
    expect(screen.getByRole("button", { name: "ava" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "8000186" })).toBeTruthy();
  });

  it("hands back the account id, not the label it was rendered with", () => {
    const onChange = vi.fn();
    render(<AccountChips accountId="8000149" onChange={onChange} />);
    screen.getByRole("button", { name: "blake" }).click();
    expect(onChange.mock.calls).toEqual([["8000186"]]);
  });

  it("puts a caller's spacing on the row, never on the chips", () => {
    const { container } = render(
      <AccountChips accountId="8000149" onChange={() => {}} className="mb-3" />,
    );
    expect(container.firstElementChild?.className).toContain("mb-3");
    for (const b of screen.getAllByRole("button")) expect(b.className).not.toContain("mb-3");
  });

  it("a caller's own account list replaces the active roster; the picked chip is pressed", () => {
    render(
      <AccountChips
        accountId="9"
        onChange={() => {}}
        accounts={[{ id: "9", nickname: "fanvue-only" }, { id: "8", nickname: "other" }] as never}
      />,
    );
    expect(screen.queryByRole("button", { name: "ava" })).toBeNull();
    expect(screen.getByRole("button", { name: "fanvue-only" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "other" })).toHaveAttribute("aria-pressed", "false");
  });
});

describe("AccountChips select variant", () => {
  const select = () => screen.getByRole("combobox", { name: "Creator" }) as HTMLSelectElement;

  it("is one compact dropdown listing every account, the picked one selected", () => {
    render(<AccountChips variant="select" accountId="8000186" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava", "blake"]);
    expect(select().value).toBe("8000186");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("still shows the one account, so the page names its Creator", () => {
    roster.accounts = [{ id: "8000149", nickname: "ava" }];
    render(<AccountChips variant="select" accountId="8000149" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava"]);
  });

  it("hands back the picked account id", () => {
    const onChange = vi.fn();
    render(<AccountChips variant="select" accountId="8000149" onChange={onChange} />);
    fireEvent.change(select(), { target: { value: "8000186" } });
    expect(onChange.mock.calls).toEqual([["8000186"]]);
  });

  it("keeps a stranded Creator (session dropped) listed and picked ahead of the pickable ones", () => {
    roster.accounts = [{ id: "8000186", nickname: "blake" }];
    render(<AccountChips variant="select" accountId="8000149" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava", "blake"]);
    expect(select().value).toBe("8000149");
  });

  it("renders nothing when the roster has not loaded", () => {
    roster.accounts = [];
    roster.all = [];
    const { container } = render(<AccountChips variant="select" accountId={null} onChange={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});
