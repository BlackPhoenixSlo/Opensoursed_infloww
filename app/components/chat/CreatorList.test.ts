import { describe, expect, it } from "vitest";

import type { AccountMeta } from "@/lib/relay";
import { creatorListRows } from "./CreatorList";

const row = (id: string, nickname: string) => ({ account: { id, nickname } as AccountMeta, opened: false });
const ROWS = [row("3", "Zed"), row("1", "amy"), row("2", "Max")];
const names = (q: string, group?: string[]) => creatorListRows(ROWS, q, group).map((r) => r.account.nickname);

describe("creatorListRows", () => {
  it.each([
    ["everyone, A–Z", "", undefined, ["amy", "Max", "Zed"]],
    ["search is case-blind", "  MA ", undefined, ["Max"]],
    ["a group keeps only its members", "", ["3", "2"], ["Max", "Zed"]],
    ["group and search together", "z", ["3", "2"], ["Zed"]],
    ["an empty group shows none", "", [], []],
  ])("%s", (_name, q, group, want) => {
    expect(names(q, group)).toEqual(want);
  });
});
