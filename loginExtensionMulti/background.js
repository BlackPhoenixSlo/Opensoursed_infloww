// Never hit /logout: server-side sessions stay alive for reuse.
const OF_COOKIE_DOMAIN = "onlyfans.com";
const OF_BASE_URL = "https://onlyfans.com/";

function cookieUrl(c) {
  const proto = c.secure ? "https" : "http";
  const host = c.domain.startsWith(".") ? c.domain.slice(1) : c.domain;
  return `${proto}://${host}${c.path}`;
}

async function getOfCookies() {
  return await chrome.cookies.getAll({ domain: OF_COOKIE_DOMAIN });
}

// auth_id + sess are the session; fp/__cf_bm/lang survive a sign-out, so a non-empty jar is not a login.
const OF_REQUIRED_COOKIES = ["auth_id", "sess"];

function hasOfSession(cookies) {
  return OF_REQUIRED_COOKIES.every((n) => cookies.some((c) => c.name === n && c.value));
}

function ofOwner(cookies) {
  return hasOfSession(cookies) ? cookies.find((c) => c.name === "auth_id" && c.value).value : null;
}

async function readOfLogin() {
  const cookies = await getOfCookies();
  const id = ofOwner(cookies);
  return id && { id, session: { cookies } };
}

const LOGIN_CHANGED = "the login in this browser changed, so it was left alone";

async function clearOfCookies(allowed) {
  const cookies = await getOfCookies();
  const owner = ofOwner(cookies);
  if (owner && !allowed.includes(owner)) throw new Error(LOGIN_CHANGED);
  await Promise.all(
    cookies.map((c) =>
      chrome.cookies
        .remove({ url: cookieUrl(c), name: c.name, storeId: c.storeId })
        .catch(() => null)
    )
  );
  // Individual remove() failures are swallowed, so judge by what is left, and only by the session cookies.
  if (hasOfSession(await getOfCookies())) {
    throw new Error("the OnlyFans session cookies could not be cleared");
  }
}

async function restoreOfCookies(cookies) {
  for (const c of cookies || []) {
    try {
      const set = {
        url: cookieUrl(c),
        name: c.name,
        value: c.value,
        path: c.path,
        secure: c.secure,
        httpOnly: c.httpOnly,
        sameSite: c.sameSite || "unspecified",
        storeId: c.storeId,
      };
      // hostOnly cookies must not carry a `domain` field on set()
      if (!c.hostOnly && c.domain) set.domain = c.domain;
      if (!c.session && c.expirationDate) set.expirationDate = c.expirationDate;
      await chrome.cookies.set(set);
    } catch (e) {
      console.warn("[Chatterly] cookie restore failed", c.name, e);
    }
  }
}


const FANSLY_BASE_URL = "https://fansly.com/";
const FANSLY_SESSION_KEY = "session_active_session";
const FANSLY_DEVICE_KEY = "device_device_id";

// A frozen page can run this long after the worker gave up: check time and owner in the same step as the change.
function _fanslyStorageOp(op, sessionKey, deviceKey, deadline, allowed, blobJson, deviceRaw) {
  try {
    const blob = localStorage.getItem(sessionKey);
    let owner = null;
    try {
      // JSON.parse rounds 18-19 digit snowflake ids; pre-quote 16+ digit values so they stay exact strings.
      const login = JSON.parse(blob.replace(/:(\s*)(-?\d{16,})(\s*[,}\]])/g, ':$1"$2"$3'));
      const id = login.token && (login.accountId || login.account_id);
      if (id) owner = String(id);
    } catch (_) {}
    if (op === "read") return { ok: true, owner, blob, device: localStorage.getItem(deviceKey) };
    if (Date.now() > deadline) return { ok: false, error: "the Fansly tab answered too late, so nothing was changed" };
    if (owner && !allowed.includes(owner)) return { ok: false, changed: true };
    if (op === "clear") {
      localStorage.removeItem(sessionKey);
      return { ok: true };
    }
    if (op === "write") {
      localStorage.setItem(sessionKey, blobJson);
      if (deviceRaw != null) localStorage.setItem(deviceKey, deviceRaw);
      return { ok: true };
    }
    return { ok: false, error: "unknown op " + op };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
}

