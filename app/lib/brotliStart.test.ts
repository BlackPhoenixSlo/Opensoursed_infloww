// @vitest-environment node
import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";

import { afterAll, beforeAll, describe, expect, it } from "vitest";

const APP = path.resolve(__dirname, "..");
const { build, start } = (JSON.parse(readFileSync(path.join(APP, "package.json"), "utf8")) as { scripts: Record<string, string> }).scripts;
const env = { ...process.env, NODE_ENV: "production", NEXT_TELEMETRY_DISABLED: "1", NEXT_DIST_DIR: "" } as NodeJS.ProcessEnv;
let root: string;
let next: ChildProcess;
let port: number;
let chunk: string;
let original: Buffer;

function ask(url: string, method = "GET", encoding?: string) {
  return new Promise<{ status?: number; headers: http.IncomingHttpHeaders; body: Buffer }>((ok, no) => {
    http.request({ port, path: url, method, headers: encoding ? { "accept-encoding": encoding } : {} }, (res) => {
      const parts: Buffer[] = [];
      res.on("data", (d: Buffer) => parts.push(d)).on("end", () => ok({ status: res.statusCode, headers: res.headers, body: Buffer.concat(parts) }));
    }).on("error", no).end();
  });
}

async function buildAndStartOnePageWithTheAppsConfigAndScripts() {
  root = mkdtempSync(path.join(os.tmpdir(), "br-start-"));
  for (const f of ["next.config.ts", "package.json", "lib/brotliStatic.js", "lib/pluginBarrel.js", "lib/splitChunks.js"]) cpSync(path.join(APP, f), path.join(root, f));
  symlinkSync(path.join(APP, "node_modules"), path.join(root, "node_modules"));
  mkdirSync(path.join(root, "pages"));
  writeFileSync(path.join(root, "pages/index.js"), "export default function Page() { return 'hello'; }\n");
  const [bin, ...args] = build.split(" ");
  execFileSync(path.join(root, "node_modules/.bin", bin), args, { cwd: root, env, stdio: "pipe" });
  const chunks = path.join(root, ".next/static/chunks");
  const name = readdirSync(chunks).find((f) => /^main-.*\.js$/.test(f))!;
  chunk = `/_next/static/chunks/${name}`;
  original = readFileSync(path.join(chunks, name));

  const [startBin, ...startArgs] = start.replace("3001", "0").split(" ");
  next = spawn(path.join(root, "node_modules/.bin", startBin), startArgs, { cwd: root, env });
  port = await new Promise<number>((ok, no) => {
    let log = "";
    const read = (d: Buffer) => {
      log += d;
      const at = /localhost:(\d+)/.exec(log);
      if (at && log.includes("Ready")) ok(Number(at[1]));
    };
    next.stdout!.on("data", read);
    next.stderr!.on("data", read);
    next.once("exit", () => no(new Error(log)));
  });
  const pageServedSoConfigIsLoaded = await ask("/");
  expect(pageServedSoConfigIsLoaded.status).toBe(200);
}
beforeAll(buildAndStartOnePageWithTheAppsConfigAndScripts, 180_000);
afterAll(async () => {
  if (next?.exitCode === null) await new Promise((ok) => { next.once("exit", ok); next.kill(); });
  rmSync(root, { recursive: true, force: true });
});

describe("a built chunk under the real `next start`", () => {
  it("goes out as brotli that decodes to the built file", async () => {
    const { status, headers, body } = await ask(chunk, "GET", "gzip, deflate, br, zstd");
    expect([status, headers["content-encoding"]]).toEqual([200, "br"]);
    expect(zlib.brotliDecompressSync(body).equals(original)).toBe(true);
  });

  it("answers HEAD (curl -I, deploy checks) with the headers of GET and no body", async () => {
    const same = ({ headers }: { headers: http.IncomingHttpHeaders }) => ({ ...headers, date: undefined });
    const head = await ask(chunk, "HEAD", "br");
    expect(head.headers["content-encoding"]).toBe("br");
    expect(same(head)).toEqual(same(await ask(chunk, "GET", "br")));
    expect(head.body).toHaveLength(0);
  });

  it("still gzips for a gzip client and sends plain bytes to one that names no encoding", async () => {
    const gzip = await ask(chunk, "GET", "gzip");
    expect(gzip.headers["content-encoding"]).toBe("gzip");
    expect(zlib.gunzipSync(gzip.body).equals(original)).toBe(true);
    const plain = await ask(chunk);
    expect(plain.headers["content-encoding"]).toBeUndefined();
    expect(plain.body.equals(original)).toBe(true);
  });

  it.each(["GET", "HEAD"])("leaves a page's %s to Next", async (method) => {
    const { status, headers } = await ask("/", method, "br");
    expect([status, headers["content-encoding"]]).toEqual([200, undefined]);
  });
});
