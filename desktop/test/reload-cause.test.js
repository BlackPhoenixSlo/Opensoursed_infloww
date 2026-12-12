const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const { DESKTOP_CAUSES, MAX_AGE_MS, createReloadCauses, causeFromArgv, relaunchArgs } = require("../lib/reload-cause.js");

test("a noted cause goes to the next document of that window only, once", () => {
  let t = 1_800_000_000_000;
  const causes = createReloadCauses({ now: () => t });
  causes.note(7, "desktop_crash");
  assert.strictEqual(causes.take(8), "");
  t += 500;
  assert.strictEqual(causes.take(7), `desktop_crash@${t - 500}`);
  assert.strictEqual(causes.take(7), "");
});

test("a cause no load picked up in time, or one the app does not know, is never handed over", () => {
  let t = 1_800_000_000_000;
  const causes = createReloadCauses({ now: () => t });
  causes.note(1, "desktop_reload");
  t += MAX_AGE_MS + 1;
  assert.strictEqual(causes.take(1), "");
  causes.note(1, "typed text");
  assert.strictEqual(causes.take(1), "");
});

test("a relaunch carries its cause and the open chat to the next process, and only the latest", () => {
  const argv = [".", "--dev", "--reload-cause=desktop_crash", "inflowwww://chat/old/1"];
  const next = relaunchArgs(argv, "inflowwww://chat/acc/42");
  assert.deepStrictEqual(next, [".", "--dev", "--reload-cause=desktop_relaunch", "inflowwww://chat/acc/42"]);
  assert.strictEqual(causeFromArgv(next), "desktop_relaunch");
  assert.deepStrictEqual(relaunchArgs(["."], null), [".", "--reload-cause=desktop_relaunch"]);
  assert.strictEqual(causeFromArgv(["--reload-cause=bogus"]), undefined);
  assert.strictEqual(causeFromArgv(["."]), undefined);
});

test("a failed load drops the cause it was noted for", () => {
  const causes = createReloadCauses();
  causes.note(3, "desktop_reconnect");
  causes.drop(3);
  assert.strictEqual(causes.take(3), "");
});

test("the registry's desktop causes are exactly these, so app/lib/reloadCause.ts (pinned to the same registry) and the relay keep each one", () => {
  const root = path.join(__dirname, "..", "..");
  for (const file of ["app/lib/perfKinds.json", "service/perf_kinds.json"]) {
    const known = JSON.parse(fs.readFileSync(path.join(root, file), "utf8")).kinds.tab.reloadCause;
    const desktop = known.filter((c) => c.startsWith("desktop_") && c !== "desktop_main");
    assert.deepStrictEqual(desktop, [...DESKTOP_CAUSES], file);
  }
});
