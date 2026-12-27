import { readFileSync, statSync } from "node:fs";
import path from "node:path";

import { expect, it } from "vitest";

const root = path.resolve(__dirname, "../app");

it("the UI font weights every page preloads stay compact", () => {
  const block = /const ui = localFont\(\{([\s\S]*?)\}\);/.exec(readFileSync(path.join(root, "layout.tsx"), "utf8"))![1];
  const paths = [...block.matchAll(/path:\s*"([^"]+)"/g)].map((m) => m[1]);
  expect(paths.length).toBeGreaterThan(0);
  const total = paths.reduce((sum, p) => sum + statSync(path.join(root, p)).size, 0);
  expect(total).toBeLessThan(60_000);
});
