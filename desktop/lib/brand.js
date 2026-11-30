"use strict";

const DEFAULTS = Object.freeze({
  name: "Inflowwww",
  userData: "OpenInfloww",
  serverUrl: "https://app.inflowwww.com",
  askToken: true,
  settingsHint: true,
  appId: "org.openinflowwww.desktop",
  copyright: "© Inflowwww contributors",
  trayDir: "assets",
});

function resolveBrand(override) {
  const o = override && typeof override === "object" ? override : {};
  const out = {};
  for (const [k, v] of Object.entries(DEFAULTS)) out[k] = typeof o[k] === typeof v && o[k] !== "" ? o[k] : v;
  return Object.freeze(out);
}

// electron-builder extraMetadata writes `brand` into the packaged package.json
const BRAND = resolveBrand(require("../package.json").brand);

module.exports = { DEFAULTS, resolveBrand, BRAND };
