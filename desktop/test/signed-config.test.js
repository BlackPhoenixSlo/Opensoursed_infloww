"use strict";

const test = require("node:test");
const assert = require("node:assert");

function load(brand) {
  const path = require.resolve("../signed.config.js");
  delete require.cache[path];
  if (brand) process.env.BRAND = brand;
  else delete process.env.BRAND;
  try {
    return require(path);
  } finally {
    delete process.env.BRAND;
  }
}

test("signed config keeps the public build and turns on Developer ID signing", () => {
  const c = load();
  assert.strictEqual(c.appId, "org.openinflowwww.desktop");
  assert.strictEqual(c.mac.identity, "62P97MQ9S6");
  assert.strictEqual(c.mac.hardenedRuntime, true);
  assert.strictEqual(c.mac.notarize, true);
  assert.strictEqual(c.mac.entitlements, "build/entitlements.mac.plist");
});

test("entitlements allow Electron JIT and Go live camera + mic under the hardened runtime", () => {
  const plist = require("fs").readFileSync(require.resolve("../build/entitlements.mac.plist"), "utf8");
  for (const k of ["cs.allow-jit", "cs.allow-unsigned-executable-memory", "device.camera", "device.audio-input"]) {
    assert.match(plist, new RegExp(`com\\.apple\\.security\\.${k.replace(".", "\\.")}</key>\\s*<true/>`));
  }
});
