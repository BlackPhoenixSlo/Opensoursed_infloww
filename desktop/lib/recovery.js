"use strict";


const MAX_RELOADS = 3;
const WINDOW_MS = 5 * 60 * 1000;

function createReloadLimiter({ max = MAX_RELOADS, windowMs = WINDOW_MS, now = Date.now } = {}) {
  let stamps = [];
  return {
    tryReload() {
      const t = now();
      stamps = stamps.filter((s) => t - s < windowMs);
      if (stamps.length >= max) return false;
      stamps.push(t);
      return true;
    },
  };
}

const UNRESPONSIVE_GRACE_MS = 15_000;

function unresponsiveGraceMs(env = process.env) {
  const raw = env.OPENINFLOWW_UNRESPONSIVE_GRACE_MS;
  const n = raw ? Number(raw) : NaN;
  return Number.isFinite(n) && n >= 0 ? n : UNRESPONSIVE_GRACE_MS;
}

function createGraceTimer({ ms, onExpire, setTimer = setTimeout, clearTimer = clearTimeout }) {
  let timer = null;
  return {
    arm() {
      if (timer) return;
      timer = setTimer(() => {
        timer = null;
        onExpire();
      }, ms);
    },
    cancel() {
      if (!timer) return;
      clearTimer(timer);
      timer = null;
    },
    armed: () => timer !== null,
  };
}

function routeToRemember(url, appOrigin) {
  if (!appOrigin) return null;
  let u;
  try {
    u = new URL(url);
  } catch {
    return null;
  }
  if (u.origin !== appOrigin) return null;
  // Strip the share token so it is never kept or re-sent.
  u.searchParams.delete("t");
  return `${u.pathname}${u.search}`;
}

module.exports = { MAX_RELOADS, WINDOW_MS, UNRESPONSIVE_GRACE_MS, createReloadLimiter, unresponsiveGraceMs, createGraceTimer, routeToRemember };
