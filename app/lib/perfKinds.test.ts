import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import ts from "typescript";
import { afterEach, describe, expect, it, vi } from "vitest";

import { perfFits, perfMeta, perfRoute } from "./perfKinds";
import REGISTRY from "./perfKinds.json";

const APP = resolve(__dirname, "..");
const SENTINEL = "Sentinel_Q7";
const UUID = "0f8e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b";
const BANNED = ["query", "referrer", "fanId", "firstTileId", "before_id", "message"];

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = join(dir, d.name);
    if (d.isDirectory()) return d.name === "node_modules" ? [] : sources(p);
    return /\.tsx?$/.test(d.name) && !/\.test\.tsx?$/.test(d.name) ? [p] : [];
  });
}

const PERF_CALLS = new Set(["perfLog", "perfDelivered", "perfPainted", "perfError", "perfPaintOnce"]);

function emittedKinds(): { kinds: Set<string>; unresolved: string[] } {
  const files = ["app", "components", "hooks", "lib"].flatMap((d) => sources(join(APP, d)));
  const consts = new Map<string, string>();
  for (const f of files) {
    for (const m of readFileSync(f, "utf8").matchAll(/\bconst\s+([A-Z_][A-Z0-9_]*)\s*=\s*"([^"]*)"/g)) consts.set(m[1], m[2]);
  }
  const kinds = new Set<string>();
  const unresolved: string[] = [];
  const take = (f: string, arg: ts.Expression | undefined) => {
    if (arg && ts.isStringLiteralLike(arg)) kinds.add(arg.text);
    else if (arg && ts.isIdentifier(arg) && consts.has(arg.text)) kinds.add(consts.get(arg.text)!);
    else if (arg && f.endsWith(join("hooks", "useUpdateEpisode.ts")) && arg.getText() === "r.kind") {
      for (const m of readFileSync(join(APP, "lib", "updateEpisode.ts"), "utf8").matchAll(/\bkind: "([a-z.]+)"/g)) kinds.add(m[1]);
    }
    else unresolved.push(`${f}: ${arg?.getText() ?? "?"}`);
  };
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    if (!/\bperf\w*\(|\bemit\(/.test(src)) continue;
    const inPerfLog = f.endsWith(join("lib", "perfLog.ts"));
    const inObservers = f.endsWith(join("lib", "perfObservers.ts"));
    const visit = (n: ts.Node): void => {
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression)) {
        const name = n.expression.text;
        if (!inPerfLog && PERF_CALLS.has(name)) take(f, n.arguments[1]);
        if (inObservers && name === "emit") take(f, n.arguments[0]);
        if (inPerfLog && name === "emit" && n.arguments[0] && ts.isObjectLiteralExpression(n.arguments[0])) {
          for (const p of n.arguments[0].properties) {
            if (ts.isPropertyAssignment(p) && p.name.getText() === "kind") take(f, p.initializer);
          }
        }
      }
      ts.forEachChild(n, visit);
    };
    visit(ts.createSourceFile(f, src, ts.ScriptTarget.Latest, true, f.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS));
  }
  return { kinds, unresolved };
}

