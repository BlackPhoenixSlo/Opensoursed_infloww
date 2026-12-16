"use strict";

const { originOf } = require("./origin");
const { BRAND } = require("./brand");

const RENEW_MS = 10000;
const RENEW_JS = `fetch("/auth/actor", { method: "POST", credentials: "same-origin", cache: "no-store",
  headers: { Accept: "application/json" }, signal: AbortSignal.timeout(${RENEW_MS}) }).then((r) => r.ok, () => false)`;

function isActorRefusal(status, body) {
  const error = status === 401 && body && body.detail && body.detail.error;
  return typeof error === "string" && error.startsWith("actor_");
}

async function actorRefusal(resp) {
  if (resp.status !== 401) return false;
  return isActorRefusal(resp.status, await resp.clone().json().catch(() => null));
}

function renewInPage(wc) {
  let timer;
  return Promise.race([
    wc.executeJavaScript(RENEW_JS, true).then((ok) => ok === true),
    new Promise((resolve) => {
      timer = setTimeout(() => resolve(false), RENEW_MS + 2000);
    }),
  ])
    .catch(() => false)
    .finally(() => clearTimeout(timer));
}

function createRenewingFetch(fetchFn, appContents = () => null) {
  let inflight = null;
  function renew(origin) {
    const wc = appContents();
    // /auth/actor refuses any Sec-Fetch-Site but same-origin; the app page's own fetch is same-origin by construction
    if (!wc || wc.isDestroyed() || wc.isCrashed() || originOf(wc.getURL()) !== origin) return Promise.resolve(false);
    inflight ??= renewInPage(wc).finally(() => {
      inflight = null;
    });
    return inflight;
  }
  return async function renewingFetch(url, init = {}) {
    const r = await fetchFn(url, init);
    if (new URL(url).pathname.startsWith("/auth/") || !(await actorRefusal(r))) return r;
    if (!(await renew(originOf(url))) || init.signal?.aborted) return r;
    return fetchFn(url, init);
  };
}

async function captureHeaders(relayFetch, uid) {
  try {
    const r = await relayFetch("/auth/cells", {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
    if (r.status === 404) return {};
    if (!r.ok) return { refused: { status: r.status, text: await r.text() } };
    const body = await r.json().catch(() => null);
    if (!body || typeof body !== "object") return null;
    if (!Array.isArray(body.cells)) return {};
    if (!Array.isArray(body.accounts)) return null;
    const known = body.accounts.some((a) => a && a.platform === "onlyfans" && String(a.account_id) === String(uid));
    return known ? { "X-Account-Id": String(uid) } : {};
  } catch {
    return null;
  }
}

function saveOutcome(status, text) {
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
  }
  if (isActorRefusal(status, body)) {
    return {
      status: "error",
      error: `${BRAND.name} couldn't refresh your sign-in. Reload ${BRAND.name} or sign in again, then Retry save.`,
      rearm: false,
    };
  }
  if (status === 401) return { status: "ready", error: null, rearm: true };
  const d = body && body.detail;
  const detail = typeof d === "string" ? d : (d && d.message) || "";
  let error = `Saving failed (HTTP ${status}). Retry save, or see Technical details.`;
  if (status === 403) error = `${BRAND.name} refused to save this account to you. It may belong to another agency.`;
  else if (status === 400 || status === 422) {
    error = `OnlyFans' session wasn't accepted${detail ? ` (${detail})` : ""}. Open your Messages again, then Retry save.`;
  } else if (status >= 500) error = `The ${BRAND.name} server had a problem saving. Wait a moment, then Retry save.`;
  return { status: "error", error, rearm: false };
}

module.exports = { createRenewingFetch, captureHeaders, isActorRefusal, saveOutcome };
