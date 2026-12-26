import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const APP_ROOT = path.resolve(__dirname, "..");
const IMPORT_RE = /(?:import|export)\s+(?!type\s)[^;]*?from\s+["']([^"']+)["']/gs;

function resolveLocal(fromFile: string, spec: string): string | null {
  const base = spec.startsWith("@/")
    ? path.join(APP_ROOT, spec.slice(2))
    : spec.startsWith(".")
      ? path.resolve(path.dirname(fromFile), spec)
      : null;
  if (!base) return null;
  for (const cand of [base, `${base}.ts`, `${base}.tsx`, path.join(base, "index.ts"), path.join(base, "index.tsx")]) {
    if (existsSync(cand)) return path.normalize(cand);
  }
  return null;
}

function reachableModules(entryRel: string): Set<string> {
  const start = path.normalize(path.join(APP_ROOT, entryRel));
  const seen = new Set<string>([start]);
  const queue = [start];
  while (queue.length > 0) {
    const cur = queue.shift()!;
    const src = readFileSync(cur, "utf8");
    for (const m of src.matchAll(IMPORT_RE)) {
      const next = resolveLocal(cur, m[1]);
      if (next && !seen.has(next)) {
        seen.add(next);
        queue.push(next);
      }
    }
  }
  return new Set([...seen].map((p) => path.relative(APP_ROOT, p).replaceAll("\\", "/")));
}

const MIRROR_LEAF_ALLOWLIST = new Set(["lib/ofMirrorKeys.ts", "lib/ofMirrorFormat.ts"]);

describe("chat, growth & smart-messages import graph excludes OF mirror modules", () => {
  it.each([
    "hooks/useGrowth.ts",
    "components/growth/createPromotionForm.ts",
    "app/growth/tracking-links/page.tsx",
    "app/growth/redirect-links/page.tsx",
    "app/growth/bio-pages/page.tsx",
    "app/growth/bio-pages/[profileId]/page.tsx",
    "app/growth/smart-messages/page.tsx",
    "app/growth/profile-promotion/page.tsx",
    "app/messages-pro/page.tsx",
    "app/messages-pro/[accountId]/[fanId]/page.tsx",
    "components/chat/FanDrawer.tsx",
    "components/chat/SaveToListsModal.tsx",
  ])("%s does not transitively import OF mirror modules", (entry) => {
    const pulled = [...reachableModules(entry)].filter(
      (mod) => /^lib\/ofMirror[^/]*\.tsx?$/.test(mod) && !MIRROR_LEAF_ALLOWLIST.has(mod),
    );
    expect(pulled, `${entry} unexpectedly pulls OF mirror modules`).toEqual([]);
  });
});
