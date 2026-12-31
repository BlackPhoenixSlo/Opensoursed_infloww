import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const ROOT = join(__dirname, "../public/of-mirror/static");

it("the mirror's stylesheets move nothing by zero depth: each such rule is a GPU layer of its own", () => {
  const sheets = readdirSync(ROOT, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".css"));
  expect(sheets.length).toBeGreaterThan(50);
  const bad = sheets.flatMap((f) => (readFileSync(join(ROOT, f), "utf8").match(/translateZ\(0(?:px)?\)|translate3d\([^()]*,\s*0(?:px)?\)/g) ?? []).map((m) => `${f}: ${m}`));
  expect(bad).toEqual([]);
});
