import { describe, expect, it } from "vitest";

import { tapPath } from "./nativePush";

const tap = (data: Record<string, unknown> | undefined, actionId = "tap") => ({ actionId, notification: { data } });

describe("tapPath", () => {
  it.each<[string, ReturnType<typeof tap>, string[], string | null]>([
    ["this server's row", tap({ href: "/x", sid: "s1" }), ["s0", "s1"], "/x"],
    ["another server's row", tap({ href: "/x", sid: "s9" }), ["s1"], null],
    ["a sid but nothing registered here", tap({ href: "/x", sid: "s1" }), [], null],
    ["a relay that sends no sid", tap({ href: "/x" }), [], "/x"],
    ["a non-string sid", tap({ href: "/x", sid: 1 }), ["1"], null],
    ["a null sid", tap({ href: "/x", sid: null }), [], null],
    ["off-site href", tap({ href: "https://x.example/a", sid: "s1" }), ["s1"], null],
    ["protocol-relative href", tap({ href: "//evil", sid: "s1" }), ["s1"], null],
    ["no href", tap({ sid: "s1" }), ["s1"], null],
    ["no data", tap(undefined), ["s1"], null],
    ["not a tap", tap({ href: "/x", sid: "s1" }, "dismiss"), ["s1"], null],
  ])("%s", (_l, action, mine, want) => {
    expect(tapPath(action, mine)).toBe(want);
  });
});
