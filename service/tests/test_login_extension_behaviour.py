#!/usr/bin/env python3
import shutil
import subprocess
from pathlib import Path

import _harness

EXT = Path(__file__).resolve().parents[2] / "loginExtensionMulti"
NODE = shutil.which("node")
assert NODE, "node is needed to run the extension's own code"

WORLD = r"""
const assert = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");
const DIR = process.argv[1];
const SPEED = 10;
const later = (fn, ms) => setTimeout(fn, ms / SPEED);
const tick = () => new Promise((r) => setImmediate(r));
const settle = async () => { for (let i = 0; i < 60; i++) await tick(); };
const T0 = Date.now();
class Clock extends Date {
  constructor(...a) { super(...(a.length ? a : [Clock.now()])); }
  static now() { return T0 + (Date.now() - T0) * SPEED; }
}
const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const event = () => {
  const fns = [];
  return { fns, addListener: (f) => fns.push(f), removeListener: (f) => fns.splice(fns.indexOf(f), 1),
    fire: (...a) => fns.slice().forEach((f) => f(...a)) };
};
const matches = (url, patterns) => [].concat(patterns).some((p) =>
  new RegExp("^" + p.replace(/[.?]/g, "\\$&").replace("*://", "https?://").replace("//*\\.", "//([^/]+\\.)?").replace(/\/\*$/, "/.*") + "$").test(url));

function world({ store = {}, jar = [], tabs = [], granted = [] } = {}) {
  const w = { store: clone(store), jar: clone(jar), tabs, granted: new Set(granted), page: {}, log: [], sent: [],
    failCookies: new Set(), registered: [], reads: [], onCookies: null, onScript: null, failReload: false };
  const changed = event(), message = event();
  const setStore = (patch) => {
    const changes = {};
    for (const [k, v] of Object.entries(patch)) {
      if (JSON.stringify(v) === JSON.stringify(w.store[k])) continue;
      changes[k] = { oldValue: clone(w.store[k]), newValue: clone(v) };
      if (v === undefined) delete w.store[k]; else w.store[k] = clone(v);
    }
    if (Object.keys(changes).length) setImmediate(() => changed.fire(changes, "local"));
  };
  w.permAdded = event(); w.permRemoved = event();
  w.chrome = {
    storage: { onChanged: changed, local: {
      get: async (keys) => { await tick(); return Object.fromEntries(keys.filter((k) => k in w.store).map((k) => [k, clone(w.store[k])])); },
      set: async (patch) => { await tick(); setStore(clone(patch)); },
      remove: async (keys) => { await tick(); setStore(Object.fromEntries(keys.map((k) => [k, undefined]))); },
    } },
    cookies: {
      getAll: async () => { const jar = clone(w.jar); if (w.onCookies) await w.onCookies(); await tick(); return jar; },
      remove: async ({ name }) => { w.jar = w.jar.filter((c) => c.name !== name); },
      set: async (c) => {
        if (w.failCookies.has(c.name)) throw new Error("refused " + c.name);
        w.jar.push({ ...clone(c), domain: c.domain || "onlyfans.com" });
      },
    },
    tabs: {
      onUpdated: event(),
      query: async ({ url }) => w.tabs.filter((t) => matches(t.url, url)),
      create: async ({ url }) => {
        const t = { id: 100 + w.tabs.length, url, windowId: 1 };
        w.tabs.push(t); w.log.push(["create", url]);
        setImmediate(() => w.chrome.tabs.onUpdated.fire(t.id, { status: "complete" }));
        return t;
      },
      update: async (id) => { w.log.push(["focus", id]); },
      reload: async (id) => { if (w.failReload) throw new Error("no reload"); w.log.push(["reload", id]); },
    },
    windows: { update: async () => {} },
    scripting: {
      executeScript: async ({ target, func, args, files }) => {
        if (files) { w.log.push(["inject", target.tabId, files[0]]); return [{}]; }
        w.reads.push(target.tabId);
        if (w.onScript) await w.onScript(target.tabId);
        const page = vm.createContext({ localStorage: w.local, sessionStorage: w.session, navigator: { userAgent: "UA", languages: ["en"] },
          fetch: w.fetch, AbortSignal, Date: Clock });
        return [{ result: clone(await vm.runInContext(`(${func})`, page)(...clone(args))) }];
      },
      getRegisteredContentScripts: async ({ ids }) => w.registered.filter((s) => ids.includes(s.id)),
      registerContentScripts: async (s) => { w.registered.push(...s); },
      unregisterContentScripts: async ({ ids }) => { w.registered = w.registered.filter((s) => !ids.includes(s.id)); },
    },
    permissions: {
      onAdded: w.permAdded, onRemoved: w.permRemoved,
      contains: async ({ origins }) => origins.every((o) => w.granted.has(o)),
      request: async ({ origins }) => { origins.forEach((o) => w.granted.add(o)); return true; },
    },
    runtime: {
      onMessage: message, onInstalled: event(), onStartup: event(), lastError: null,
      sendMessage: (msg, cb) => { w.sent.push(msg); message.fns.forEach((f) => f(msg, { url: "chrome-extension://x/popup.html" }, (r) => cb && cb(clone(r)))); },
    },
  };
  const storageOf = (o) => Object.defineProperties(o, {
    getItem: { value: (k) => (k in o ? o[k] : null) },
    setItem: { value: (k, v) => { o[k] = String(v); } },
    removeItem: { value: (k) => { delete o[k]; } },
  });
  w.local = storageOf(w.page);
  w.session = storageOf({ sess_key: "sv" });
  w.fetches = [];
  w.probe = "{}";
  w.fetch = async (url, init) => { w.fetches.push([url, init]); return { ok: true, text: async () => w.probe }; };
  w.base = () => ({
    chrome: w.chrome, console: { log() {}, warn() {} }, setTimeout: later, clearTimeout, URL, atob, Date: Clock,
    location: { origin: "https://site" },
  });
  w.load = (ctx, ...files) => vm.runInContext(files.map((f) => fs.readFileSync(`${DIR}/${f}`, "utf8")).join("\n"), ctx);
  w.load(vm.createContext(w.base()), "background.js");
  w.ask = (msg, sender = { url: "chrome-extension://x/popup.html" }) => new Promise((res, rej) => {
    later(() => rej(new Error("no answer to " + JSON.stringify(msg))), 60000);
    message.fns.forEach((f) => f(msg, sender, res));
  });
  w.account = (action, platform, accountId) => w.ask({ type: "account", action, platform, accountId });
  w.put = async (patch) => { setStore(clone(patch)); await settle(); };
  w.bridge = (file) => {
    const ctx = w.base();
    const got = event();
    Object.assign(ctx, { addEventListener: (_, f) => got.addListener(f) });
    ctx.window = ctx;
    vm.createContext(ctx);
    w.load(ctx, file);
    return async (data) => { got.fire({ source: vm.runInContext("window", ctx), data }); await settle(); };
  };
  w.popup = async () => {
    const ui = { clip: [], toasts: [], clipboardWorks: true, execWorks: true, leftovers: 0 };
    const make = () => {
      const on = {};
      const classes = new Set();
      return { style: {}, dataset: {}, disabled: false, kids: [], value: "", get innerHTML() { return this.html || ""; }, set innerHTML(v) { this.html = v; this.kids = []; },
        classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
        addEventListener: (t, f) => { on[t] = f; },
        click: async (btn) => { await on.click({ target: { closest: () => btn } }); await settle(); },
        appendChild(k) { this.kids.push(k); ui.leftovers += 1; }, removeChild() { ui.leftovers -= 1; },
        remove() { ui.leftovers -= 1; }, select() {}, querySelectorAll: () => [] };
    };
    const els = {};
    ui.$ = (id) => (els[id] ||= make());
    const toast = ui.$("toast");
    Object.defineProperty(toast, "textContent", { get: () => ui.toasts.at(-1) || "", set: (v) => ui.toasts.push(v) });
    ui.toast = () => toast.textContent;
    const ctx = Object.assign(w.base(), {
      document: { getElementById: ui.$, createElement: make, body: make(),
        execCommand: () => { if (ui.execWorks === "throws") throw new Error("x"); return ui.execWorks; } },
      navigator: { userAgent: "UA", languages: ["en"], clipboard: { writeText: async (t) => {
        if (!ui.clipboardWorks) throw new Error("denied");
        ui.clip.push(t);
      } } },
    });
    w.load(vm.createContext(ctx), "platforms.js", "popup.js");
    await settle();
    ui.leftovers = 0;
    return ui;
  };
  return w;
}

const cookie = (name, value, extra = {}) =>
  ({ name, value, domain: ".onlyfans.com", path: "/", secure: true, httpOnly: true, sameSite: "lax", hostOnly: false, session: true, storeId: "0", ...extra });
const login = (id) => [cookie("auth_id", id), cookie("sess", "sess-" + id), cookie("fp", "fp-" + id)];
const ofCap = (id, rev = "r1") => ({ headers: { "user-id": id, "x-bc": "bc", "x-of-rev": rev, sign: "s", time: "1" }, rules: {}, capturedAt: "2026-01-01T00:00:00Z" });
const fanslyCap = (id) => ({ platform: "fansly", token: "tok-" + id, id: "sid-" + id, accountId: id, device_id: "dev", user_agent: "UA" });
const blob = (id) => JSON.stringify({ token: "tok-" + id, id: "sid-" + id, accountId: id });
const old = "2025-01-01T00:00:00.000Z";
const row = (id, capture, session) => ({ accountId: id, label: null, capture, session, savedAt: old });
const ofRow = (id) => row(id, ofCap(id), { cookies: login(id) });
const fanslyRow = (id) => row(id, fanslyCap(id), { blobJson: blob(id), deviceRaw: '"dev"' });
const OF_TAB = () => ({ id: 1, url: "https://onlyfans.com/", windowId: 1 });
const FANSLY_TAB = () => ({ id: 2, url: "https://fansly.com/", windowId: 1 });
const KEY = "session_active_session";
const jarOf = (w) => w.jar.map((c) => c.value).sort();
const PRIVACY = ["https://privacy.com.br/*", "https://*.privacy.com.br/*"];
"""