function pageRouteHeads(): string[] {
  const hasPage = (dir: string): boolean => readdirSync(dir, { withFileTypes: true }).some((d) =>
    d.isDirectory() ? hasPage(join(dir, d.name)) : /^page\.tsx?$/.test(d.name));
  return readdirSync(join(APP, "app"), { withFileTypes: true })
    .filter((d) => d.isDirectory() && !/^[([_@]/.test(d.name) && hasPage(join(APP, "app", d.name)))
    .map((d) => d.name).sort();
}

describe("perfKinds registry", () => {
  it("app copy is byte-identical to service/perf_kinds.json", () => {
    expect(readFileSync(join(APP, "lib/perfKinds.json"), "utf8"))
      .toBe(readFileSync(resolve(APP, "../service/perf_kinds.json"), "utf8"));
  });

  it("every emitted kind is registered", () => {
    const { kinds, unresolved } = emittedKinds();
    expect(unresolved).toEqual([]);
    expect([...kinds]).toEqual(expect.arrayContaining(["chat.list", "chat.send", "tab", "input", "frame", "scroll", "capture.selfoff"]));
    expect([...kinds].filter((k) => !Object.hasOwn(REGISTRY.kinds, k))).toEqual([]);
  });

  it("list emitters send hasList, never the list id", () => {
    const keys = new Set<string>();
    for (const f of ["hooks/useChatList.ts", "hooks/useVaultMedia.ts"]) {
      const src = ts.createSourceFile(f, readFileSync(join(APP, f), "utf8"), ts.ScriptTarget.Latest, true);
      const visit = (n: ts.Node): void => {
        if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && PERF_CALLS.has(n.expression.text)) {
          const meta = n.arguments[n.expression.text === "perfLog" ? 3 : 2];
          if (meta && ts.isObjectLiteralExpression(meta)) for (const p of meta.properties) if (p.name) keys.add(p.name.getText());
        }
        ts.forEachChild(n, visit);
      };
      visit(src);
    }
    expect(keys.has("hasList")).toBe(true);
    expect(keys.has("listId")).toBe(false);
  });

  it("route heads are exactly the app's top-level page routes", () => {
    expect(existsSync(join(APP, "app", "messages-pro"))).toBe(true);
    expect([...REGISTRY.routes].sort()).toEqual(pageRouteHeads());
  });

  it("holds the slice's kinds, keys and phases", () => {
    expect(REGISTRY.global).toEqual({ docId: "uuid", seq: "int" });
    expect(REGISTRY.phases).toContain("waiting");
    expect(Object.keys(REGISTRY.kinds["wait.inbox.grey"])).toEqual(expect.arrayContaining(["falseEmpty", "fgMs"]));
    expect(Object.keys(REGISTRY.kinds["chat.open"])).toContain("fgMs");
    expect(Object.keys(REGISTRY.kinds["interaction.slow"])).toContain("count");
  });

  it("holds the chatter-speed kinds and enums", () => {
    const k = REGISTRY.kinds as Record<string, Record<string, unknown>>;
    const fresh = ["tab.machine", "net.probe", "net.sse", "cache.persist", "purchase.toast", "fu.generate", "fu.use", "tab.alerts"];
    expect(fresh.filter((n) => !Object.hasOwn(k, n))).toEqual([]);
    expect([k["tab.machine"].shell, k["chat.send"].path, k["purchase.toast"].outcome, k["fu.use"].action]).toEqual([
      ["desktop", "installed", "tab"], ["direct", "wait", "replay"], ["toast", "rail"],
      ["copied", "inserted", "sent", "regenerated", "closed"],
    ]);
    expect([k.frame.s1File, k.frame.s2Fn, k["chat.list"].status, k["chat.open"].inputDelayMs]).toEqual(["jsfile", "fnname", "int", "num"]);
  });

  it("registers no banned key", () => {
    const keys = Object.values(REGISTRY.kinds).flatMap((k) => Object.keys(k));
    expect(keys.filter((k) => BANNED.includes(k))).toEqual([]);
  });
});

describe("perfMeta", () => {
  it.each([
    ["unregistered key dropped", "vault.open", { accountId: "a1", fanId: 9, itemCount: 3 }, { accountId: "a1", itemCount: 3 }],
    ["global keys kept on every kind", "chat.list", { docId: UUID, seq: 4, count: 2 }, { docId: UUID, seq: 4, count: 2 }],
    ["free text in typed fields dropped", "chat.list",
      { count: `${SENTINEL} typed`, seq: SENTINEL, docId: SENTINEL, offset: true, limit: 1.5, hasMore: "yes", hasList: SENTINEL }, {}],
    ["numbers, bools and ids kept", "chat.send", { accountId: "1000001", totalMs: 12.5, status: 500, retry: false },
      { accountId: "1000001", totalMs: 12.5, status: 500, retry: false }],
    ["enum value outside the list dropped", "chat.list", { phase: "older", scope: "all" }, { scope: "all" }],
    ["null enum value kept", "chat.list", { filter: null }, { filter: null }],
    ["nested values dropped", "chat.list", { count: [1, 2], hasList: { x: 1 } }, {}],
    ["long string dropped", "chat.list", { scope: "x".repeat(257) }, {}],
    ["list id never kept, only whether a list is applied", "chat.list", { listId: SENTINEL, hasList: true }, { hasList: true }],
    ["vault list id never kept", "vault.media", { listId: 1165234649, hasList: false }, { hasList: false }],
    ["message becomes errName", "chat.list", { message: "Failed to fetch", count: 1 }, { errName: "network", count: 1 }],
    ["free-text message becomes other", "chat.list", { message: `you said ${SENTINEL}` }, { errName: "other" }],
    ["route stored as template", "tab", { route: `/messages-pro/${SENTINEL}/1?q=${SENTINEL}` }, { route: "/messages-pro/{id}/{id}" }],
    ["unknown route head redacted", "tab", { route: "/sample-user/chat" }, { route: "/{id}/{id}" }],
    ["unknown kind sends no meta", "old.kind", { count: 1, seq: 2 }, {}],
    ["slow interaction name only from the registry", "interaction.slow", { name: SENTINEL, count: 2 }, { count: 2 }],
    ["slow interaction role name kept", "interaction.slow", { name: "button", count: 1 }, { name: "button", count: 1 }],
    ["input name only from the registry", "input", { name: "Sentinel_Q7", durationMs: 250 }, { durationMs: 250 }],
    ["rid kept only as a hex correlation token", "chat.send", { rid: "a1b2c3d4e5" }, { rid: "a1b2c3d4e5" }],
    ["rid free text dropped", "chat.send", { rid: "Sentinel_Q7" }, {}],
    ["rid 16 hex kept", "chat.send", { rid: "a1b2c3d4e5f60718" }, { rid: "a1b2c3d4e5f60718" }],
    ["rid all digits dropped: could be a fan id", "chat.send", { rid: "1234567890" }, {}],
    ["rid off length dropped", "chat.send", { rid: "abc123" }, {}],
    ["grey wait keeps its cause", "wait.inbox.grey", { accountId: "100000001", cause: "deadline", fgMs: 5 },
      { accountId: "100000001", cause: "deadline", fgMs: 5 }],
  ])("%s", (_n, kind, meta, want) => {
    expect(perfMeta(kind, meta)).toEqual(want);
  });

  it.each([
    ["account safe integer becomes its decimal string", "purchase.toast", { accountId: 301 }, { accountId: "301" }],
    ["account unsafe integer dropped", "purchase.toast", { accountId: 2 ** 53 }, {}],
    ["num at 2**53 dropped", "chat.send", { netMs: 2 ** 53, holdMs: -(2 ** 53) + 1 }, { holdMs: -(2 ** 53) + 1 }],
    ["frame script file and function kept", "frame", { s1File: "ext-helper.js", s1Fn: "flushSync" },
      { s1File: "ext-helper.js", s1Fn: "flushSync" }],
    ["frame script file off shape dropped", "frame", { s1File: "fans.example.com", s2File: "1234567890", s1Fn: "@some_handle" }, {}],
  ])("%s", (_n, kind, meta, want) => {
    expect(perfMeta(kind, meta)).toEqual(want);
  });

  const FRAME_REJECTS = ["67890", "1234567890", "fans.example.com", "a/b.js", "app.js?v=1", "x#y", "",
    "user.name@example.com", "@some_handle", `${"x".repeat(62)}.js`, 5];
  it.each([
    ["bool", [true, false], [0, "true"]],
    ["int", [3, -2, 0], [1.5, 2 ** 53, "3"]],
    ["num", [1.5, -(2 ** 53) + 1, 0], [2 ** 53, -(2 ** 53), 1e16, Infinity, NaN, "1"]],
    ["id", [7, "a1:b"], ["", "-x", 1.5]],
    ["account", [301, "301"], ["", 1.5, "fan 12"]],
    ["uuid", [UUID, "t-123-ab"], ["not-a-uuid"]],
    ["rid", ["a1b2c3d4e5"], ["1234567890", "Sentinel_Q7"]],
    ["jsfile", ["chunk-1.js", "ext-helper.js", "a.mjs", "b.cjs", `${"x".repeat(61)}.js`], FRAME_REJECTS],
    ["fnname", ["flushSync", "$onClick", "_a1", "x".repeat(64)], [...FRAME_REJECTS, "x".repeat(65), "flush.sync"]],
    ["route", ["/x"], [1]],
    ["nope", [], ["x", 1, true]],
  ] as const)("perfFits %s", (spec, keep, reject) => {
    expect(keep.filter((v) => !perfFits(spec, v))).toEqual([]);
    expect(reject.filter((v) => perfFits(spec, v))).toEqual([]);
  });

  it("perfFits enum keeps only listed values and null", () => {
    expect([null, "a"].filter((v) => perfFits(["a"], v))).toEqual([null, "a"]);
    expect(perfFits(["a"], "b")).toBe(false);
  });

  it("no meta stays no meta", () => {
    expect(perfMeta("chat.list", undefined)).toBeUndefined();
  });

  it("perfRoute keeps only registered heads", () => {
    expect(perfRoute("/growth/scripts")).toBe("/growth/{id}");
    expect(perfRoute("/messages/1")).toBe("/{id}/{id}");
  });
});

describe("perfLog ingest body", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.clear();
    window.history.replaceState({}, "", "/");
  });

  async function freshPerfLog() {
    vi.resetModules();
    return import("./perfLog");
  }

  it("never carries the sentinel from search, route, referrer or error text", async () => {
    window.history.replaceState({}, "", `/messages-pro/${SENTINEL}/${SENTINEL}?q=${SENTINEL}`);
    vi.spyOn(document, "referrer", "get").mockReturnValue(`https://${SENTINEL}.test/?q=${SENTINEL}`);
    const fetch = vi.fn((_u: string, _i: RequestInit) => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    const beacon = vi.fn(() => true);
    vi.stubGlobal("navigator", { ...navigator, sendBeacon: beacon });
    const info = vi.spyOn(console, "info").mockImplementation(() => {});
    localStorage.setItem("chatterly:perf-console", "1");
    const { perfLog, perfSnapshot } = await freshPerfLog();
    perfLog("chat.list:1:ab", "chat.list", "requested", { query: SENTINEL, phase: "initial", scope: "all" });
    perfLog("chat.messages:2:ab", "chat.messages", "requested", { fanId: SENTINEL, before_id: SENTINEL });
    perfLog("vault.open:3:ab", "vault.open", "painted", { firstTileId: SENTINEL });
    perfLog("chat.list:4:ab", "chat.list", "error", { message: `HTTP 404 ${SENTINEL}` });
    expect(JSON.stringify(perfSnapshot())).not.toContain(SENTINEL);
    expect(JSON.stringify(info.mock.calls)).not.toContain(SENTINEL);
    expect(info).toHaveBeenCalled();
    window.dispatchEvent(new Event("pagehide"));
    expect(beacon).not.toHaveBeenCalled();
    expect(fetch.mock.calls.map((c) => c[1].referrerPolicy)).toEqual(["no-referrer"]);
    const bodies = fetch.mock.calls.map((c) => String(c[1].body));
    expect(bodies.join("")).toContain("chat.messages");
    expect(bodies.join("")).not.toContain(SENTINEL);
    const events = bodies.flatMap((b) => JSON.parse(b).events);
    for (const key of BANNED) expect(events.filter((e: { meta?: object }) => e.meta && key in e.meta)).toEqual([]);
  });

  it("drops an event whose phase is not registered", async () => {
    const fetch = vi.fn((_u: string, _i: RequestInit) => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    const { perfLog, perfSnapshot } = await freshPerfLog();
    perfLog("chat.list:1:ab", "chat.list", SENTINEL as never);
    perfLog("chat.list:2:ab", "chat.list", "waiting");
    expect(JSON.stringify(perfSnapshot())).not.toContain(SENTINEL);
    window.dispatchEvent(new Event("pagehide"));
    const events = fetch.mock.calls.flatMap((c) => JSON.parse(String(c[1].body)).events);
    expect(events.map((e: { phase: string }) => e.phase)).not.toContain(SENTINEL);
    expect(events.map((e: { phase: string }) => e.phase)).toContain("waiting");
  });

  it("mutating a snapshot or subscriber event after emit never reaches the ingest body", async () => {
    const fetch = vi.fn((_u: string, _i: RequestInit) => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    const { perfLog, perfSnapshot, perfLogSubscribe } = await freshPerfLog();
    perfLogSubscribe((e) => { if (e.meta) e.meta.fanId = SENTINEL; });
    perfLog("chat.list:1:ab", "chat.list", "requested", { count: 1 });
    perfSnapshot().at(-1)!.meta!.query = SENTINEL;
    window.dispatchEvent(new Event("pagehide"));
    const bodies = fetch.mock.calls.map((c) => String(c[1].body)).join("");
    expect(bodies).toContain('"count":1');
    expect(bodies).not.toContain(SENTINEL);
  });

  it("console line silent by default, prints with the localStorage key", async () => {
    const info = vi.spyOn(console, "info").mockImplementation(() => {});
    const { perfLog } = await freshPerfLog();
    perfLog("chat.list:1:ab", "chat.list", "requested");
    expect(info).not.toHaveBeenCalled();
    localStorage.setItem("chatterly:perf-console", "1");
    window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:perf-console", newValue: "1" }));
    perfLog("chat.list:2:ab", "chat.list", "delivered");
    expect(info).toHaveBeenCalledTimes(1);
  });
});

function trackValues(): string[] {
  const out: string[] = [];
  const strings = (e: ts.Expression): string[] => ts.isStringLiteralLike(e) ? [e.text]
    : ts.isConditionalExpression(e) ? [...strings(e.whenTrue), ...strings(e.whenFalse)] : [`non-literal ${e.getText()}`];
  for (const f of ["app", "components", "hooks", "lib"].flatMap((d) => sources(join(APP, d))).filter((f) => f.endsWith("x"))) {
    const src = readFileSync(f, "utf8");
    if (!src.includes("data-track")) continue;
    const visit = (n: ts.Node): void => {
      if (ts.isJsxAttribute(n) && n.name.getText() === "data-track" && n.initializer) {
        const v = n.initializer;
        out.push(...(ts.isJsxExpression(v) && v.expression ? strings(v.expression) : ts.isStringLiteral(v) ? [v.text] : ["?"]));
      }
      ts.forEachChild(n, visit);
    };
    visit(ts.createSourceFile(f, src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX));
  }
  return out;
}

describe("data-track", () => {
  it("every data-track value names both slow interactions and input events", () => {
    const used = trackValues();
    expect(used).toEqual(expect.arrayContaining(["send", "ppv", "vault", "script-step", "send-next", "fan-row", "drawer-tab-sales"]));
    expect(used.filter((n) => !REGISTRY.kinds["interaction.slow"].name.includes(n))).toEqual([]);
    expect(used.filter((n) => !REGISTRY.kinds.input.name.includes(n))).toEqual([]);
  });
});
