import { describe, expect, it } from "vitest";

import { folderSentTotal } from "./folderSent";

const stat = (sent: number) => ({ sent, priced: 0, unlocks: 0, unlock_rate: null, last_sent_at: null });
const BY = { "1": stat(3), "2": stat(4), "3": stat(0) };

describe("folderSentTotal", () => {
  it.each([
    ["sums sent over loaded media", [{ id: 1 }, { id: 2 }, { id: 3 }], BY, true, 7],
    ["counts a duplicated media id once", [{ id: 1 }, { id: 1 }, { id: "2" }], BY, true, 7],
    ["null while the folder is incomplete", [{ id: 1 }, { id: 2 }], BY, false, null],
    ["null before stats load", [{ id: 1 }], undefined, true, null],
    ["null when nothing was sent", [{ id: 3 }, { id: 9 }], BY, true, null],
  ] as const)("%s", (_n, items, by, complete, want) => {
    expect(folderSentTotal(items, by, complete)).toBe(want);
  });
});
