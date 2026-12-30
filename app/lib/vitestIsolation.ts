import fs from "node:fs";
import path from "node:path";

const NEEDS_ISOLATION = /\b(?:vi\.(?:mock|doMock|stubGlobal|stubEnv|resetModules|useFakeTimers)|vi\.spyOn\(\s*(?:globalThis|global|Date|console)\b|(?:globalThis|global)\.[A-Za-z_$][\w$]*\s*=(?!=)|process\.env\.[A-Za-z0-9_]+\s*=|delete\s+process\.env\.|Object\.defineProperty\(\s*(?:window|document|navigator|global|globalThis)\b)/;
const JSDOM_NEEDS_ISOLATION = /@vitest-environment\b|test-support\/|ofMirror|fanslyMirror|privacyMirror|loyalfansMirror|\b(?:vi\.(?:mock|doMock|resetModules|hoisted|useFakeTimers)|(?:globalThis|global|window|document|navigator|history|location)\.[A-Za-z_$][\w$]*\s*=(?!=)|document\.documentElement\.(?:innerHTML|outerHTML)\s*=|document\.(?:open|write)\(|(?:HTMLElement|Element|Node|Window|Document|EventTarget)\.prototype\.[A-Za-z_$][\w$]*\s*=(?!=)|process\.env\.[A-Za-z0-9_]+\s*=|delete\s+process\.env\.|Object\.defineProperty\(\s*(?:window|document|navigator|global|globalThis|HTMLElement|Element)\b|history\.(?:pushState|replaceState)|document\.cookie\s*=|vi\.spyOn\(\s*(?:window|document|navigator|globalThis|global)\b|(?:focusManager|onlineManager|reset[A-Z]\w*|actorRenew|cellFlag|imgBlobs|identityReset|createObjectURL|revokeObjectURL)\b)/;
const SKIP_DIRS = new Set(["node_modules", ".next", "of-mirror", "fansly-mirror", "privacy-mirror"]);

export function fileNeedsIsolation(source: string): boolean {
  return NEEDS_ISOLATION.test(source);
}

export function jsdomFileNeedsIsolation(source: string): boolean {
  return JSDOM_NEEDS_ISOLATION.test(source);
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

export function findNonIsolatedJsdomFiles(
  appRoot: string,
  jsdomTs: ReadonlySet<string>,
  slowJsdom: ReadonlySet<string>,
): string[] {
  const jsdomFast: string[] = [];
  for (const rel of listTestFiles(appRoot)) {
    if (slowJsdom.has(rel)) continue;
    if (!rel.endsWith(".test.tsx") && !jsdomTs.has(rel)) continue;
    const src = fs.readFileSync(path.join(appRoot, rel), "utf8");
    if (!jsdomFileNeedsIsolation(src)) jsdomFast.push(rel);
  }
  return jsdomFast;
}
