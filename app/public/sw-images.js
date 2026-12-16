/* eslint-disable */
// push sha256:a47979cc4e3de9f34156545aa0804c3203c5c47653fa1564ce25bea71e4fe664
try { importScripts("/sw-push.js"); } catch (e) {
  console.warn("[sw] sw-push.js failed", e);
  // Still show every push (Apple revokes a subscription whose pushes show
  // nothing) and open the app on a click.
  self.addEventListener("push", (event) => event.waitUntil(
    fetch("/manifest.webmanifest").then((r) => r.json()).then((m) => m.name).catch(() => null)
      .then((name) => self.registration.showNotification(
        (typeof name === "string" && name) || "Inflowwww", { body: "New activity", data: { href: "/" } }))));
  self.addEventListener("notificationclick", (event) => {
    event.notification.close();
    event.waitUntil(self.clients.openWindow("/"));
  });
}
/**
 * sw-images.js — Service Worker for the chat-image proxy.
 *
 * Caches every /img and /img/by-hash response in a Cache Storage bucket
 * keyed by the asset's stable identity (path-only of the inner OF URL,
 * or the hash for /img/by-hash). OF rotates Policy/Signature/Key-Pair-Id
 * every fetch, so naive HTTP caching by full URL misses on every paint;
 * we strip those before hashing the key.
 *
 * Strategy:
 *   • cached + fresh (< TTL_MS)   → return cached
 *   • cached + stale              → return cached, refetch in background
 *   • not cached                  → fetch, store, return
 *
 * Persistence: gigabytes (Chrome offers ~60% of free disk per origin).
 * Survives tab close, browser restart, even — popout windows hit the
 * same SW so the inbox's image fetches warm the popout's cache for free.
 *
 * Registered only in production (see app/lib/registerImageSW.ts) to
 * avoid Turbopack dev confusing the SW lifecycle.
 *
 * The top imports Web Push (sw-push.js), in a try so a broken push file never
 * takes the image cache down; its catch still shows every push. The
 * `// push sha256:` line MUST be sw-push.js's sha256 (sw-push.test.ts checks
 * it): updating it is the bump, without which installed workers may keep the
 * old sw-push.js.
 */

const CACHE = "chatterly-img-v6";
const ALLOWED_FITS = new Set(["contain", "cover"]);
// 7-day soft / 30-day hard. Avatars almost never change, and our SW
// keeps the bytes — OF rotating the signed URL no longer invalidates
// us because buildKeyRequest() strips the signature query.
const TTL_MS = 7 * 24 * 3600 * 1000;
const HARD_TTL_MS = 30 * 24 * 3600 * 1000;
const CACHED_AT_HEADER = "x-cached-at";
// Cache.keys() is insertion-ordered, so trimming from the front drops the oldest writes.
const MAX_ENTRIES = 1000;
const TRIM_SLACK = 32;

let cacheGen = 0;
let cachePromise = null;
let knownSize = null;
let pendingPuts = 0;
let trimPromise = null;

function openCache() {
  if (!cachePromise) {
    cachePromise = caches.open(CACHE).catch((err) => {
      cachePromise = null;
      throw err;
    });
  }
  return cachePromise;
}

self.addEventListener("install", () => {
  // Activate immediately on first install; we don't have a previous
  // version to defer to.
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  // Drop older cache versions if the name ever bumps. Bump CACHE above
  // when the storage format changes.
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  // Identity transition wipe. Posted from UserContext.wipeIdentityCaches()
  // on login/register/logout so the next friend on the same laptop can't
  // craft a /img?u=...&account_id=<prev> URL and read the previous user's
  // cached bytes out of Cache Storage. Cache keys already include
  // account_id (see buildKeyRequest) so accidental collision is
  // impossible — this only closes the manual-snoop hole.
  if (event.data && event.data.type === "clear-cache") {
    cacheGen += 1;
    cachePromise = null;
    knownSize = null;
    trimPromise = null;
    event.waitUntil(caches.delete(CACHE));
  }
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  let url;
  try {
    url = new URL(req.url);
  } catch {
    return;
  }
  // Same-origin only — only intercept our own /img endpoints.
  if (url.origin !== self.location.origin) return;
  if (!url.pathname.startsWith("/img")) return;
  // /img/scrub returns per-frame storyboard jpgs, already disk-cached by
  // the relay (immutable Cache-Control). The browser's HTTP cache handles
  // it; trying to SW-cache it broke the per-frame keying and froze
  // every video at the first cached frame. Skip the SW for that route.
  if (url.pathname === "/img/scrub" || url.pathname.startsWith("/img/scrub/")) return;
  event.respondWith(handleImage(req, url));
});

let renewing = null;

async function fetchRenewing(req) {
  const resp = await fetch(req);
  if (resp.status !== 401) return resp;
  const body = await resp.clone().json().catch(() => null);
  const error = body && body.detail && body.detail.error;
  if (typeof error !== "string" || !error.startsWith("actor_")) return resp;
  renewing = renewing || fetch("/auth/actor", {
    method: "POST", credentials: "same-origin", headers: { Accept: "application/json" },
  }).then((r) => r.ok, () => false).finally(() => { renewing = null; });
  return (await renewing) ? fetch(req) : resp;
}