// Chrome never answers for a frozen tab, and an unanswered read would hold up every later account action.
const PAGE_ANSWER_MS = 5000;
const PAGE_CHANGE_MS = PAGE_ANSWER_MS - 1000;

async function fanslyStorage(op, { allowed = [], blobJson = null, deviceRaw = null } = {}) {
  const tab = await ensureTab(PLATFORMS.fansly);
  let timer;
  const [res] = await Promise.race([
    chrome.scripting.executeScript({
      target: { tabId: tab.id },
      world: "MAIN",
      injectImmediately: true,
      func: _fanslyStorageOp,
      args: [op, FANSLY_SESSION_KEY, FANSLY_DEVICE_KEY, Date.now() + PAGE_CHANGE_MS, allowed, blobJson, deviceRaw],
    }),
    new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error("the Fansly tab did not answer. Reload it, then try again")), PAGE_ANSWER_MS);
    }),
  ]).finally(() => clearTimeout(timer));
  const out = res && res.result;
  if (out && out.changed) throw new Error(LOGIN_CHANGED);
  if (!out || !out.ok) throw new Error((out && out.error) || "fansly storage op failed");
  return out;
}

async function readFanslyLogin() {
  const { owner, blob, device } = await fanslyStorage("read");
  return owner && { id: owner, session: { blobJson: blob, deviceRaw: device } };
}


const PLATFORMS = {
  onlyfans: {
    store: "accounts",
    captureKey: "lastCapture",
    baseUrl: OF_BASE_URL,
    tabMatch: "https://onlyfans.com/*",
    idOf: (cap) => cap && cap.headers && cap.headers["user-id"],
    readLogin: readOfLogin,
    ownerOf: (session) => ofOwner(session.cookies),
    clearSession: clearOfCookies,
    writeSession: (material) => restoreOfCookies(material.cookies),
  },
  fansly: {
    store: "fanslyAccounts",
    captureKey: "lastFanslyCapture",
    baseUrl: FANSLY_BASE_URL,
    tabMatch: "https://fansly.com/*",
    idOf: (cap) => cap && cap.accountId,
    readLogin: readFanslyLogin,
    clearSession: (allowed) => fanslyStorage("clear", { allowed }),
    writeSession: (material, allowed) => fanslyStorage("write", { ...material, allowed }),
  },
};

async function readSession(p, id) {
  const live = await p.readLogin();
  return live && live.id === String(id) ? live.session : null;
}

async function ofCookiesFor(id) {
  const live = await readOfLogin();
  if (!live) throw new Error("Not signed in to OnlyFans. Sign in, then copy");
  if (live.id !== String(id)) throw new Error("This tab's login changed. Reload OnlyFans, then copy");
  return live.session.cookies;
}

// One at a time: each job reads a whole map, changes it and writes it back. A queued job must not enqueue and wait.
let accountQueue = Promise.resolve();
function enqueue(job) {
  const run = accountQueue.then(job);
  accountQueue = run.catch(() => {});
  return run;
}


function labelFrom(capture) {
  if (!capture) return null;
  if (capture.username) return "@" + String(capture.username).replace(/^@+/, "");
  if (capture.displayName) return String(capture.displayName);
  return null;
}

async function platformTabs(p) {
  return await chrome.tabs.query({ url: p.tabMatch });
}

