import fs from "node:fs";
import path from "node:path";

import { STATIC_URL } from "./kinds.mjs";
import { letters } from "./styles.mjs";
import { entries } from "./tree.mjs";

const STYLE_MIN_BYTES = 2048;
const PLAIN_STYLE = /<style>([\s\S]*?)<\/style>/g;

export function dedupeInlineStyles(stage, build) {
  const pages = entries(path.join(stage, "pages")).filter((e) => e.file);
  const counts = new Map();
  for (const { full } of pages)
    for (const [, css] of fs.readFileSync(full, "utf8").matchAll(PLAIN_STYLE)) if (css.length >= STYLE_MIN_BYTES) counts.set(letters(css), (counts.get(letters(css)) || 0) + 1);
  for (const { full } of pages) {
    const html = fs.readFileSync(full, "utf8");
    const made = html.replace(PLAIN_STYLE, (all, css) => {
      const name = css.length >= STYLE_MIN_BYTES && letters(css);
      if (!name || counts.get(name) < 2) return all;
      const file = path.join(stage, "static", build, `dedup-${name}.css`);
      if (!isFile(file)) fs.writeFileSync(file, css);
      return `<link rel="stylesheet" href="${STATIC_URL}/${build}/dedup-${name}.css">`;
    });
    if (made !== html) fs.writeFileSync(full, made);
  }
}

const isFile = (p) => fs.lstatSync(p, { throwIfNoEntry: false })?.isFile() === true;

export function install({ stage, out, old, files }) {
  const before = files.map(([file]) => [file, isFile(file) ? fs.readFileSync(file) : null]);
  const had = fs.existsSync(out);
  let swapped = false;
  try {
    for (const [file, text] of files) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(`${file}.tmp`, text);
    }
    fs.mkdirSync(path.dirname(out), { recursive: true });
    if (had) fs.renameSync(out, old);
    swapped = true;
    fs.renameSync(stage, out);
    for (const [file] of files) fs.renameSync(`${file}.tmp`, file);
  } catch (e) {
    if (swapped) {
      fs.rmSync(out, { recursive: true, force: true });
      if (had) fs.renameSync(old, out);
      for (const [file, data] of before) {
        if (data) fs.writeFileSync(file, data);
        else if (isFile(file)) fs.rmSync(file);
      }
    }
    throw e;
  }
  try {
    fs.rmSync(old, { recursive: true, force: true });
    return true;
  } catch {
    return false;
  }
}
