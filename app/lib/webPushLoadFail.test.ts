import { describe, expect, it, vi } from "vitest";

const { fail, loaded } = vi.hoisted(() => ({ fail: { on: true }, loaded: vi.fn() }));
vi.mock("./webPushCore", async (importOriginal) => {
  if (fail.on) throw new Error("chunk 404");
  loaded();
  return importOriginal();
});

import { forgetPush, leaveServer, primePush } from "@/lib/webPush";

describe("webPushCore chunk failing to load", () => {
  it("background prime stays quiet, sign-out still resolves, leaving still goes", async () => {
    await expect(primePush()).resolves.toBeUndefined();
    await expect(forgetPush()).resolves.toBeUndefined();
    const go = vi.fn();
    await leaveServer("https://other.example/", go);
    expect(go.mock.calls).toEqual([["https://other.example/"]]);
  });

  it("a later call retries the load instead of reusing the failure", async () => {
    fail.on = false;
    const go = vi.fn();
    await leaveServer("https://other.example/", go);
    expect(loaded).toHaveBeenCalled();
  });
});
