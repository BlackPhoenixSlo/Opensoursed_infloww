import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import { createMirrorCliRunner } from "@/lib/mirrorCliRunner";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mirror-runner-"));
afterAll(() => fs.rmSync(dir, { recursive: true, force: true }));

const script = (name: string, body: string) => {
  const file = path.join(dir, `${name}.mjs`);
  fs.writeFileSync(file, body);
  return pathToFileURL(file).href;
};

const OK = script("ok", `export function runCli(argv) { return { status: argv.includes("--bad") ? 1 : 0, stdout: argv.join(","), stderr: "" }; }`);
const BROKEN_IMPORT = script("broken", `throw new Error("boom at import");\nexport function runCli() { return { status: 0, stdout: "", stderr: "" }; }`);
const HUGE = script("huge", `export function runCli() { return { status: 0, stdout: "x".repeat(5 * 1024 * 1024), stderr: "" }; }`);
const EXITS = script("exits", `export function runCli() { process.exit(1); }`);
const CRASHES = script("crashes", `await new Promise(() => setTimeout(() => { throw new Error("crash cause xyz"); }, 0));\nexport function runCli() { return { status: 0, stdout: "", stderr: "" }; }`);

describe("mirrorCliRunner", () => {
  it("returns the CLI's own status", async () => {
    const r = createMirrorCliRunner(OK);
    try {
      expect(r.run(["--bad"])).toEqual({ status: 1, stdout: "--bad", stderr: "" });
      expect(await r.runAsync(["a"])).toEqual({ status: 0, stdout: "a", stderr: "" });
    } finally {
      r.close();
    }
  });

  it.each([
    ["an import failure", BROKEN_IMPORT, /boom at import/],
    ["output over the shared buffer", HUGE, /exceeds shared buffer/],
  ])("throws on %s instead of reporting status 1", (_label, url, msg) => {
    const r = createMirrorCliRunner(url);
    try {
      expect(() => r.run()).toThrow(msg);
    } finally {
      r.close();
    }
  });

  it("rejects runAsync on an import failure", async () => {
    const r = createMirrorCliRunner(BROKEN_IMPORT);
    try {
      await expect(r.runAsync()).rejects.toThrow(/boom at import/);
    } finally {
      r.close();
    }
  });

  it("fails fast when the worker exits mid-run, then recovers with a fresh worker", () => {
    const r = createMirrorCliRunner(EXITS);
    try {
      const t0 = Date.now();
      expect(() => r.run()).toThrow(/state=3/);
      expect(Date.now() - t0).toBeLessThan(10_000);
      expect(() => r.run()).toThrow(/state=3\): worker exited \(code 1\)/);
    } finally {
      r.close();
    }
  });

  it("reports the worker's crash cause", () => {
    const r = createMirrorCliRunner(CRASHES);
    try {
      expect(() => r.run()).toThrow(/state=3\): Error: crash cause xyz/);
    } finally {
      r.close();
    }
  });
});
