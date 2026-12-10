import { describe, expect, it } from "vitest";

import { BOOT_PATH_HEADER, isBootedPath } from "@/lib/inlineBoot";

import { config } from "./proxy";

describe("proxy config.matcher", () => {
  it("every matcher route is a booted path, and BOOT_PATH_HEADER", () => {
    const paths = config.matcher.filter((m): m is string => typeof m === "string");
    expect(paths.map((p) => p.replace(":accountId", "193").replace(":fanId", "604")).filter((p) => !isBootedPath(p))).toEqual([]);
    const toRe = (p: string) => new RegExp(`^${p.replace(/:[A-Za-z]+/g, "[^/]+")}$`);
    for (const booted of ["/", "/messages-pro", "/messages-pro/193/604"]) {
      expect(paths.some((p) => toRe(p).test(booted))).toBe(true);
    }
    const tagged = config.matcher.filter((m) => typeof m !== "string");
    expect(tagged).toEqual([{ source: "/:path*", has: [{ type: "header", key: BOOT_PATH_HEADER }] }]);
  });
});
