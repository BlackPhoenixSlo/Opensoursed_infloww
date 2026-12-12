import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./route";

describe("GET /api/build-id", () => {
  afterEach(() => vi.unstubAllEnvs());
  it.each<[string, string | undefined, boolean]>([
    ["STALE_TAB_RELOAD unset → stale reload on", undefined, true],
    ["STALE_TAB_RELOAD=0 → kill switch", "0", false],
  ])("%s", async (_name, flag, want) => {
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "b1");
    if (flag !== undefined) vi.stubEnv("STALE_TAB_RELOAD", flag);
    expect(await GET().json()).toEqual({ id: "b1", staleReload: want });
  });
});
