import { describe, expect, it } from "vitest";

import { platformRow, type Platform } from "@/lib/platformTable";

describe("platform table row fields", () => {
  it.each<[Platform, { label: string; type: "email" | "text" } | undefined]>([
    ["onlyfans", { label: "email", type: "email" }],
    ["fansly", { label: "username or email", type: "text" }],
    ["privacy", { label: "email or CPF", type: "text" }],
    ["loyalfans", { label: "username or email", type: "text" }],
    ["fanvue", undefined],
  ])("%s loginId", (p, loginId) => {
    const row = platformRow(p);
    expect("loginId" in row ? row.loginId : undefined).toEqual(loginId);
  });
});
