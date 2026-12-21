// @vitest-environment node
import { resolve } from "node:path";
import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const APP = resolve(__dirname, "..");
const eslint = new ESLint({ cwd: APP });

async function hits(attr: string): Promise<string[]> {
  const src = `export function X({ x }: { x: string }) {\n  return <button ${attr}>go</button>;\n}\n`;
  const [r] = await eslint.lintText(src, { filePath: resolve(APP, "components/__data_track_fixture__.tsx") });
  return r.messages.filter((m) => m.ruleId === "local/data-track-literal").map((m) => m.message);
}

describe("local/data-track-literal", { timeout: 60_000 }, () => {
  it.each([
    ["string literal", 'data-track="send"'],
    ["literal in braces", 'data-track={"send"}'],
    ["choice of literals", 'data-track={x === "a" ? "a" : x === "b" ? "b" : "c"}'],
    ["no data-track", 'data-x={x}'],
  ])("valid: %s", async (_n, attr) => {
    expect(await hits(attr)).toEqual([]);
  });

  it.each([
    ["variable", "data-track={x}"],
    ["template", "data-track={`s${x}`}"],
    ["choice with a variable branch", 'data-track={x === "a" ? "a" : x}'],
    ["no value", "data-track"],
  ])("invalid: %s", async (_n, attr) => {
    expect(await hits(attr)).toHaveLength(1);
  });
});
