import { describe, expect, it } from "vitest";

import { referralsPollMs } from "./useReferrals";

const resp = (refreshing?: string[]) => ({ rows: [], unavailable: [], ...(refreshing ? { refreshing } : {}) });

describe("referralsPollMs", () => {
  it.each([
    ["a stale answer polls", "success", resp(["a1"]), 5_000],
    ["a fresh answer stops", "success", resp(), false],
    ["an error after a stale answer stops", "error", resp(["a1"]), false],
    ["no answer yet stops", "pending", undefined, false],
  ] as const)("%s", (_name, status, data, want) => {
    expect(referralsPollMs({ status, data })).toBe(want);
  });
});
