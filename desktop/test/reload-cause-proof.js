"use strict";

const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { mkdtempSync, writeFileSync } = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { app, BrowserWindow, Menu } = require("electron");

assert.ok(app.commandLine.hasSwitch("user-data-dir"), "Pass a fresh --user-data-dir");
const CHILD = app.commandLine.getSwitchValue("proof-child");
const out = app.commandLine.getSwitchValue("proof-out");
const CHAT = "/messages-pro/acc/42";
const DRAFT_KEY = "mp:draft:acc:42";
const KEY = "chatterly:reload-cause";
const GRACE_MS = 400;
const CONNECT = "infloww-rea-connect-of";
const EXT_LINK = `<a href="#">Install Chrome Extension</a>`;
const PAGE = `<title>Inflowwww</title><script>
  window.__boot = {
    cause: sessionStorage.getItem("${KEY}"),
    navType: performance.getEntriesByType("navigation")[0].type,
    path: location.pathname,
    draft: sessionStorage.getItem(${JSON.stringify(DRAFT_KEY)}),
  };
  sessionStorage.removeItem("${KEY}");
</script><textarea aria-label="Draft"></textarea><p>chat</p>`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let stage = "starting the app";
const timeout = setTimeout(() => {
  console.error(`Timed out while ${stage}`);
  process.exit(1);
}, CHILD ? 40000 : 120000);

const bootOf = async (wc) => {
  const boot = await wc.executeJavaScript("window.__boot");
  return { ...boot, cause: boot.cause && boot.cause.split("@")[0] };
};

async function step(name, wc, act) {
  stage = name;
  const loaded = once(wc, "did-finish-load");
  await act();
  await loaded;
  return { step: name, ...(await bootOf(wc)) };
}

const menuItem = (label) => {
  for (const top of Menu.getApplicationMenu().items) {
    const item = top.submenu && top.submenu.items.find((i) => i.label === label);
    if (item) return item;
  }
  throw new Error(`no menu item ${label}`);
};

async function startMain() {
  const mainCreated = once(app, "browser-window-created");
  const shell = require("../main");
  const [, main] = await mainCreated;
  const wc = main.webContents;
  if (wc.isLoading() || !wc.getURL()) await once(wc, "did-finish-load");
  return { shell, wc };
}

async function child() {
  let wc;
  stage = `relaunched (${CHILD})`;
  if (CHILD === "settings") {
    const settingsCreated = once(app, "browser-window-created");
    require("../main");
    const [, settings] = await settingsCreated;
    if (settings.webContents.isLoading() || !settings.webContents.getURL()) await once(settings.webContents, "did-finish-load");
    const mainCreated = once(app, "browser-window-created");
    const loaded = mainCreated.then(([, w]) => once(w.webContents, "did-finish-load").then(() => w.webContents));
    settings.webContents.executeJavaScript(`window.fasttNative.saveConfig({ serverUrl: ${JSON.stringify(process.env.PROOF_BASE)} })`).catch(() => {});
    stage = "main window after the settings save";
    wc = await loaded;
  } else {
    ({ wc } = await startMain());
  }
  console.log(`PROOF_CHILD ${JSON.stringify(await bootOf(wc))}`);
}

async function relaunched(args, mode, base) {
  const dir = mkdtempSync(path.join(os.tmpdir(), "reload-proof-child-"));
  const childArgs = args
    .filter((a) => !a.startsWith("--user-data-dir=") && !a.startsWith("--proof-out="))
    .concat([`--user-data-dir=${dir}`, `--proof-child=${mode}`, ...(args.includes("--no-sandbox") ? [] : ["--no-sandbox"])]);
  const env = { ...process.env, PROOF_BASE: base };
  delete env.ELECTRON_RUN_AS_NODE;
  if (mode === "settings") {
    delete env.OPENINFLOWW_URL;
    writeFileSync(path.join(dir, "fastt-desktop-config.json"), JSON.stringify({ serverUrl: base, configured: true }));
  }
  const proc = spawn(process.execPath, childArgs, { env, stdio: ["ignore", "pipe", "inherit"] });
  let text = "";
  proc.stdout.on("data", (d) => (text += d));
  const [code] = await once(proc, "exit");
  const line = text.split("\n").find((l) => l.startsWith("PROOF_CHILD "));
  assert.ok(line, `relaunched process printed no result (exit ${code})`);
  const step = mode === "settings" ? "after Clear Cache and Relaunch, via the Settings window" : "after Clear Cache and Relaunch";
  return { step, ...JSON.parse(line.slice("PROOF_CHILD ".length)) };
}

