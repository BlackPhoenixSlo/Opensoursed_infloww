"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { DEFAULTS, resolveBrand, BRAND } = require("../lib/brand");

test("the dev package.json carries no brand: the shell is the default Inflowwww build", () => {
  assert.deepEqual(BRAND, DEFAULTS);
  assert.equal(BRAND.name, "Inflowwww");
  assert.equal(BRAND.userData, "OpenInfloww");
  assert.equal(BRAND.serverUrl, "https://app.inflowwww.com");
  assert.equal(BRAND.askToken, true);
  assert.equal(BRAND.settingsHint, true);
});

test("an override replaces only the keys it sets", () => {
  const b = resolveBrand({ name: "Acme Desktop", userData: "AcmeDesktop", serverUrl: "https://acme.example", askToken: false });
  assert.equal(b.name, "Acme Desktop");
  assert.equal(b.userData, "AcmeDesktop");
  assert.equal(b.serverUrl, "https://acme.example");
  assert.equal(b.askToken, false);
  assert.equal(b.trayDir, DEFAULTS.trayDir);
  assert.equal(b.appId, DEFAULTS.appId);
});

test("missing, wrong-typed, empty and unknown keys fall back to defaults", () => {
  for (const o of [undefined, null, "Acme Desktop", 3]) assert.deepEqual(resolveBrand(o), DEFAULTS);
  const b = resolveBrand({ name: "", askToken: "no", userData: 5, extra: "x" });
  assert.deepEqual(b, DEFAULTS);
});
