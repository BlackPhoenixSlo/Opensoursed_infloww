import { existsSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";
import { PHASE_PRODUCTION_BUILD, PHASE_PRODUCTION_SERVER } from "next/constants";

import config, { mirrorEnv } from "./next.config";

const ROOT = "/app";
const built = (...trees: string[]) => (dir: string) => trees.some((t) => dir === path.join(ROOT, "public", t, "pages"));
const ls = () => ["fansly-mirror", "privacy-mirror", "fansly-mirror.tmp", "img"];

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
    expect(config(PHASE_PRODUCTION_BUILD).env)
      .toEqual({ ...mirrorEnv(existsSync, __dirname), NEXT_PUBLIC_BUILD_ID: expect.any(String) });
    expect(config(PHASE_PRODUCTION_SERVER).env).toBeUndefined();
  });
});
