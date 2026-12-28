import fs from "node:fs";
import path from "node:path";

export const RECORD = "CHECKED.json";
const PLAN = new URL("../../fansly/capture/mirror_plan.loyalfans.json", import.meta.url);
let planIds;
export const isPlanId = (id) => (planIds ??= new Set(fs.existsSync(PLAN) ? JSON.parse(fs.readFileSync(PLAN, "utf8")).map((row) => row.id) : [])).has(id);

export function entries(root) {
  const out = [];
  const walk = (dir, prefix) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : 1))) {
      const rel = prefix + e.name;
      if (rel === RECORD && e.isFile()) continue;
      const known = rel === "NOTICE.md" || isPlanId(rel.match(/^pages\/(.+)\.html$/)?.[1]);
      const entry = { rel, name: e.name, full: path.join(dir, e.name), dir: e.isDirectory(), file: e.isFile(), where: known ? rel : `entry ${out.length + 1}` };
      out.push(entry);
      if (entry.dir) walk(entry.full, `${rel}/`);
    }
  };
  if (root) walk(root, "");
  return out;
}
