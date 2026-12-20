import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import type { PerModelRow } from "@/hooks/useStats";

import { CreatorTable } from "./CreatorTable";
import { type ColCtx, statCol } from "./reportsMath";

const ctx: ColCtx = { hours: 24, agencyCents: 0, net: false, endsNow: true };
const win = (spent: number, of_subs: number) => ({ of_subs, spent, source: "ws", seen: of_subs, deleted: 0, new_fans: 0,
  returning: 0, usd: null, partial: false });
const row = (id: string, w: ReturnType<typeof win> | null) => ({
  account_id: id, display_name: id, currency: "USD",
  new_subs_spent: { covered_since: null, "24h": w, "48h": w, "7d": w, "30d": w },
}) as unknown as PerModelRow;

afterEach(cleanup);

describe("CreatorTable sorting", () => {
  it("New subs → spent sorts by spent share, placeholders last", () => {
    render(<CreatorTable view="ready" ctx={ctx} cols={[statCol("newSubsSpent")]}
      creators={[row("Low", win(3, 10)), row("Wait", null), row("High", win(20, 40))]} />);
    const header = screen.getByRole("columnheader", { name: /New subs/ });
    const names = () => screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent);
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-sort", "descending");
    expect(names()).toEqual(["High", "Low", "Wait"]);
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-sort", "ascending");
    expect(names()).toEqual(["Low", "High", "Wait"]);
  });
});