async function ensureTab(p) {
  const tabs = await platformTabs(p);
  if (tabs.length) return tabs.find((t) => !t.discarded && !t.frozen) || tabs[0];
  const tab = await chrome.tabs.create({ url: p.baseUrl, active: false });
  await new Promise((resolve) => {
    const done = (id, info) => {
      if (id === tab.id && info.status === "complete") {
        chrome.tabs.onUpdated.removeListener(done);
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(done);
    setTimeout(() => { chrome.tabs.onUpdated.removeListener(done); resolve(); }, 8000);
  });
  return tab;
}

async function focusOrOpenTab(p) {
  const tabs = await platformTabs(p);
  if (!tabs.length) return await chrome.tabs.create({ url: p.baseUrl });
  await chrome.tabs.update(tabs[0].id, { active: true });
  await chrome.windows.update(tabs[0].windowId, { focused: true });
  return tabs[0];
}

async function reloadTabs(p) {
  const tabs = await platformTabs(p);
  const done = await Promise.allSettled(
    tabs.length ? tabs.map((t) => chrome.tabs.reload(t.id)) : [chrome.tabs.create({ url: p.baseUrl })]
  );
  const reloaded = done.some((r) => r.status === "fulfilled");
  if (tabs.length && reloaded) await focusOrOpenTab(p).catch(() => null);
  return reloaded;
}


async function dropCapture(p, accountId) {
  const { [p.captureKey]: capture } = await chrome.storage.local.get([p.captureKey]);
  if (String(p.idOf(capture)) === String(accountId)) await chrome.storage.local.remove([p.captureKey]);
}


async function snapshotAccount(p, { explicit = false } = {}) {
  const state = await chrome.storage.local.get([p.captureKey, p.store, "forgotten"]);
  const capture = state[p.captureKey];
  const accounts = state[p.store] || {};
  const accountId = p.idOf(capture);
  if (!accountId) return null;
  const id = String(accountId);
  // An older build filed rows under the literal "undefined"; never create or resurrect one.
  if (id === "undefined" || id === "null") return null;

  const forgotten = state.forgotten || {};
  const isForgotten = id in (forgotten[p.store] || {});
  if (isForgotten && !explicit) return null;

  const prev = accounts[id] || {};
  const material = await readSession(p, id);
  if (!material) return null;

  accounts[id] = {
    accountId: id,
    label: labelFrom(capture) || prev.label || null,
    capture: capture || prev.capture || null,
    session: material,
    savedAt: new Date().toISOString(),
  };
  if (isForgotten) delete forgotten[p.store][id];
  await chrome.storage.local.set({ [p.store]: accounts, ...(isForgotten ? { forgotten } : {}) });
  return id;
}

async function saveAndClear(p) {
  const savedAs = await snapshotAccount(p, { explicit: true });
  // Refuse before touching the session: a null snapshot saves nothing and the wipe cannot be undone.
  if (!savedAs) {
    return {
      ok: false,
      savedAs: null,
      error:
        "nothing to save — you are not signed in to this site, or the " +
        "extension has not seen this login yet. Sign in, let the page load " +
        "once, then try again.",
    };
  }
  try {
    // The row is committed from here: a throw returns a partial envelope (saved, not fully cleared), not a clean failure.
    await p.clearSession([savedAs]);
    await dropCapture(p, savedAs);
    return { ok: true, savedAs, reloaded: await reloadTabs(p) };
  } catch (e) {
    return {
      ok: false,
      savedAs,
      error:
        "Saved " + savedAs + ", but couldn't finish clearing this browser: " +
        String(e?.message || e),
    };
  }
}

async function switchAccount(p, targetId) {
  const { [p.captureKey]: capture } = await chrome.storage.local.get([p.captureKey]);
  const live = await p.readLogin();
  if (live) await snapshotAccount(p);

  const accounts = (await chrome.storage.local.get([p.store]))[p.store] || {};
  const target = accounts[targetId];
  if (!target) throw new Error("account not found: " + targetId);
  if (!target.session) throw new Error("no stored session for " + targetId);
  if (live && live.id !== targetId && !accounts[live.id]?.session && !(await getTombstones(p))[live.id]) {
    throw new Error("the current login is not saved yet. Reload the site, then try again. If it shows the login page, sign in there first");
  }

  const signInAgain = "the saved login for " + targetId + " could not be put back. Sign in to it again";
  const owner = p.ownerOf?.(target.session);
  if (owner && owner !== targetId) throw new Error(signInAgain);

  const allowed = live ? [live.id] : [];
  await p.clearSession(allowed);
  await dropCapture(p, p.idOf(capture));
  await p.writeSession(target.session, allowed);
  if (!(await readSession(p, targetId))) {
    await p.clearSession([targetId]);
    await reloadTabs(p);
    throw new Error(signInAgain);
  }
  if (target.capture) await chrome.storage.local.set({ [p.captureKey]: target.capture });
  await clearTombstone(p, targetId);
  return { switchedTo: targetId, reloaded: await reloadTabs(p) };
}

async function forgetAccount(p, accountId) {
  // Tombstone first, and it must outlive the live tab: the tab keeps publishing and would refile the row seconds later.
  await tombstone(p, accountId);

  const { [p.store]: accounts = {} } = await chrome.storage.local.get([p.store]);
  delete accounts[accountId];
  for (const k of Object.keys(accounts)) {
    if (k === "undefined" || k === "null" || !accounts[k]) delete accounts[k];
  }
  await chrome.storage.local.set({ [p.store]: accounts });
  await dropCapture(p, accountId);
}


async function getTombstones(p) {
  const { forgotten = {} } = await chrome.storage.local.get(["forgotten"]);
  return forgotten[p.store] || {};
}

async function tombstone(p, accountId) {
  const { forgotten = {} } = await chrome.storage.local.get(["forgotten"]);
  const forPlatform = forgotten[p.store] || {};
  forPlatform[String(accountId)] = new Date().toISOString();
  forgotten[p.store] = forPlatform;
  await chrome.storage.local.set({ forgotten });
}

async function clearTombstone(p, accountId) {
  const { forgotten = {} } = await chrome.storage.local.get(["forgotten"]);
  const forPlatform = forgotten[p.store];
  if (!forPlatform || !(String(accountId) in forPlatform)) return;
  delete forPlatform[String(accountId)];
  forgotten[p.store] = forPlatform;
  await chrome.storage.local.set({ forgotten });
}

async function listAccounts(p) {
  const { [p.captureKey]: capture, [p.store]: accounts = {} } = await chrome.storage.local.get([p.captureKey, p.store]);
  const id = p.idOf(capture);
  return { accounts, activeId: id && accounts[id] ? String(id) : null };
}


const ACTIONS = {
  list:    (p) => listAccounts(p),
  save:    (p) => saveAndClear(p),
  switch:  (p, id) => switchAccount(p, id),
  forget:  (p, id) => forgetAccount(p, id).then(() => ({})),
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !sender.url?.startsWith("chrome-extension://")) return;

  if (msg.type === "getCookies") {
    ofCookiesFor(msg.userId)
      .then((cookies) => sendResponse({ cookies }))
      .catch((err) => sendResponse({ cookies: [], error: String(err?.message || err) }));
    return true;
  }

  if (msg.type === "resetCapture") {
    const p = PLATFORMS[msg.platform] || PLATFORMS.onlyfans;
    chrome.storage.local
      .remove([p.captureKey])
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }

  if (msg.type === "enablePrivacy") {
    enablePrivacy()
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }

  if (msg.type === "account") {
    (async () => {
      try {
        const p = PLATFORMS[msg.platform];
        if (!p) throw new Error("unknown platform: " + msg.platform);
        const run = ACTIONS[msg.action];
        if (!run) throw new Error("unknown action: " + msg.action);
        const accountId = msg.accountId ? String(msg.accountId) : null;
        if ((msg.action === "switch" || msg.action === "forget") && !accountId) {
          throw new Error("missing accountId");
        }
        const job = () => run(p, accountId);
        // Spread after ok:true so an action returning its own ok (saveAndClear, three outcomes) wins.
        sendResponse({ ok: true, ...(await (msg.action === "list" ? job() : enqueue(job))) });
      } catch (e) {
        sendResponse({ ok: false, error: String(e?.message || e) });
      }
    })();
    return true;
  }

  sendResponse({ ok: false, error: "unknown message type: " + String(msg.type) });
  return true;
});