async function handleImage(req, url) {
  const keyReq = buildKeyRequest(req, url);
  if (!keyReq) return fetchRenewing(req);
  const cache = await openCache();

  const cached = await cache.match(keyReq);
  if (cached) {
    const age = ageMs(cached);
    if (age != null && age < TTL_MS) {
      return cached;
    }
    if (age != null && age < HARD_TTL_MS) {
      // Stale-while-revalidate: serve stale, refresh in background.
      event_revalidate(req, cache, keyReq);
      return cached;
    }
    // Past hard TTL — fall through to fetch.
  }

  try {
    const resp = await fetchRenewing(req);
    if (resp.ok || resp.status === 206) {
      // 206 happens on Safari's video preflight (Range request). Cache
      // only complete 200s — 206s would poison the cache with partials.
      if (resp.status === 200) {
        putWithStamp(cache, keyReq, resp.clone()).catch(() => {});
      }
    }
    return resp;
  } catch (e) {
    // Network error. If we had a stale entry, hand it back — better than
    // a broken tile.
    if (cached) return cached;
    throw e;
  }
}

function event_revalidate(req, cache, keyReq) {
  // Fire-and-forget background refresh. Errors are swallowed: the cached
  // entry is already serving the user, no need to surface a refresh
  // failure.
  fetchRenewing(req)
    .then((resp) => {
      if (resp.status === 200) {
        return putWithStamp(cache, keyReq, resp);
      }
    })
    .catch(() => {});
}

async function putWithStamp(cache, keyReq, resp) {
  if (/\bno-store\b/i.test(resp.headers.get("cache-control") || "")) return;
  const body = await resp.arrayBuffer();
  const headers = new Headers(resp.headers);
  headers.set(CACHED_AT_HEADER, new Date().toUTCString());
  const stamped = new Response(body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
  await cache.put(keyReq, stamped);
  await maybeTrim(cache);
}

function maybeTrim(cache) {
  pendingPuts += 1;
  if (knownSize !== null) {
    knownSize += 1;
    if (knownSize < MAX_ENTRIES + TRIM_SLACK) return;
  }
  if (trimPromise) return;
  const gen = cacheGen;
  trimPromise = trimCache(cache, gen).finally(() => {
    if (gen === cacheGen) trimPromise = null;
  });
  return trimPromise;
}

async function trimCache(cache, gen) {
  const before = pendingPuts;
  const keys = await cache.keys();
  const excess = keys.length - MAX_ENTRIES;
  if (excess > 0) {
    await Promise.all(keys.slice(0, excess).map((k) => cache.delete(k)));
  }
  if (gen !== cacheGen) return;
  knownSize = Math.min(keys.length, MAX_ENTRIES) + (pendingPuts - before);
}

/**
 * Construct a stable cache-key Request from the inbound URL. The actual
 * cached body is the response to this canonical key, so two different
 * signed URLs for the same physical asset share storage.
 *
 *   /img?u=<signed OF URL>&account_id=A
 *     → /img-cache-key/u/<sha1(path-only)>/A
 *
 *   /img/by-hash/<h>?account_id=A
 *     → /img-cache-key/h/<h>/A
 */
const UNIQUE_KEY_PARAMS = ["account_id", "u", "w", "fit"];

function buildKeyRequest(req, url) {
  if (req.headers.has("x-account-id")) return null;
  for (const p of UNIQUE_KEY_PARAMS) {
    if (url.searchParams.getAll(p).length > 1) return null;
  }
  const account = url.searchParams.get("account_id");
  if (!account) return null;
  const wRaw = url.searchParams.get("w");
  const fitRaw = url.searchParams.get("fit");
  const w = wRaw == null || wRaw === "" ? "" : (/^\d+$/.test(wRaw) ? wRaw : null);
  const fit = fitRaw == null || fitRaw === "" ? "" : (ALLOWED_FITS.has(fitRaw) ? fitRaw : null);
  if (w === null || fit === null || (fit && !w)) return null;
  const keyUrl = new URL("/img-cache-key", self.location.origin);
  if (url.pathname === "/img") {
    const inner = url.searchParams.get("u") || "";
    keyUrl.searchParams.set("k", "u");
    keyUrl.searchParams.set("id", stripQuery(inner).toLowerCase());
  } else {
    keyUrl.searchParams.set("k", "h");
    keyUrl.searchParams.set("id", url.pathname.replace(/^\/img\/by-hash\//, ""));
  }
  keyUrl.searchParams.set("a", account);
  if (w) {
    keyUrl.searchParams.set("w", w);
    if (fit) keyUrl.searchParams.set("fit", fit);
  }
  return new Request(keyUrl);
}

function stripQuery(u) {
  const i = u.indexOf("?");
  return i < 0 ? u : u.slice(0, i);
}

function ageMs(resp) {
  const stamp = resp.headers.get(CACHED_AT_HEADER) || resp.headers.get("date");
  if (stamp) {
    const t = new Date(stamp).getTime();
    if (Number.isFinite(t)) return Date.now() - t;
  }
  return null;
}
