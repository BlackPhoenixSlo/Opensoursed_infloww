import fs from "node:fs";
import path from "node:path";

const NEEDS_ISOLATION = /\b(?:vi\.(?:mock|doMock|stubGlobal|stubEnv|resetModules|useFakeTimers)|vi\.spyOn\(\s*(?:globalThis|global|Date|console)\b|(?:globalThis|global)\.[A-Za-z_$][\w$]*\s*=(?!=)|process\.env\.[A-Za-z0-9_]+\s*=|delete\s+process\.env\.|Object\.defineProperty\(\s*(?:window|document|navigator|global|globalThis)\b)/;
const SKIP_DIRS = new Set(["node_modules", ".next", "of-mirror", "fansly-mirror", "privacy-mirror"]);

export function fileNeedsIsolation(source: string): boolean {
  return NEEDS_ISOLATION.test(source);
}

function collectTestFiles(dir: string, root: string, out: string[]) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (SKIP_DIRS.has(entry.name)) continue;
      collectTestFiles(path.join(dir, entry.name), root, out);
    } else if (/\.test\.tsx?$/.test(entry.name)) {
      out.push(path.relative(root, path.join(dir, entry.name)).split(path.sep).join("/"));
    }
  }
}

export function listTestFiles(appRoot: string): string[] {
  const files: string[] = [];
  collectTestFiles(appRoot, appRoot, files);
  return files;
}

export function findNonIsolatedNodeFiles(
  appRoot: string,
  jsdomTs: ReadonlySet<string>,
): string[] {
  const nodeFast: string[] = [];
  for (const rel of listTestFiles(appRoot)) {
    if (!rel.endsWith(".test.ts") || jsdomTs.has(rel)) continue;
    const src = fs.readFileSync(path.join(appRoot, rel), "utf8");
    if (!fileNeedsIsolation(src)) nodeFast.push(rel);
  }
  return nodeFast;
}