async function verify() {
  const server = http.createServer((req, res) => {
    res.setHeader("Content-Type", "text/html");
    res.end(req.url.startsWith("/creators") ? PAGE + EXT_LINK : PAGE);
  });
  await once(server.listen(0, "127.0.0.1"), "listening");
  const base = `http://127.0.0.1:${server.address().port}`;
  process.env.OPENINFLOWW_URL = base;
  process.env.OPENINFLOWW_UNRESPONSIVE_GRACE_MS = String(GRACE_MS);
  const { shell, wc } = await startMain();
  assert.equal(await wc.executeJavaScript("window.fasttShell.hwAccel"), true, "fasttShell.hwAccel carries the startup pref");
  const rows = [];
  rows.push(await step("open the chat", wc, () => wc.executeJavaScript(`location.assign(${JSON.stringify(CHAT)})`)));
  const draft = JSON.stringify({ who: "chatter:1", at: Date.now(), text: "saved before the crash" });
  await wc.executeJavaScript(`sessionStorage.setItem(${JSON.stringify(DRAFT_KEY)}, ${JSON.stringify(draft)})`);
  rows.push(await step("renderer crash", wc, () => wc.forcefullyCrashRenderer()));

  stage = "a pause that ends inside the grace period";
  let loads = 0;
  const countLoad = () => loads++;
  wc.on("did-finish-load", countLoad);
  wc.emit("unresponsive");
  await sleep(GRACE_MS / 4);
  wc.emit("responsive");
  await sleep(GRACE_MS * 3);
  assert.equal(loads, 0, "unresponsive then responsive inside the grace period reloads nothing");

  stage = "an in-app navigation during a pause";
  wc.emit("unresponsive");
  await wc.executeJavaScript(`history.pushState(null, "", "/creators"); history.pushState(null, "", ${JSON.stringify(CHAT)})`);
  await sleep(GRACE_MS * 3);
  assert.equal(loads, 0, "a same-document navigation proves the page answers: no reload");

  const hungAt = Date.now();
  rows.push(await step("window not responding past the grace period", wc, () => {
    wc.emit("unresponsive");
    wc.emit("unresponsive");
  }));
  assert.ok(Date.now() - hungAt >= GRACE_MS, "the reload waited out the grace period");
  await sleep(GRACE_MS * 3);
  assert.equal(loads, 1, "a hang past the grace period reloads exactly once");
  wc.removeListener("did-finish-load", countLoad);

  rows.push(await step("View → Reload", wc, () => menuItem("Reload").click()));
  rows.push(await step("View → Reconnect", wc, () => menuItem("Reconnect").click()));
  rows.push(await step("reload after OF capture", wc, () => shell.reloadMainAfterCapture()));
  rows.push(await step("reload no shell path asked for", wc, () => wc.reload()));

  stage = "muting OS alerts in the page reaches the shell before any reload";
  const relayNoticeSettings = () => shell.notifCache.current();
  assert.equal(relayNoticeSettings().osPing, true);
  await wc.executeJavaScript(`localStorage.setItem("chatterly:notif-settings:v1", JSON.stringify({ osPing: false }));
    window.dispatchEvent(new CustomEvent("chatterly:notif-settings"))`);
  await sleep(200);
  assert.equal(relayNoticeSettings().osPing, false, "the page's settings event reached main");
  await step("reload after muting", wc, () => wc.reload());
  assert.equal(relayNoticeSettings().osPing, false, "still muted across the reload: no native alert");
  await wc.executeJavaScript(`localStorage.removeItem("chatterly:notif-settings:v1"); window.dispatchEvent(new CustomEvent("chatterly:notif-settings"))`);
  await sleep(200);
  assert.equal(relayNoticeSettings().osPing, true);

  stage = "the Connect OnlyFans button follows the Creators page only";
  const hasConnect = () => wc.executeJavaScript(`!!document.getElementById("${CONNECT}")`);
  await wc.executeJavaScript(`document.body.insertAdjacentHTML("beforeend", ${JSON.stringify(EXT_LINK)})`);
  await sleep(2500);
  assert.equal(await hasConnect(), false, "no DOM scan off the Creators page");
  await wc.executeJavaScript(`history.pushState(null, "", "/creators")`);
  await sleep(300);
  assert.equal(await hasConnect(), true, "an in-app move to Creators adds the button");
  await wc.executeJavaScript(`history.pushState(null, "", ${JSON.stringify(CHAT)})`);
  await sleep(300);
  assert.equal(await hasConnect(), false, "leaving Creators drops the button");
  await step("load the Creators page", wc, () => wc.loadURL(`${base}/creators`));
  assert.equal(await hasConnect(), true, "a fresh Creators load shows the button");
  await wc.loadURL(`${base}${CHAT}`);

  stage = "a failed load drops its cause";
  shell.reloadCauses.note(wc.id, "desktop_reconnect");
  const failed = once(wc, "did-fail-load");
  await wc.loadURL("http://127.0.0.1:1/").catch(() => {});
  await failed;
  rows.push(await step("next load after a failed one", wc, () => wc.loadURL(`${base}${CHAT}`)));

  rows.push(await step("the page's own cause beats a pending shell cause", wc, async () => {
    shell.reloadCauses.note(wc.id, "desktop_reload");
    await wc.executeJavaScript(`sessionStorage.setItem("${KEY}", "stale_build@" + Date.now()); location.reload()`);
  }));

  stage = "opening Messages Pro";
  const created = once(wc, "did-create-window");
  await wc.executeJavaScript("void window.open('/messages-pro/acc/1', 'messages-pro', 'width=900,height=650')", true);
  const [pop] = await created;
  if (pop.webContents.isLoading() || !pop.webContents.getURL()) await once(pop.webContents, "did-finish-load");
  rows.push(await step("notification opens another chat in Messages Pro", pop.webContents, () =>
    assert.equal(shell.openInMessagesPro("/messages-pro/acc/2"), true)));

  stage = "Clear Cache and Relaunch";
  const real = { relaunch: app.relaunch, exit: app.exit };
  let relaunch = null;
  const asked = new Promise((resolve) => {
    app.relaunch = (opts) => (relaunch = opts);
    app.exit = resolve;
  });
  menuItem("Clear Cache and Relaunch").click();
  await asked;
  Object.assign(app, real);
  assert.ok(relaunch && Array.isArray(relaunch.args), "relaunch got no args");
  rows.push(await relaunched(relaunch.args, "env", base));
  rows.push(await relaunched(relaunch.args, "settings", base));

  console.table(rows.map(({ draft: d, ...r }) => ({ ...r, draft: d === draft ? "back" : d })));
  const by = Object.fromEntries(rows.map((r) => [r.step, r]));
  assert.deepEqual(rows.map((r) => r.cause), [
    null, "desktop_crash", "desktop_unresponsive", "desktop_reload", "desktop_reconnect", "desktop_capture", null,
    null, "stale_build", "desktop_open_chat", "desktop_relaunch", "desktop_relaunch",
  ]);
  for (const r of rows.slice(0, 9)) assert.equal(r.path, CHAT, `${r.step}: chat kept`);
  for (const r of rows.slice(1, 9)) assert.equal(r.draft, draft, `${r.step}: draft kept`);
  assert.equal(by["notification opens another chat in Messages Pro"].path, "/messages-pro/acc/2");
  for (const r of rows.slice(10)) {
    assert.equal(r.path, CHAT, `${r.step}: chat reopened`);
    assert.equal(r.draft, null, `${r.step}: tab storage does not outlive the process`);
  }
  if (out) writeFileSync(out, JSON.stringify({ electron: process.versions.electron, rows }, null, 2));
  server.close();
  console.log("reload-cause-proof: OK");
}

(CHILD ? child() : verify())
  .then(() => {
    clearTimeout(timeout);
    for (const w of BrowserWindow.getAllWindows()) w.destroy();
    setTimeout(() => app.exit(0), 200);
  })
  .catch((err) => {
    console.error(`reload-cause-proof failed while ${stage}:`, err);
    app.exit(1);
  });