def _js(body: str) -> None:
    code = "process.exitCode = 1;\n" + WORLD + "\n(async () => {\n" + body + "\n})().then(() => process.exit(0), (e) => { console.error(e); process.exit(1); });"
    r = subprocess.run([NODE, "-e", code, str(EXT)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:] or "the case never finished"


def case_a_case_that_hangs_fails():
    try:
        _js("await new Promise(() => {});")
    except AssertionError:
        return
    raise AssertionError("a hung case passed")


def case_onlyfans_headers_of_a_with_cookies_of_b_are_never_saved_nor_copied():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A") } }, jar: login("B"), tabs: [OF_TAB()] });
    await w.put({ lastCapture: ofCap("A") });
    assert.deepEqual(w.store.accounts, { A: ofRow("A") });
    const saved = await w.account("save", "onlyfans");
    assert.equal(saved.ok, false);
    assert.deepEqual(w.store.accounts, { A: ofRow("A") });
    assert.deepEqual(jarOf(w), jarOf({ jar: login("B") }));
    const ui = await w.popup();
    await ui.$("copy-btn").click();
    assert.deepEqual(ui.clip, []);
    assert.equal(ui.toast(), "This tab's login changed. Reload OnlyFans, then copy");
    await w.put({ lastCapture: ofCap("B") });
    await ui.$("copy-btn").click();
    assert.match(ui.clip[0], /user-id: B'[^]*auth_id=B; sess=sess-B/);
    """)


def case_signed_out_onlyfans_copies_nothing():
    _js(r"""
    const w = world({ store: { lastCapture: ofCap("A") }, jar: [cookie("fp", "x"), cookie("auth_id", ""), cookie("sess", "s")] });
    const ui = await w.popup();
    await ui.$("copy-btn").click();
    assert.deepEqual(ui.clip, []);
    assert.match(ui.toast(), /Not signed in/);
    """)


def case_fansly_copy_needs_the_live_login_of_the_capture():
    _js(r"""
    const w = world({ store: { lastFanslyCapture: fanslyCap("A") }, tabs: [FANSLY_TAB()] });
    const ui = await w.popup();
    for (const [live, want] of [[null, /^Not signed in to Fansly/], [blob("B"), /^This tab's login changed. Reload Fansly/]]) {
      if (live) w.page[KEY] = live;
      await ui.$("fansly-copy-btn").click();
      assert.deepEqual(ui.clip, []);
      assert.match(ui.toast(), want);
    }
    w.page[KEY] = blob("A");
    await ui.$("fansly-copy-btn").click();
    assert.equal(JSON.parse(ui.clip[0]).token, "tok-A");
    assert.equal(w.page[KEY], blob("A"));
    """)


def case_fansly_save_needs_the_live_login_and_clears_nothing_without_it():
    _js(r"""
    for (const live of [null, blob("B"), "{broken tok-B"]) {
      const w = world({ store: { lastFanslyCapture: fanslyCap("A") }, tabs: [FANSLY_TAB()] });
      if (live) w.page[KEY] = live;
      const r = await w.account("save", "fansly");
      assert.equal(r.ok, false);
      assert.equal(r.error.includes("tok-"), false);
      assert.equal(w.store.fanslyAccounts, undefined);
      assert.equal(w.page[KEY], live || undefined);
      assert.deepEqual(w.store.lastFanslyCapture, fanslyCap("A"));
    }
    const w = world({ store: { lastFanslyCapture: fanslyCap("A") }, tabs: [FANSLY_TAB()] });
    w.page[KEY] = blob("A");
    assert.equal((await w.account("save", "fansly")).savedAs, "A");
    assert.equal(w.store.fanslyAccounts.A.session.blobJson, blob("A"));
    assert.equal(w.page[KEY], undefined);
    """)


def case_switch_refuses_while_the_live_login_is_not_saved():
    _js(r"""
    const of = world({ store: { accounts: { B: ofRow("B") }, lastCapture: ofCap("B") }, jar: login("A"), tabs: [OF_TAB()] });
    const r = await of.account("switch", "onlyfans", "B");
    assert.match(r.error, /not saved yet.*login page, sign in there first/);
    assert.deepEqual(jarOf(of), jarOf({ jar: login("A") }));
    await of.put({ lastCapture: ofCap("A") });
    assert.equal((await of.account("switch", "onlyfans", "B")).ok, true);
    assert.deepEqual(jarOf(of), jarOf({ jar: login("B") }));
    assert.equal(of.store.accounts.A.session.cookies.length, 3);

    const f = world({ store: { fanslyAccounts: { B: fanslyRow("B") } }, tabs: [FANSLY_TAB()] });
    f.page[KEY] = blob("A");
    assert.match((await f.account("switch", "fansly", "B")).error, /not saved yet/);
    assert.equal(f.page[KEY], blob("A"));
    """)


def case_switch_works_signed_out_and_over_a_forgotten_login():
    _js(r"""
    const of = world({ store: { accounts: { B: ofRow("B") } }, jar: [cookie("fp", "x")], tabs: [OF_TAB()] });
    assert.equal((await of.account("switch", "onlyfans", "B")).switchedTo, "B");
    assert.equal((await of.account("list", "onlyfans")).activeId, "B");
    assert.deepEqual(of.store.lastCapture, ofCap("B"));

    const gone = world({ store: { accounts: { B: ofRow("B") }, forgotten: { accounts: { A: old } } }, jar: login("A"), tabs: [OF_TAB()] });
    assert.equal((await gone.account("switch", "onlyfans", "B")).ok, true);
    assert.deepEqual(Object.keys(gone.store.accounts), ["B"]);

    const f = world({ store: { fanslyAccounts: { B: fanslyRow("B") } } });
    assert.equal((await f.account("switch", "fansly", "B")).ok, true);
    assert.equal(f.page[KEY], blob("B"));
    """)


def case_switch_fails_when_the_session_cookies_do_not_come_back():
    _js(r"""
    const start = { store: { accounts: { A: ofRow("A"), B: ofRow("B") }, lastCapture: ofCap("A"), activeAccounts: { accounts: "A" } }, jar: login("A") };
    const w = world({ ...start, tabs: [OF_TAB()] });
    w.failCookies.add("sess");
    const r = await w.account("switch", "onlyfans", "B");
    assert.match(r.error, /could not be put back/);
    assert.deepEqual(w.jar, []);
    await settle();
    assert.equal(w.store.lastCapture, undefined);
    assert.equal((await w.account("list", "onlyfans")).activeId, null);
    w.failCookies.clear();
    assert.equal((await w.account("switch", "onlyfans", "A")).ok, true);

    const optional = world({ ...start, tabs: [OF_TAB()] });
    optional.failCookies.add("fp");
    assert.equal((await optional.account("switch", "onlyfans", "B")).ok, true);
    assert.equal((await optional.account("list", "onlyfans")).activeId, "B");
    """)


def case_a_row_holding_another_accounts_cookies_leaves_the_browser_alone():
    _js(r"""
    const mixed = { ...ofRow("A"), session: { cookies: login("B") } };
    const w = world({ store: { accounts: { A: mixed, L: ofRow("L") }, lastCapture: ofCap("L") }, jar: login("L"), tabs: [OF_TAB()] });
    assert.match((await w.account("switch", "onlyfans", "A")).error, /login for A could not be put back. Sign in to it again/);
    assert.deepEqual(w.jar.map((c) => c.value).sort(), login("L").map((c) => c.value).sort());
    assert.equal((await w.account("list", "onlyfans")).activeId, "L");
    """)


def case_a_forgotten_login_returns_only_by_an_explicit_save():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A") }, lastCapture: ofCap("A") }, jar: login("A"), tabs: [OF_TAB()] });
    await w.account("forget", "onlyfans", "A");
    await settle();
    assert.equal(w.store.lastCapture, undefined);
    await w.put({ lastCapture: ofCap("A") });
    assert.deepEqual(w.store.accounts, {});
    assert.equal((await w.account("save", "onlyfans")).savedAs, "A");
    assert.equal(w.store.accounts.A.accountId, "A");
    assert.deepEqual(w.store.forgotten.accounts, {});
    """)


def case_saving_b_keeps_a_forgotten_and_forgetting_a_keeps_the_capture_of_b():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A") }, lastCapture: ofCap("B") }, jar: login("B"), tabs: [OF_TAB()] });
    await w.account("forget", "onlyfans", "A");
    assert.equal(w.store.lastCapture.headers["user-id"], "B");
    assert.equal((await w.account("save", "onlyfans")).savedAs, "B");
    w.jar = login("A");
    await w.put({ lastCapture: ofCap("A") });
    assert.deepEqual(Object.keys(w.store.accounts), ["B"]);
    """)


def case_a_refused_save_leaves_the_login_forgotten():
    _js(r"""
    const w = world({ store: { forgotten: { accounts: { A: old } }, lastCapture: ofCap("A") }, jar: login("B") });
    assert.equal((await w.account("save", "onlyfans")).ok, false);
    assert.deepEqual(w.store.forgotten, { accounts: { A: old } });
    """)


def case_forget_during_a_snapshot_stays_forgotten():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A") } }, jar: login("A"), tabs: [OF_TAB()] });
    await settle();
    let release;
    const reading = new Promise((started) => {
      w.onCookies = () => { started(); return new Promise((r) => { release = r; }); };
    });
    w.put({ lastCapture: ofCap("A") });
    await reading;
    const forgotten = w.account("forget", "onlyfans", "A");
    await settle();
    w.onCookies = null;
    release();
    assert.equal((await forgotten).ok, true);
    await settle();
    assert.deepEqual(w.store.accounts, {});
    """)


def case_a_failed_or_stalled_snapshot_does_not_block_the_next_action():
    _js(r"""
    const w = world({ jar: login("A"), tabs: [OF_TAB(), FANSLY_TAB()] });
    await settle();
    w.onCookies = () => { w.onCookies = null; throw new Error("cookie store busy"); };
    await w.put({ lastCapture: ofCap("A") });
    assert.equal(w.store.accounts, undefined);
    assert.equal((await w.account("save", "onlyfans")).savedAs, "A");

    const ui = await w.popup();
    w.onScript = () => new Promise(() => {});
    w.page[KEY] = blob("F");
    await w.put({ lastFanslyCapture: fanslyCap("F") });
    await ui.$("fansly-add-account-btn").click();
    assert.match(ui.toast(), /Couldn't save: the Fansly tab did not answer/);
    assert.equal(w.sent.filter((m) => m.action === "save").length, 1);
    assert.equal(w.page[KEY], blob("F"));
    """)


def case_an_automatic_snapshot_creates_a_row():
    _js(r"""
    const w = world({ jar: login("A"), tabs: [OF_TAB(), FANSLY_TAB()] });
    await w.put({ lastCapture: ofCap("A") });
    assert.deepEqual(w.store.accounts.A.session.cookies.map((c) => c.value).sort(), jarOf(w));
    w.page[KEY] = blob("F");
    await w.put({ lastFanslyCapture: fanslyCap("F") });
    assert.equal(w.store.fanslyAccounts.F.session.blobJson, blob("F"));
    """)


def case_a_login_change_during_a_snapshot_gets_one_more_with_the_newest_login():
    _js(r"""
    const w = world({ tabs: [FANSLY_TAB()] });
    w.page[KEY] = blob("F");
    let answer;
    w.onScript = () => new Promise((r) => { answer = r; });
    await w.put({ lastFanslyCapture: fanslyCap("F") });
    await w.put({ lastFanslyCapture: { ...fanslyCap("F"), device_id: "dev2" } });
    await w.put({ lastFanslyCapture: fanslyCap("G") });
    w.onScript = () => { w.page[KEY] = blob("G"); };
    answer();
    await settle();
    assert.deepEqual(Object.keys(w.store.fanslyAccounts), ["F", "G"]);
    assert.equal(w.reads.length, 2);
    """)


def case_a_burst_of_logins_on_a_stalled_tab_does_not_hold_up_a_save():
    _js(r"""
    const w = world({ jar: login("A"), tabs: [OF_TAB(), { ...FANSLY_TAB(), frozen: true }], store: { lastCapture: ofCap("A") } });
    w.onScript = () => new Promise(() => {});
    for (let i = 0; i < 10; i++) await w.put({ lastFanslyCapture: { ...fanslyCap("F"), device_id: "dev" + i } });
    const popupGivesUp = new Promise((_, no) => later(() => no(new Error("the popup gave up")), 20000));
    const [of, fansly] = await Promise.race([popupGivesUp, Promise.all([w.account("save", "onlyfans"), w.account("save", "fansly")])]);
    assert.equal(of.savedAs, "A");
    assert.match(fansly.error, /the Fansly tab did not answer/);
    assert.deepEqual(w.reads, [2, 2, 2]);
    """)


def case_a_live_tab_is_used_before_a_frozen_or_discarded_one():
    _js(r"""
    for (const state of ["frozen", "discarded"]) {
      const w = world({ tabs: [{ ...FANSLY_TAB(), [state]: true }, { ...FANSLY_TAB(), id: 3 }], store: { lastFanslyCapture: fanslyCap("F") } });
      w.page[KEY] = blob("F");
      w.onScript = (tabId) => (tabId === 3 ? null : new Promise(() => {}));
      assert.equal((await w.account("save", "fansly")).savedAs, "F", state);
      assert.deepEqual([...new Set(w.reads)], [3]);
    }
    """)


def case_a_fansly_change_that_comes_too_late_does_nothing():
    _js(r"""
    for (const [action, stallAt, before] of [["save", 2, blob("A")], ["switch", 3, blob("A")], ["switch", 4, undefined]]) {
      const w = world({ tabs: [FANSLY_TAB()], store: { lastFanslyCapture: fanslyCap("A"), fanslyAccounts: { B: fanslyRow("B") } } });
      await settle();
      w.page[KEY] = blob("A");
      let wake;
      w.onScript = () => (w.reads.length === stallAt ? new Promise((r) => { wake = r; }) : null);
      assert.match((await w.account(action, "fansly", "B")).error, /did not answer/);
      wake();
      await settle();
      assert.equal(w.page[KEY], before, action);
    }
    """)


def case_a_login_that_arrives_during_a_save_or_switch_is_left_alone():
    _js(r"""
    for (const action of ["save", "switch"]) {
      const of = world({ jar: login("A"), tabs: [OF_TAB()], store: { lastCapture: ofCap("A"), accounts: { C: ofRow("C") } } });
      let reads = 0;
      of.onCookies = () => { if (++reads === (action === "save" ? 1 : 2)) { of.jar = login("B"); of.put({ lastCapture: ofCap("B") }); } };
      const r = await of.account(action, "onlyfans", "C");
      assert.match(r.error, /the login in this browser changed/);
      assert.deepEqual([r.ok, jarOf(of)], [false, jarOf({ jar: login("B") })]);
      assert.equal(of.store.accounts.A.accountId, "A");
      assert.equal(of.store.lastCapture.headers["user-id"], "B");

      for (const changeAt of action === "save" ? [2] : [3, 4]) {
        const f = world({ tabs: [FANSLY_TAB()], store: { lastFanslyCapture: fanslyCap("A"), fanslyAccounts: { C: fanslyRow("C") } } });
        await settle();
        f.page[KEY] = blob("A");
        f.onScript = () => { if (f.reads.length === changeAt) f.page[KEY] = blob("B"); };
        const s = await f.account(action, "fansly", "C");
        assert.match(s.error, /the login in this browser changed/);
        assert.deepEqual([s.ok, f.page[KEY]], [false, blob("B")]);
        assert.equal(f.store.fanslyAccounts.A.accountId, "A");
      }
    }
    """)


def case_fansly_logins_are_compared_by_their_full_account_id():
    _js(r"""
    const id = "123456789012345678";
    const raw = (n, extra = "") => `{"token":"t","accountId":${n}${extra}}`;
    for (const [next, ok] of [[raw(id, ',"seen":1'), true], [raw("123456789012345679"), false]]) {
      const w = world({ tabs: [FANSLY_TAB()], store: { lastFanslyCapture: fanslyCap(id) } });
      await settle();
      w.page[KEY] = raw(id);
      w.onScript = () => { if (w.reads.length === 2) w.page[KEY] = next; };
      const r = await w.account("save", "fansly");
      assert.deepEqual([r.ok, r.savedAs, w.page[KEY]], [ok, id, ok ? undefined : next]);
    }
    """)


def case_forgetting_a_keeps_a_capture_of_b_that_arrives_meanwhile():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A") }, lastCapture: ofCap("A") }, jar: login("B"), tabs: [OF_TAB()] });
    w.chrome.storage.onChanged.addListener((c) => { if (c.accounts && !c.accounts.newValue.A) w.put({ lastCapture: ofCap("B") }); });
    assert.equal((await w.account("forget", "onlyfans", "A")).ok, true);
    await settle();
    assert.equal(w.store.lastCapture?.headers["user-id"], "B");
    """)


def case_the_active_row_follows_the_site_and_every_row_can_be_used():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A"), B: ofRow("B") }, lastCapture: ofCap("B"), activeAccounts: { accounts: "A" } }, jar: login("B"), tabs: [OF_TAB()] });
    const ui = await w.popup();
    const list = ui.$("accounts-list");
    const lists = () => w.sent.filter((m) => m.action === "list" && m.platform === "onlyfans").length;
    const active = () => list.kids.filter((k) => k.innerHTML.includes("badge")).map((k) => k.innerHTML.match(/data-id="(.)"/)[1]);
    const usable = () => list.kids.filter((k) => k.innerHTML.includes('data-act="switch"')).length;
    assert.deepEqual([active(), usable()], [["B"], 2]);
    await w.put({ lastCapture: ofCap("A") });
    assert.deepEqual([active(), usable()], [["A"], 2]);
    const before = lists();
    await w.put({ lastCapture: { ...ofCap("A"), capturedAt: "later" } });
    assert.equal(lists(), before);

    w.jar = [];
    const use = { dataset: { act: "switch", id: "A", label: "A" } };
    await list.click(use);
    assert.match(ui.toast(), /Switched to A/);
    assert.deepEqual([jarOf(w), active(), use.disabled], [jarOf({ jar: login("A") }), ["A"], false]);
    """)


def case_a_reload_that_fails_is_reported():
    _js(r"""
    const w = world({ store: { accounts: { A: ofRow("A"), B: ofRow("B") }, lastCapture: ofCap("A") }, jar: login("A"), tabs: [OF_TAB()] });
    const ui = await w.popup();
    w.failReload = true;
    await ui.$("accounts-list").click({ dataset: { act: "switch", id: "B", label: "B" } });
    assert.match(ui.toast(), /^Switched to B\. Chrome could not reload OnlyFans/);
    await ui.$("add-account-btn").click();
    assert.match(ui.toast(), /^Saved B\. Chrome could not reload OnlyFans/);
    assert.deepEqual(w.log, []);
    w.failReload = false;
    await ui.$("accounts-list").click({ dataset: { act: "switch", id: "A", label: "A" } });
    assert.match(ui.toast(), /Switched to A — OnlyFans reloading/);
    """)


def case_a_failed_copy_says_so():
    _js(r"""
    const w = world({ store: { lastFanslyCapture: fanslyCap("A") }, tabs: [FANSLY_TAB()] });
    w.page[KEY] = blob("A");
    const ui = await w.popup();
    ui.clipboardWorks = false;
    for (const [works, want] of [[false, /Couldn't copy/], ["throws", /Couldn't copy/], [true, /copied/]]) {
      ui.execWorks = works;
      await ui.$("fansly-copy-btn").click();
      assert.match(ui.toast(), want);
      assert.equal(ui.leftovers, 0);
    }
    """)


def case_an_automatic_toast_does_not_hide_an_error():
    _js(r"""
    const w = world({ store: { lastFanslyCapture: fanslyCap("A") }, tabs: [FANSLY_TAB()] });
    w.page[KEY] = blob("A");
    const ui = await w.popup();
    ui.clipboardWorks = ui.execWorks = false;
    await ui.$("fansly-copy-btn").click();
    await w.put({ lastFanslyCapture: { ...fanslyCap("A"), capturedAt: "later" }, lastCapture: ofCap("A") });
    assert.match(ui.toast(), /Couldn't copy/);
    await new Promise((r) => later(r, 7000));
    await w.put({ lastCapture: ofCap("B") });
    assert.equal(ui.toast(), "New capture stored");
    """)


def case_revoked_privacy_access_clears_the_capture_and_a_new_grant_captures_open_tabs():
    _js(r"""
    const cap = { platform: "privacy", accountId: "7", token: "t" };
    const w = world({ granted: PRIVACY, tabs: [{ id: 3, url: "https://privacy.com.br/", windowId: 1 }] });
    w.permAdded.fire(); await settle();
    await w.put({ lastPrivacyCapture: cap });
    assert.deepEqual(w.store.lastPrivacyCapture, cap);
    assert.equal(w.registered.length, 2);
    w.granted.clear(); w.permRemoved.fire(); await settle();
    assert.equal(w.store.lastPrivacyCapture, undefined);
    assert.equal(w.registered.length, 0);
    await w.put({ lastPrivacyCapture: cap });
    assert.equal(w.store.lastPrivacyCapture, undefined);
    w.log.length = 0;
    PRIVACY.forEach((o) => w.granted.add(o)); w.permAdded.fire(); await settle();
    assert.equal(w.registered.length, 2);
    assert.equal(w.log.filter(([what]) => what === "inject").length, 2);
    """)


def case_log_in_reloads_an_open_tab_only_when_nothing_was_captured():
    _js(r"""
    for (const [btn, tab, patch] of [["login-btn", OF_TAB(), { lastCapture: ofCap("A") }], ["fansly-login-btn", FANSLY_TAB(), { lastFanslyCapture: fanslyCap("A") }]]) {
      const w = world({ tabs: [tab], jar: login("A") });
      const ui = await w.popup();
      await ui.$(btn).click();
      assert.deepEqual(w.log, [["reload", tab.id], ["focus", tab.id]]);
      await w.put(patch);
      w.log.length = 0;
      await ui.$(btn).click();
      assert.deepEqual(w.log, [["focus", tab.id]]);
    }
    """)


def case_bridges_keep_accounts_and_revisions_apart():
    _js(r"""
    const w = world({ store: { lastFanslyCapture: fanslyCap("A"), lastCapture: { ...ofCap("A"), rules: { static_param: "old", start: "1", end: "2" } } } });
    const fansly = w.bridge("fansly_bridge.js");
    const of = w.bridge("bridge.js");
    await fansly({ __fansly_capture: true, payload: { token: "new", accountId: "A" } });
    assert.equal(w.store.lastFanslyCapture.id, "sid-A");
    await fansly({ __fansly_capture: true, payload: { token: "tok-B", accountId: "B" } });
    assert.equal(w.store.lastFanslyCapture.id, null);
    assert.equal(w.store.lastFanslyCapture.device_id, "dev");
    await of({ __chatterly_capture: true, payload: ofCap("A") });
    assert.equal(w.store.lastCapture.rules.static_param, "old");
    await of({ __chatterly_capture: true, payload: { ...ofCap("A", "r2"), rules: { start: "9" } } });
    assert.deepEqual(w.store.lastCapture.rules, { static_param: null, start: "9", end: null });
    assert.deepEqual(w.sent, []);
    """)


def case_the_worker_does_not_answer_a_page():
    _js(r"""
    const w = world({ jar: login("A") });
    let answered = false;
    w.ask({ type: "getCookies", userId: "A" }, { tab: { id: 1 }, url: "https://onlyfans.com/" }).then(() => { answered = true; }, () => {});
    await settle();
    assert.equal(answered, false);
    assert.equal((await w.ask({ type: "getCookies", userId: "A" })).cookies.length, 3);
    """)


def case_extra_platforms_read_page_storage_only_where_the_copy_uses_it():
    _js(r"""
    const run = async (key, url, probe, jar = []) => {
      const w = world({ tabs: [{ id: 9, url, windowId: 1 }], jar });
      Object.assign(w.page, { "access-token": "tok", deviceToken: "d", other: "o" });
      w.probe = probe || "{}";
      const seen = [];
      const exec = w.chrome.scripting.executeScript;
      w.chrome.scripting.executeScript = async (o) => { const r = await exec(o); seen.push(r[0].result); return r; };
      const ui = await w.popup();
      await ui.$("extra-list").click({ dataset: { key } });
      return { w, ui, page: clone(seen[0]), row: ui.$("extra-list").kids.find((k) => k.innerHTML.includes(`"${key}"`)).innerHTML };
    };
    const subs = await run("subs", "https://subs.com/", '{"user":{"id":"s"}}');
    assert.equal(subs.ui.clip.length, 1);
    assert.deepEqual([subs.page.local, subs.page.session], [{}, {}]);
    assert.ok(subs.w.fetches[0][1].signal instanceof AbortSignal);
    assert.equal(subs.w.fetches[0][1].credentials, "include");
    assert.doesNotMatch(subs.row, /everything/);
    const passes = await run("passes", "https://www.passes.com/");
    assert.deepEqual([passes.page.local, passes.page.session], [{ "access-token": "tok", deviceToken: "d" }, {}]);
    assert.deepEqual(JSON.parse(passes.ui.clip[0]).device, { deviceToken: "d" });
    const fanfix = await run("fanfix", "https://app.fanfix.io/");
    assert.deepEqual(JSON.parse(fanfix.ui.clip[0]).session_storage, { sess_key: "sv" });
    assert.equal(JSON.parse(fanfix.ui.clip[0]).local_storage.other, "o");
    assert.match(fanfix.row, /Copies everything/);
    const loyal = await run("loyalfans", "https://www.loyalfans.com/", null, [cookie("NEXOSESSION", "n")]);
    assert.equal(JSON.parse(loyal.ui.clip[0]).token, "n");
    assert.match(loyal.ui.toast(), /Only works if that tab was signed in/);
    assert.doesNotMatch(loyal.row, /everything/);
    """)


_harness.run()
