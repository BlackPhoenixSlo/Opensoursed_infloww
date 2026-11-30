"use strict";

const urlEl = document.getElementById("url");
const tokenEl = document.getElementById("token");
const tokenHint = document.getElementById("tokenHint");
const skipEl = document.getElementById("skip");
const errEl = document.getElementById("err");
const saveBtn = document.getElementById("save");
const quitBtn = document.getElementById("quit");
const hwAccelEl = document.getElementById("hwAccel");
const secureDnsEl = document.getElementById("secureDns");
const restartBtn = document.getElementById("restart");

const advanced = () => ({ hwAccel: hwAccelEl.checked, secureDns: secureDnsEl.checked });

const params = new URLSearchParams(window.location.search);
const problem = [params.get("desc"), params.get("url")].filter(Boolean).join("  ·  ");
if (problem) {
  document.getElementById("problemDetail").textContent = problem;
  document.getElementById("problem").hidden = false;
  document.getElementById("intro").hidden = true;
}

function applyBrand({ brandName: name, askToken, settingsHint }) {
  const text = (id, t) => (document.getElementById(id).textContent = t);
  document.title = `${name} — Settings`;
  text("problemTitle", `${name} didn't load.`);
  text("heading", `Connect to ${name}`);
  text("reopenCaption", `Reopen it anytime from the ${name} menu → Settings… (⌘,)`);
  if (!settingsHint) {
    document.getElementById("reopenImg").hidden = true;
    urlEl.placeholder = "https://your-server";
  }
  if (askToken) return;
  document.getElementById("tokenBlock").hidden = true;
  text("problemFix", "Fix the URL, then Save & Open to retry.");
  text("intro", `Enter your ${name} server. ${name} then asks you to sign in with your own username and password.`);
}

async function hydrate() {
  try {
    const cfg = await window.fasttNative.getConfig();
    if (cfg) {
      applyBrand(cfg);
      urlEl.value = cfg.serverUrl || cfg.defaultServerUrl;
      hwAccelEl.checked = cfg.hwAccel !== false;
      secureDnsEl.checked = cfg.secureDns === true;
      skipEl.checked = !!cfg.skipStartupSettings;
      document.getElementById("reopenHint").hidden = !cfg.isMac;
      if (cfg.hasToken) {
        tokenEl.placeholder = "•••••••• (unchanged)";
        tokenHint.textContent = "A token is already saved. Leave blank to keep it, or paste a new one.";
      } else if (cfg.tokenUnreadable) {
        tokenHint.textContent = "Your saved token could not be decrypted on this computer. Paste it again.";
      }
    }
  } catch {
  }
  document.getElementById("card").hidden = false;
  urlEl.focus();
}

async function save() {
  errEl.textContent = "";
  saveBtn.disabled = true;
  try {
    const res = await window.fasttNative.saveConfig({
      serverUrl: urlEl.value,
      shareToken: tokenEl.value,
      ...advanced(),
      skipStartupSettings: skipEl.checked,
    });
    if (!res || !res.ok) {
      errEl.textContent = (res && res.error) || "Could not save settings.";
      saveBtn.disabled = false;
    }
  } catch (e) {
    errEl.textContent = "Unexpected error saving settings.";
    saveBtn.disabled = false;
  }
}

saveBtn.addEventListener("click", save);
quitBtn.addEventListener("click", () => window.fasttNative.quit());
restartBtn.addEventListener("click", () => window.fasttNative.restart(advanced()));
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter") save();
});

hydrate();
