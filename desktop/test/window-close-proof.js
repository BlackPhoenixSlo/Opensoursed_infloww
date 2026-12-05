"use strict";

const assert = require("node:assert/strict");
const { once } = require("node:events");
const { writeFileSync } = require("node:fs");
const http = require("node:http");
const { app, BrowserWindow } = require("electron");

assert.equal(process.platform, "darwin");
assert.ok(app.commandLine.hasSwitch("user-data-dir"), "Pass a fresh --user-data-dir");
const screenshot = app.commandLine.getSwitchValue("proof-screenshot");
const server = http.createServer((req, res) => {
  res.setHeader("Content-Type", "text/html");
  res.end(req.url === "/messages-pro"
    ? '<title>Messages Pro</title><textarea aria-label="Draft">Unsent draft</textarea>'
    : '<title>Inflowwww</title><button onclick="window.open(\'/messages-pro\', \'messages-pro\', \'width=900,height=650\')">Open Messages Pro</button>');
});

let stage = "starting the app";
const timeout = setTimeout(() => {
  console.error(`Timed out while ${stage}`);
  process.exit(1);
}, 20000);

async function verify() {
  await once(server.listen(0, "127.0.0.1"), "listening");
  process.env.OPENINFLOWW_URL = `http://127.0.0.1:${server.address().port}`;
  const mainCreated = once(app, "browser-window-created");
  require("../main");
  const [, main] = await mainCreated;
  stage = "waiting for main to show";
  if (!main.isVisible()) await once(main, "show");
  stage = "opening Messages Pro";
  const childCreated = once(main.webContents, "did-create-window");
  await main.webContents.executeJavaScript("document.querySelector('button').click()", true);
  const [child] = await childCreated;
  stage = "loading Messages Pro";
  if (new URL(child.webContents.getURL() || "about:blank").pathname !== "/messages-pro") {
    await once(child.webContents, "did-finish-load");
  }

  stage = "vetoing the non-macOS close path";
  await main.webContents.executeJavaScript("void (window.onbeforeunload = () => false)", true);
  const vetoed = once(main.webContents, "will-prevent-unload");
  const platform = Object.getOwnPropertyDescriptor(process, "platform");
  Object.defineProperty(process, "platform", { ...platform, value: "linux" });
  try {
    main.close();
  } finally {
    Object.defineProperty(process, "platform", platform);
  }
  await vetoed;
  await main.webContents.executeJavaScript("window.onbeforeunload = null");
  assert.equal(main.isDestroyed(), false);
  assert.equal(child.isDestroyed(), false, "A vetoed close must leave Messages Pro open");

  stage = "closing main";
  const mainHidden = once(main, "hide");
  const childClosed = once(child, "closed");
  main.close();
  await mainHidden;
  assert.equal(main.isDestroyed(), false);
  assert.equal(main.isVisible(), false);
  assert.equal(child.isDestroyed(), false);
  assert.equal(child.isVisible(), true);
  const draft = await Promise.race([
    child.webContents.executeJavaScript("document.querySelector('textarea').value"),
    childClosed.then(() => null),
  ]);
  assert.equal(draft, "Unsent draft", "Messages Pro must keep its draft after main hides");
  if (screenshot) writeFileSync(screenshot, (await child.webContents.capturePage()).toPNG());

  app.once("will-quit", () => {
    assert.equal(child.isDestroyed(), true);
    assert.equal(main.isDestroyed(), true);
    console.log("Main hid, Messages Pro kept its draft, and quit closed both windows");
    clearTimeout(timeout);
    process.exit(0);
  });
  stage = "quitting";
  app.quit();
}

verify().catch((error) => {
  console.error(error);
  process.exit(1);
});