for (const p of Object.values(PLATFORMS)) {
  let waiting = false;
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local" || waiting || !p.idOf(changes[p.captureKey]?.newValue)) return;
    waiting = true;
    enqueue(async () => {
      waiting = false;
      const { [p.captureKey]: capture, [p.store]: accounts = {} } = await chrome.storage.local.get([p.captureKey, p.store]);
      const accountId = p.idOf(capture);
      if (!accountId) return;
      const id = String(accountId);
      // Forgotten while still signed in: the tab keeps publishing; skip until the user saves it again.
      if ((await getTombstones(p))[id]) return;
      const prev = accounts[id];
      const gainsLabel = prev && !prev.label && !!labelFrom(capture);
      // Re-snapshot at most every 30 s per row, except a bare-id row that just gained its handle.
      const stale = !prev || Date.now() - new Date(prev.savedAt).getTime() > 30_000;
      if (!stale && !gainsLabel) return;
      await snapshotAccount(p);
    }).catch((e) => {
      console.warn("[Chatterly] reactive snapshot failed", p.store, e);
    });
  });
}

const PRIVACY_HOSTS = ["https://privacy.com.br/*", "https://*.privacy.com.br/*"];
const PRIVACY_SCRIPTS = [
  { id: "privacy-interceptor", js: ["privacy_interceptor.js"], world: "MAIN" },
  { id: "privacy-bridge", js: ["privacy_bridge.js"], world: "ISOLATED" },
];

