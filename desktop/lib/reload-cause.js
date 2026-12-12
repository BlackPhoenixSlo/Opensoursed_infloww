"use strict";

const { parseDeepLink } = require("./deeplink");

const DESKTOP_CAUSES = Object.freeze([
  "desktop_crash",
  "desktop_unresponsive",
  "desktop_reload",
  "desktop_capture",
  "desktop_reconnect",
  "desktop_relaunch",
  "desktop_open_chat",
]);
const MAX_AGE_MS = 30_000;
const CAUSE_ARG = "--reload-cause=";

// Handed to the preload of the window's next document, which writes it where the app's reloadCause.ts reads it: a crashed page fires no pagehide and cannot be told before.
function createReloadCauses({ now = Date.now } = {}) {
  const pending = new Map();
  return {
    note(id, cause) {
      if (DESKTOP_CAUSES.includes(cause)) pending.set(id, { cause, at: now() });
    },
    take(id) {
      const p = pending.get(id);
      pending.delete(id);
      return p && now() - p.at <= MAX_AGE_MS ? `${p.cause}@${p.at}` : "";
    },
    drop(id) {
      pending.delete(id);
    },
  };
}

function causeFromArgv(argv) {
  const arg = (argv || []).find((a) => typeof a === "string" && a.startsWith(CAUSE_ARG));
  const cause = arg && arg.slice(CAUSE_ARG.length);
  return DESKTOP_CAUSES.includes(cause) ? cause : undefined;
}

function relaunchArgs(argv, chatLink) {
  const kept = argv.filter((a) => !a.startsWith(CAUSE_ARG) && !parseDeepLink(a));
  return [...kept, `${CAUSE_ARG}desktop_relaunch`, ...(chatLink ? [chatLink] : [])];
}

module.exports = { DESKTOP_CAUSES, MAX_AGE_MS, createReloadCauses, causeFromArgv, relaunchArgs };
