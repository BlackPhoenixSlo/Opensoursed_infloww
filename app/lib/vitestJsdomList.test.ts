import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { listTestFiles } from "./vitestIsolation";
import { JSDOM_TS } from "./vitestJsdomList";

const APP = resolve(__dirname, "..");
const USES_DOM = /@testing-library\/|\blocal[S]torage\b/;

describe("JSDOM_TS", () => {
  it("lists only test files that exist", () => {
    expect(JSDOM_TS.filter((f) => !existsSync(join(APP, f)))).toEqual([]);
  });

  it("covers every .test.ts that uses the DOM", () => {
    const listed = new Set(JSDOM_TS);
    const missing = listTestFiles(APP).filter((f) => f.endsWith(".test.ts") && !listed.has(f)
      && USES_DOM.test(readFileSync(join(APP, f), "utf8")));
    expect(missing).toEqual([]);
  });
});
