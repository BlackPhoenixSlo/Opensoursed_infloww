import { describe, expect, it, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";

vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => true }));
vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => ({ data: { permissions: { pages: ["/stats"] } } }) }));

import { useGrantedPages } from "./useGrantedPages";

describe("useGrantedPages for a chatter", () => {
  it("denies every page until the nav data lands, then grants the chatter's pages", async () => {
    const { result } = renderHook(() => useGrantedPages());
    expect(result.current).toEqual(new Set());
    await waitFor(() => expect(result.current?.has("/stats")).toBe(true), { timeout: 4000 });
  });
});
