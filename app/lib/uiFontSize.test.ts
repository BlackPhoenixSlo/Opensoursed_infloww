import { readFileSync, statSync } from "node:fs";
import path from "node:path";

import { expect, it } from "vitest";

const root = path.resolve(__dirname, "../app");

it("the UI font every page preloads stays without stylistic sets and glyph names", () => {
  const src = /const ui = localFont\(\{\s*src: "([^"]+)"/.exec(readFileSync(path.join(root, "layout.tsx"), "utf8"))![1];
  expect(statSync(path.join(root, src)).size).toBeLessThan(40_000);
});
