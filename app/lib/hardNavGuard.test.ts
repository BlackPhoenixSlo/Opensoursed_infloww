import { readdirSync, readFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const APP = resolve(__dirname, "..");
const ROOTS = ["app", "components", "contexts", "hooks", "lib", "plugins"];
const HARD_NAV = new RegExp([
  /\blocation\s*\??\.\s*(?:reload|replace|assign)\s*\(/,
  /\blocation\s*\??\.\s*href\s*=(?!=)/,
  /\.\s*location\s*=(?!=)/,
  /\bhistory\s*\.\s*go\s*\(\s*0?\s*\)/,
  /\bopen\s*\([^)]*["'`]_(?:self|top|parent)["'`]/,
].map((r) => r.source).join("|"));

type Site = { file: string; at: string; why: string };
const ALLOWED: Site[] = [
  { file: "lib/reloadCause.ts", at: "() => window.location.reload()", why: "the recorder: reloadFor notes the cause first" },
  { file: "lib/reloadCause.ts", at: "(u) => window.location.replace(u)", why: "the recorder: hardNavFor notes the cause first" },
  { file: "lib/chunkReloadScript.ts", at: "location.reload();", why: "inline boot script, notes chunk_error itself" },
  { file: "lib/ofMirrorSettingsWrites.ts", at: "doc.defaultView?.location.reload()", why: "reloads the OF mirror iframe, not the app tab" },
  { file: "lib/ofMirrorMoney.ts", at: "?.location.assign(\"/of-manager/statements/support\")", why: "chatter clicked Withdraw with a payouts issue: a click navigation, not a reload" },
  { file: "lib/popoutRoute.ts", at: "w.location.href = href", why: "drives the pop-out window, not this tab" },
  { file: "components/setup/FanvueConnectCard.tsx", at: "popup.location.href = r.authorize_url", why: "the OAuth pop-up, not this tab" },
  { file: "components/setup/FanvueConnectCard.tsx", at: "window.location.assign(r.authorize_url)", why: "chatter clicked Connect: leaves for Fanvue's OAuth page" },
  { file: "lib/notificationLink.ts", at: "window.location.assign(href)", why: "chatter clicked a notification in the desktop shell or a pop-out: a click navigation" },
  { file: "lib/nativeShell.ts", at: "window.location.replace(to)", why: "desktop shell leaves for another server" },
  { file: "lib/nativeShell.ts", at: "window.location.assign(u.href)", why: "desktop shell: a clicked same-origin link" },
  { file: "lib/webPush.ts", at: "(u) => window.location.replace(u)", why: "leaves for another server" },
];

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = join(dir, d.name);
    if (d.isDirectory()) return d.name === "node_modules" ? [] : sources(p);
    return /\.tsx?$/.test(d.name) && !/\.test\.tsx?$/.test(d.name) ? [p] : [];
  });
}

describe("hard navigation guard", () => {
  const hits = ROOTS.flatMap((r) => sources(join(APP, r))).flatMap((f) =>
    readFileSync(f, "utf8").split("\n").flatMap((line, i) =>
      HARD_NAV.test(line) ? [{ file: relative(APP, f), line: i + 1, text: line.trim() }] : []));
  const allowed = (h: { file: string; text: string }) => ALLOWED.some((s) => s.file === h.file && h.text.includes(s.at));

  it("every reload or hard navigation of this tab goes through reloadFor / hardNavFor or names its call site here", () => {
    expect(hits.filter((h) => !allowed(h)).map((h) => `${h.file}:${h.line} ${h.text}`)).toEqual([]);
  });

  it("every allowed call site still exists", () => {
    expect(ALLOWED.filter((s) => !hits.some((h) => h.file === s.file && h.text.includes(s.at)))).toEqual([]);
  });

  it.each([
    ["window.location.reload()", true],
    ["window.location?.reload()", true],
    ["location?.replace(\"/\")", true],
    ["w.location.href = href", true],
    ["doc.defaultView?.location.assign(u)", true],
    ["window.location = \"/\"", true],
    ["document.location = next", true],
    ["history.go(0)", true],
    ["window.history.go()", true],
    ["window.open(url, \"_self\")", true],
    ["window.open(url, '_top')", true],
    ["history.go(-1)", false],
    ["window.open(url, \"_blank\")", false],
    ["if (location.href === here)", false],
    ["if (window.location == x)", false],
    ["const u = new URL(window.location.href)", false],
  ])("%s → %s", (src, hit) => {
    expect(HARD_NAV.test(src)).toBe(hit);
  });
});
