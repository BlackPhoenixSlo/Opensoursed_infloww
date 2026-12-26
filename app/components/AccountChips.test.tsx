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
  const select = () => screen.getByRole("combobox", { name: "Creator" }) as HTMLSelectElement;

  it("is one compact dropdown listing every account, the picked one selected", () => {
    render(<AccountChips accountId="8000186" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava", "blake"]);
    expect(select().value).toBe("8000186");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("still shows the one account, so the page names its Creator", () => {
    roster.accounts = [{ id: "8000149", nickname: "ava" }];
    render(<AccountChips accountId="8000149" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava"]);
  });

  it("hands back the picked account id", () => {
    const onChange = vi.fn();
    render(<AccountChips accountId="8000149" onChange={onChange} />);
    fireEvent.change(select(), { target: { value: "8000186" } });
    expect(onChange.mock.calls).toEqual([["8000186"]]);
  });

  it("keeps a stranded Creator (session dropped) listed and picked ahead of the pickable ones", () => {
    roster.accounts = [{ id: "8000186", nickname: "blake" }];
    render(<AccountChips accountId="8000149" onChange={() => {}} />);
    expect([...select().options].map((o) => o.textContent)).toEqual(["ava", "blake"]);
    expect(select().value).toBe("8000149");
  });

  it("a caller's own account list replaces the active roster and className applies to the select", () => {
    render(
      <AccountChips
        accountId="9"
        onChange={() => {}}
        className="mb-3"
        accounts={[{ id: "9", nickname: "fanvue-only" }, { id: "8" }] as never}
      />,
    );
    expect([...select().options].map((o) => o.textContent)).toEqual(["fanvue-only", "8"]);
    expect(select().className).toContain("mb-3");
  });

  it("renders nothing when the roster has not loaded", () => {
    roster.accounts = [];
    roster.all = [];
    const { container } = render(<AccountChips accountId={null} onChange={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});
