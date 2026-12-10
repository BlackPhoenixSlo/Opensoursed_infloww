import { createRequire } from "node:module";

const require = createRequire(new URL("../../app/package.json", import.meta.url));
let jsdom;
let decoder;
let tracked = null;

export function withParsedCleanup(fn) {
  const opened = [];
  const prev = tracked;
  tracked = opened;
  try {
    return fn();
  } finally {
    tracked = prev;
    for (const dom of opened) dom.window.close();
  }
}

export function parse(raw, opts = {}) {
  jsdom ??= require("jsdom");
  const { JSDOM, VirtualConsole } = jsdom;
  const dom = new JSDOM(raw, { virtualConsole: new VirtualConsole(), ...opts });
  tracked?.push(dom);
  return dom;
}

export function decodedViews(value) {
  const decode = (v) => {
    const url = v.replace(/(?:%[\da-f]{2})+/gi, (run) => {
      try {
        return decodeURIComponent(run);
      } catch {
        return run.replace(/%([0-7][\da-f])/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
      }
    });
    if (!/&(?:#|[a-z])/i.test(url)) return url;
    if (!decoder) {
      jsdom ??= require("jsdom");
      decoder = new jsdom.JSDOM("", { virtualConsole: new jsdom.VirtualConsole() }).window.document.createElement("textarea");
    }
    decoder.innerHTML = url.replaceAll("<", "&lt;");
    return decoder.textContent;
  };
  const once = decode(value);
  return [...new Set([value, once, decode(once)])];
}