async function registerPrivacy() {
  if (!(await chrome.permissions.contains({ origins: PRIVACY_HOSTS }))) return;
  const ids = PRIVACY_SCRIPTS.map((s) => s.id);
  if ((await chrome.scripting.getRegisteredContentScripts({ ids })).length) return;
  await chrome.scripting.registerContentScripts(
    PRIVACY_SCRIPTS.map((s) => ({ ...s, matches: PRIVACY_HOSTS, runAt: "document_start" }))
  );
  for (const tab of await chrome.tabs.query({ url: PRIVACY_HOSTS })) {
    for (const { js, world } of PRIVACY_SCRIPTS) {
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: js, world }).catch(() => {});
    }
  }
}

async function dropPrivacy() {
  if (await chrome.permissions.contains({ origins: PRIVACY_HOSTS })) return;
  const registered = await chrome.scripting.getRegisteredContentScripts({ ids: PRIVACY_SCRIPTS.map((s) => s.id) });
  if (registered.length) await chrome.scripting.unregisterContentScripts({ ids: registered.map((s) => s.id) });
  await chrome.storage.local.remove(["lastPrivacyCapture"]);
}

let privacyQueue = Promise.resolve();
function onPrivacyQueue(job) {
  privacyQueue = privacyQueue.catch(() => {}).then(job);
  return privacyQueue;
}
const enablePrivacy = () => onPrivacyQueue(registerPrivacy);
const disablePrivacy = () => onPrivacyQueue(dropPrivacy);

// The popup can close under Chrome's permission prompt, so the grant itself starts the capture.
chrome.permissions.onAdded.addListener(enablePrivacy);
chrome.runtime.onStartup.addListener(enablePrivacy);
chrome.permissions.onRemoved.addListener(disablePrivacy);
// A page opened before the access was taken away still runs our script and can store its login again.
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.lastPrivacyCapture?.newValue) disablePrivacy();
});

async function sweepJunkRows() {
  const patch = {};
  for (const p of Object.values(PLATFORMS)) {
    const accounts = (await chrome.storage.local.get([p.store]))[p.store];
    if (!accounts) continue;
    let dirty = false;
    for (const k of Object.keys(accounts)) {
      if (k === "undefined" || k === "null" || !accounts[k] || !accounts[k].accountId
          || accounts[k].accountId === "undefined" || accounts[k].accountId === "null") {
        delete accounts[k];
        dirty = true;
      }
    }
    if (dirty) patch[p.store] = accounts;
  }
  if (Object.keys(patch).length) await chrome.storage.local.set(patch);
}

const queueSweep = () => enqueue(sweepJunkRows).catch(() => {});

chrome.runtime.onInstalled.addListener(() => {
  console.log("[Chatterly] login capture extension installed");
  queueSweep();
  enablePrivacy();
});
chrome.runtime.onStartup.addListener(queueSweep);
queueSweep();
