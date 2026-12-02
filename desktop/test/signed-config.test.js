"use strict";

const test = require("node:test");
const assert = require("node:assert");

const credentials = { MAC_SIGN_IDENTITY: "Developer ID Application: Example", APPLE_KEYCHAIN_PROFILE: "notary" };

function load(brand, env = credentials) {
  const path = require.resolve("../signed.config.js");
  delete require.cache[path];
  const keys = ["BRAND", "MAC_SIGN_IDENTITY", "APPLE_ID", "APPLE_APP_SPECIFIC_PASSWORD", "APPLE_TEAM_ID",
    "APPLE_API_KEY", "APPLE_API_KEY_ID", "APPLE_API_ISSUER", "APPLE_KEYCHAIN_PROFILE"];
  const saved = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
  const apply = (values) => {
    for (const key of keys) {
      if (values[key] === undefined) delete process.env[key];
      else process.env[key] = values[key];
    }
  };
  apply({ ...env, BRAND: brand });
  try {
    return require(path);
  } finally {
    apply(saved);
  }
}

test("signed config keeps the public build and requires Developer ID signing and notarization", () => {
  const c = load();
  assert.strictEqual(c.appId, "org.openinflowwww.desktop");
  assert.strictEqual(c.forceCodeSigning, true);
  assert.strictEqual(c.mac.identity, credentials.MAC_SIGN_IDENTITY);
  assert.strictEqual(c.mac.hardenedRuntime, true);
  assert.strictEqual(c.mac.notarize, true);
  assert.strictEqual(c.mac.entitlements, "build/entitlements.mac.plist");
});

test("signed config rejects missing signing identity and incomplete notarization credentials", () => {
  assert.throws(() => load(undefined, {}), /MAC_SIGN_IDENTITY/);
  assert.throws(() => load(undefined, { ...credentials, MAC_SIGN_IDENTITY: "-" }), /MAC_SIGN_IDENTITY/);
  assert.throws(() => load(undefined, {
    MAC_SIGN_IDENTITY: credentials.MAC_SIGN_IDENTITY, APPLE_API_KEY: "test-key",
  }), /notarization requires/);
});

test("entitlements allow Electron JIT and Go live camera + mic under the hardened runtime", () => {
  const plist = require("fs").readFileSync(require.resolve("../build/entitlements.mac.plist"), "utf8");
  for (const k of ["cs.allow-jit", "cs.allow-unsigned-executable-memory", "device.camera", "device.audio-input"]) {
    assert.match(plist, new RegExp(`com\\.apple\\.security\\.${k.replace(".", "\\.")}</key>\\s*<true/>`));
  }
});
