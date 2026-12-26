import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";
import { PHASE_PRODUCTION_BUILD, PHASE_PRODUCTION_SERVER } from "next/constants";

import config, { mirrorEnv } from "./next.config";

const ROOT = "/app";
const built = (...trees: string[]) => (dir: string) => trees.some((t) => dir === path.join(ROOT, "public", t, "pages"));
const ls = () => ["fansly-mirror", "privacy-mirror", "fansly-mirror.tmp", "img"];
const brotli = createRequire(import.meta.url)("./lib/brotliStatic.js") as { install: (dist: string) => () => void };
const buildId = process.env.NEXT_PUBLIC_BUILD_ID;

afterEach(() => {
  vi.restoreAllMocks();
  if (buildId === undefined) delete process.env.NEXT_PUBLIC_BUILD_ID;
  else process.env.NEXT_PUBLIC_BUILD_ID = buildId;
});

describe("next.config mirror env", () => {
  it.each([
    ["both trees generated", built("fansly-mirror", "privacy-mirror"), "fansly,privacy"],
    ["only the Fansly tree", built("fansly-mirror"), "fansly"],
    ["only the privacy tree", built("privacy-mirror"), "privacy"],
    ["no tree", built(), ""],
  ])("%s", (_, exists, present) => {
    expect(mirrorEnv(exists, ROOT, ls)).toEqual({ NEXT_PUBLIC_MIRRORS_PRESENT: present });
  });

  it("a build bakes the env from this checkout's trees; next start adds none", () => {
    vi.spyOn(brotli, "install").mockReturnValue(() => {});
    expect(config(PHASE_PRODUCTION_BUILD).env)
      .toEqual({ ...mirrorEnv(existsSync, __dirname), NEXT_PUBLIC_BUILD_ID: expect.any(String) });
    expect(config(PHASE_PRODUCTION_SERVER).env).toBeUndefined();
  });

  it("next start still starts when the brotli install fails", () => {
    vi.spyOn(brotli, "install").mockImplementation(() => { throw new Error("bad .br"); });
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(config(PHASE_PRODUCTION_SERVER).distDir).toBeDefined();
    expect(log).toHaveBeenCalledWith("brotli-static: off: Error: bad .br");
  });
});
