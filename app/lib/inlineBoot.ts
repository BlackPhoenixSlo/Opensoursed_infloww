import { isThreadHeadPath } from "@/lib/bootPaths";
import { parseChatDeepLinkPath } from "@/lib/screenEntry";

export type InlineAnswer = { status: number; body: string; etag?: string | null } | null;
export type InlineData = Record<string, Promise<InlineAnswer>>;

export const BOOT_PATH_HEADER = "x-chatterly-boot-path";
export const INLINE_KEEP_MS = 10_000;
export const INLINE_THREAD_WAIT_MS = 3_000;
const IGNORED = ["t", "focus"];

export function isBootedPath(pathname: string): boolean {
  return pathname === "/" || pathname === "/messages-pro" || parseChatDeepLinkPath(pathname) !== null;
}

let seeded: number | null = null;
let clearGen = 0;
const answers = new Map<string, Promise<InlineAnswer>>();
const served = new Set<string>();
const unmarkedHeads = new Set<string>();
const droppedGen = new Map<string, number>();
const prefixDropGen = new Map<string, number>();

function prefixEpoch(key: string): number {
  let sum = 0;
  for (const [prefix, gen] of prefixDropGen) if (key.startsWith(prefix)) sum += gen;
  return sum;
}

export function inlineKey(url: string): string {
  const u = new URL(url, "http://x");
  for (const k of IGNORED) u.searchParams.delete(k);
  return u.pathname + u.search;
}

export function seedInline(data: InlineData): void {
  if (seeded != null) return;
  seeded = Date.now();
  for (const [k, p] of Object.entries(data)) answers.set(k, p);
}

function parseLacks(raw: string | null): Set<string> {
  if (!raw) return new Set();
  return new Set(raw.split(",").map((s) => s.trim()).filter(Boolean));
}

function parseChatBundleParams(u: URL): { account: string; fan: string; lacks: Set<string> } | null {
  if (u.pathname !== "/admin/screens/chat") return null;
  let account: string | null = null;
  let fan: string | null = null;
  let lacksRaw: string | null = null;
  for (const [k, v] of u.searchParams) {
    if (k === "account") {
      if (account !== null) return null;
      account = v;
    } else if (k === "fan") {
      if (fan !== null) return null;
      fan = v;
    } else if (k === "lacks") {
      if (lacksRaw !== null) return null;
      lacksRaw = v;
    } else {
      return null;
    }
  }
  if (!account || !fan) return null;
  return { account, fan, lacks: parseLacks(lacksRaw) };
}

function findChatSupersetKey(wantUrl: string): string | null {
  const want = parseChatBundleParams(new URL(wantUrl, "http://x"));
  if (!want) return null;
  for (const key of answers.keys()) {
    if (!key.startsWith("/admin/screens/chat?")) continue;
    const cand = parseChatBundleParams(new URL(key, "http://x"));
    if (!cand || cand.account !== want.account || cand.fan !== want.fan) continue;
    let covers = true;
    for (const item of want.lacks) {
      if (!cand.lacks.has(item)) {
        covers = false;
        break;
      }
    }
    if (covers) return key;
  }
  return null;
}

// A document cut mid-stream fires no DOMContentLoaded: Next never closes its stream and the promise never settles
function boundedThread(key: string, p: Promise<InlineAnswer>, since: number): Promise<InlineAnswer> {
  if (!isThreadHeadPath(key)) return p;
  let timer: ReturnType<typeof setTimeout>;
  const late = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), Math.max(0, since + INLINE_THREAD_WAIT_MS - Date.now()));
  });
  return Promise.race([p, late]).finally(() => clearTimeout(timer));
}

export function takeInline(url: string): Promise<Response | null> | null {
  if (seeded == null || answers.size === 0) return null;
  if (Date.now() - seeded > INLINE_KEEP_MS) {
    answers.clear();
    return null;
  }
  const k = inlineKey(url);
  const hitKey = answers.has(k) ? k : findChatSupersetKey(k);
  if (!hitKey) return null;
  const p = answers.get(hitKey);
  if (!p) return null;
  answers.delete(hitKey);
  const cg = clearGen;
  const kg = droppedGen.get(hitKey) ?? 0;
  const pg = prefixEpoch(hitKey);
  return Promise.resolve(boundedThread(hitKey, p, seeded)).catch(() => null).then((a) => {
    if (!a || clearGen !== cg || (droppedGen.get(hitKey) ?? 0) !== kg || prefixEpoch(hitKey) !== pg) return null;
    if (isThreadHeadPath(hitKey)) {
      served.add(hitKey);
      unmarkedHeads.add(hitKey);
    }
    const empty = a.status === 204 || a.status === 205;
    const headers: Record<string, string> = { "content-type": "application/json" };
    if (a.etag) headers.etag = a.etag;
    return new Response(empty ? null : a.body, { status: a.status, headers });
  });
}

export function claimInlined(url: string): boolean {
  return served.delete(inlineKey(url));
}

export function claimUnmarkedHead(url: string): boolean {
  return unmarkedHeads.delete(inlineKey(url));
}

export function dropInline(url: string): void {
  const k = inlineKey(url);
  answers.delete(k);
  droppedGen.set(k, (droppedGen.get(k) ?? 0) + 1);
}

export function dropInlinePrefix(prefix: string): void {
  for (const k of [...answers.keys()]) if (k.startsWith(prefix)) answers.delete(k);
  prefixDropGen.set(prefix, (prefixDropGen.get(prefix) ?? 0) + 1);
}

export function clearInline(): void {
  clearGen += 1;
  answers.clear();
}

export function resetInline(): void {
  clearInline();
  served.clear();
  unmarkedHeads.clear();
  droppedGen.clear();
  prefixDropGen.clear();
  seeded = null;
}
