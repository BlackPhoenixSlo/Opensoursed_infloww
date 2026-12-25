import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { afterEach, describe, expect, it } from "vitest";

type Dedupe = (root: string, build: string, staticUrl: string) => void;

const BIG = `.a{color:red}${".pad{margin:0}".repeat(200)}`;
const ONCE = `.b{color:blue}${".pad{margin:1px}".repeat(200)}`;
const page = (n: string) => `<html><head><style>.x{}</style><style>${BIG}</style><style media="print">${BIG}</style></head><body><p>${n}</p><template shadowrootmode="open"><style>${BIG}</style><i></i></template></body></html>`;

const roots: string[] = [];
afterEach(() => roots.splice(0).forEach((r) => rmSync(r, { recursive: true, force: true })));

describe.each(["fansly-mirror", "privacy-mirror"])("%s dedupeInlineStyles", (mirror) => {
  const dedupe = async () => (await import(pathToFileURL(resolve(__dirname, `../../scripts/${mirror}/output.mjs`)).href)).dedupeInlineStyles as Dedupe;
  const tree = (files: Record<string, string>) => {
    const root = mkdtempSync(join(tmpdir(), "dedupe-"));
    roots.push(root);
    mkdirSync(join(root, "static", "b1"), { recursive: true });
    for (const [f, html] of Object.entries(files)) {
      mkdirSync(dirname(join(root, "pages", f)), { recursive: true });
      writeFileSync(join(root, "pages", f), html);
    }
    return root;
  };

  it("moves a big style shared by pages into one css file, linked where each copy stood", async () => {
    const root = tree({ "a/index.html": page("one"), "b/c.html": `${page("two")}<style>${ONCE}</style>` });
    (await dedupe())(root, "b1", `/${mirror}/static`);
    const [css, ...more] = readdirSync(join(root, "static", "b1"));
    expect(more).toEqual([]);
    expect(css).toMatch(/^dedup-[a-p]{12}\.css$/);
    expect(readFileSync(join(root, "static", "b1", css), "utf8")).toBe(BIG);
    const link = `<link rel="stylesheet" href="/${mirror}/static/b1/${css}">`;
    for (const [f, n] of [["a/index.html", "one"], ["b/c.html", "two"]]) {
      expect(readFileSync(join(root, "pages", f), "utf8")).toContain(
        `<html><head><style>.x{}</style>${link}<style media="print">${BIG}</style></head><body><p>${n}</p><template shadowrootmode="open">${link}<i></i>`,
      );
    }
    expect(readFileSync(join(root, "pages", "b/c.html"), "utf8")).toContain(`<style>${ONCE}</style>`);
  });

  it("leaves pages alone when no big style repeats", async () => {
    const html = `<html><head><style>${ONCE}</style></head></html>`;
    const root = tree({ "a.html": html });
    (await dedupe())(root, "b1", `/${mirror}/static`);
    expect(readdirSync(join(root, "static", "b1"))).toEqual([]);
    expect(readFileSync(join(root, "pages", "a.html"), "utf8")).toBe(html);
  });
});
