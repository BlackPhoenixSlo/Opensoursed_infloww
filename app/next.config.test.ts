import { existsSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";
import { PHASE_PRODUCTION_BUILD, PHASE_PRODUCTION_SERVER } from "next/constants";

import config, { mirrorEnv } from "./next.config";

const ROOT = "/app";
const built = (...trees: string[]) => (dir: string) => trees.some((t) => dir === path.join(ROOT, "public", t, "pages"));

describe("next.config mirror env", () => {
  it.each([
    ["both trees generated", built("fansly-mirror", "privacy-mirror"), "", ""],
    ["only the Fansly tree", built("fansly-mirror"), "", "1"],
    ["only the privacy tree", built("privacy-mirror"), "1", ""],
    ["no tree", built(), "1", "1"],
  ])("%s", (_, exists, fansly, privacy) => {
    expect(mirrorEnv(exists, ROOT)).toEqual({ NEXT_PUBLIC_FANSLY_MIRROR_ABSENT: fansly, NEXT_PUBLIC_PRIVACY_MIRROR_ABSENT: privacy });
  });

  it("a build bakes the env from this checkout's trees; next start adds none", () => {
    expect(config(PHASE_PRODUCTION_BUILD).env)
      .toEqual({ ...mirrorEnv(existsSync, __dirname), NEXT_PUBLIC_BUILD_ID: expect.any(String) });
    expect(config(PHASE_PRODUCTION_SERVER).env).toBeUndefined();
  });
});
