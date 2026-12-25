import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const STYLE_MIN_BYTES = 2048;
const PLAIN_STYLE = /<style>([\s\S]*?)<\/style>/g;
const cssName = (css) => `dedup-${[...crypto.createHash("sha256").update(css).digest("hex").slice(0, 12)].map((c) => "abcdefghijklmnop"[parseInt(c, 16)]).join("")}.css`;

export function dedupeInlineStyles(root, build, staticUrl) {
  const htmlFiles = [];
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.isFile() && e.name.endsWith(".html")) htmlFiles.push(p);
    }
  };
  walk(path.join(root, "pages"));
  const counts = new Map();
  const docs = htmlFiles.map((file) => {
    const html = fs.readFileSync(file, "utf8");
    for (const m of html.matchAll(PLAIN_STYLE)) {
      const css = m[1];
      if (css.length >= STYLE_MIN_BYTES) counts.set(css, (counts.get(css) || 0) + 1);
    }
    return { file, html };
  });
  const staticDir = path.join(root, "static", build);
  const urls = new Map();
  for (const [css, n] of counts) {
    if (n < 2) continue;
    const name = cssName(css);
    fs.writeFileSync(path.join(staticDir, name), css);
    urls.set(css, `${staticUrl}/${build}/${name}`);
  }
  for (const { file, html } of docs) {
    const next = html.replace(PLAIN_STYLE, (full, css) => {
      const href = urls.get(css);
      return href ? `<link rel="stylesheet" href="${href}">` : full;
    });
    if (next !== html) fs.writeFileSync(file, next);
  }
}

export function install({ stage, out, old, files }) {
  for (const [file, text] of files) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(`${file}.tmp`, text);
  }
  fs.mkdirSync(path.dirname(out), { recursive: true });
  if (fs.existsSync(out)) fs.renameSync(out, old);
  fs.renameSync(stage, out);
  for (const [file] of files) fs.renameSync(`${file}.tmp`, file);
  fs.rmSync(old, { recursive: true, force: true });
}

export function printSummary({ pages, build, unhashed, redirected, prose, people, sections, stats, hidden, canvases, counts, entries }) {
  console.log(`privacy-mirror: ${pages.length} pages written, build ${build}, ${people} other people scrubbed`);
  if (redirected) console.log(`  pages redirected onto another captured page: ${redirected}`);
  if (prose) console.log(`  states with a prose opener, deep link only: ${prose}`);
  if (unhashed) console.log(`  entries with no bundle hash, read as build ${build}: ${unhashed}`);
  for (const s of sections) console.log(`  ${s}: ${pages.filter((p) => p.section === s).length}`);
  console.log(`  assets: ${stats.copied} copied, ${stats.bytes} bytes`);
  for (const line of [...stats.blanked, ...hidden]) console.log(`  ${line}`);
  console.log(`  canvases replaced: ${canvases}`);
  console.log(`  counts templated: ${counts.tagged} (${counts.loose} amounts with no API field)`);
  for (const e of entries) if (e.shadow_roots || e.iframes) console.log(`  entry ${e.id}: ${Number(e.shadow_roots) || 0} shadow roots, ${Number(e.iframes) || 0} iframes`);
}
