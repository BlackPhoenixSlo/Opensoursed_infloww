const test = require("node:test");
const assert = require("node:assert/strict");
const { permissionAllowed } = require("../lib/origin.js");

const origin = "https://app.example.test";
const base = origin + "/settings";

test("app permissions require the configured origin", () => {
  for (const permission of ["notifications", "clipboard-sanitized-write"]) {
    assert.equal(permissionAllowed(permission, origin, base), true);
    assert.equal(permissionAllowed(permission, origin + "/inbox", base), true);
    assert.equal(permissionAllowed(permission, "https://other.example.test", base), false);
    assert.equal(permissionAllowed(permission, undefined, base), false);
    assert.equal(permissionAllowed(permission, origin, undefined), false);
  }
  assert.equal(permissionAllowed("clipboard-read", origin, base), false);
});
