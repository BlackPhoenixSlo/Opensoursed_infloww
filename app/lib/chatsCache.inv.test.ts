import { describe, expect, it } from "vitest";

import { compareChats } from "@/lib/chatsCache";
import type { OFChatItem } from "@/lib/relay";

const chat = (id: number | string, createdAt?: string): OFChatItem =>
  ({
    __accountId: "a1",
    withUser: { id },
    lastMessage: createdAt !== undefined ? { id: 1, createdAt } : undefined,
  }) as unknown as OFChatItem;

describe("compareChats strict weak ordering", () => {
  it("has no transitivity cycle when undated rows mix with dated rows", () => {
    const a = chat(1, "2026-10-02T00:00:00Z");
    const b = chat(2);
    const c = chat(3, "2026-10-01T00:00:00Z");
    const items = [a, b, c];
    for (const x of items) {
      expect(compareChats(x, x)).toBe(0);
      for (const y of items) {
        expect(Math.sign(compareChats(x, y)) + Math.sign(compareChats(y, x))).toBe(0);
        for (const z of items) {
          if (compareChats(x, y) < 0 && compareChats(y, z) < 0) {
            expect(compareChats(x, z)).toBeLessThan(0);
          }
        }
      }
    }
    const order1 = [a, b, c].sort(compareChats).map((x) => x.withUser.id);
    const order2 = [c, b, a].sort(compareChats).map((x) => x.withUser.id);
    expect(order1).toEqual([1, 3, 2]);
    expect(order2).toEqual(order1);
  });

  it("orders fractional seconds and timezone offsets by actual UTC instant", () => {
    const whole = chat(1, "2026-10-01T10:00:00Z");
    const frac = chat(2, "2026-10-01T10:00:00.500Z");
    const offsetEarlier = chat(3, "2026-10-01T11:30:00+02:00");
    expect(compareChats(frac, whole)).toBeLessThan(0);
    expect(compareChats(whole, offsetEarlier)).toBeLessThan(0);
    expect(compareChats(frac, offsetEarlier)).toBeLessThan(0);
  });
});
