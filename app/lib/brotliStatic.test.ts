// @vitest-environment node
import fs, { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

const { compress, install } = createRequire(import.meta.url)("./brotliStatic.js") as {
  compress: (dist: string) => Promise<void>;
  install: (dist: string) => () => void;
};

const JS = "export const hello = 1;\n".repeat(200);
const CHUNK = "/_next/static/chunks/app/chat/%5Bfan%5D/page-1a.js";
const BIG = "/_next/static/chunks/big.js";
const NEXT = "served by next";
let dist: string;
let server: http.Server;
let uninstall: () => void;

function get(url: string, headers: http.OutgoingHttpHeaders = {}, method = "GET") {
  return new Promise<{ status?: number; headers: http.IncomingHttpHeaders; body: Buffer }>((ok, no) => {
    http.request({ port: (server.address() as AddressInfo).port, path: url, headers, method }, (res) => {
      const parts: Buffer[] = [];
      res.on("data", (d: Buffer) => parts.push(d)).on("end", () => ok({ status: res.statusCode, headers: res.headers, body: Buffer.concat(parts) }));
    }).on("error", no).end();
  });
}

beforeAll(async () => {
  dist = mkdtempSync(path.join(os.tmpdir(), "br-"));
  const write = (f: string, body: string) => {
    mkdirSync(path.dirname(path.join(dist, "static", f)), { recursive: true });
    writeFileSync(path.join(dist, "static", f), body);
  };
  write("chunks/app/chat/[fan]/page-1a.js", JS);
  write("css/a.css", "a { color: red }\n".repeat(100));
  write("media/font.woff2", "font");
  await compress(dist);
  write("chunks/old-build.js", JS);
  writeFileSync(path.join(dist, "static/chunks/big.js.br"), Buffer.alloc(32 * 1024 * 1024));
  server = http.createServer((_, res) => res.end(NEXT)).listen(0, "127.0.0.1");
  await new Promise((ok) => server.once("listening", ok));
  writeFileSync(path.join(dist, "secret.js"), JS);
  writeFileSync(path.join(dist, "secret.js.br"), zlib.brotliCompressSync(JS));
  install(dist);
  uninstall = install(dist);
});
afterAll(() => {
  uninstall();
  server.close();
  rmSync(dist, { recursive: true, force: true });
});

describe("brotli static files", () => {
  it.each([[CHUNK, "application/javascript; charset=UTF-8"], [`${CHUNK}?dpl=1`, "application/javascript; charset=UTF-8"], ["/_next/static/css/a.css", "text/css; charset=UTF-8"]])(
    "%s goes out as immutable brotli", async (url, type) => {
      const { headers, body } = await get(url, { "accept-encoding": "gzip, deflate, br, zstd" });
      expect(headers).toMatchObject({
        "content-type": type, "content-encoding": "br", "content-length": String(body.length), vary: "Accept-Encoding",
        "cache-control": "public, max-age=31536000, immutable", "accept-ranges": "bytes",
        etag: expect.stringMatching(/^W\/"[0-9a-f]+-[0-9a-f]+-br"$/), "last-modified": expect.stringMatching(/ GMT$/),
      });
      if (url === CHUNK) expect(zlib.brotliDecompressSync(body).toString()).toBe(JS);
    });

  it.each<[string, number, (etag: string, modified: string) => http.OutgoingHttpHeaders]>([
    ["its own ETag", 304, (etag) => ({ "if-none-match": etag })],
    ["the strong form of its ETag", 304, (etag) => ({ "if-none-match": etag.slice(2) })],
    ["a list that holds its ETag", 304, (etag) => ({ "if-none-match": `"other", ${etag}` })],
    ["*", 304, () => ({ "if-none-match": "*" })],
    ["another ETag", 200, () => ({ "if-none-match": 'W/"other"' })],
    ["another ETag, though the date matches", 200, (_, modified) => ({ "if-none-match": '"other"', "if-modified-since": modified })],
    ["its own date", 304, (_, modified) => ({ "if-modified-since": modified })],
    ["an older date", 200, (_, modified) => ({ "if-modified-since": new Date(Date.parse(modified) - 1000).toUTCString() })],
    ["a broken date", 200, () => ({ "if-modified-since": "soon" })],
  ])("a browser that holds %s gets %i", async (_, status, ask) => {
    const br = { "accept-encoding": "br" };
    const { etag, "last-modified": modified, ...first } = (await get(CHUNK, br)).headers;
    const again = await get(CHUNK, { ...br, ...ask(etag!, modified!) });
    expect(again.status).toBe(status);
    expect(again.headers).toMatchObject({ etag, "last-modified": modified, vary: first.vary, "cache-control": first["cache-control"] });
    expect(again.body.length).toBe(status === 304 ? 0 : Number(first["content-length"]));
  });

  it("closes the file when the browser leaves mid-download", async () => {
    const open = vi.spyOn(fs, "createReadStream");
    await new Promise<void>((ok, no) => {
      http.get({ port: (server.address() as AddressInfo).port, path: BIG, headers: { "accept-encoding": "br" } }, (res) => {
        res.once("data", () => { res.destroy(); ok(); });
      }).on("error", no);
    });
    const file = open.mock.results[0].value as fs.ReadStream;
    open.mockRestore();
    await vi.waitFor(() => expect(file.closed).toBe(true), 5_000);
    expect(file.bytesRead).toBeLessThan(32 * 1024 * 1024);
  });

  it.each([
    ["a client without brotli", CHUNK, { "accept-encoding": "gzip" }, "GET"],
    ["a client that refuses brotli", CHUNK, { "accept-encoding": "gzip, br;q=0" }, "GET"],
    ["a range request", CHUNK, { "accept-encoding": "br", range: "bytes=0-9" }, "GET"],
    ["a chunk an older build left without a .br", "/_next/static/chunks/old-build.js", { "accept-encoding": "br" }, "GET"],
    ["a font", "/_next/static/media/font.woff2", { "accept-encoding": "br" }, "GET"],
    ["a page", "/messages-pro", { "accept-encoding": "br" }, "GET"],
    ["a broken escape", "/_next/static/%E0%A4%A", { "accept-encoding": "br" }, "GET"],
    ["a climb out of static", "/_next/static/../secret.js", { "accept-encoding": "br" }, "GET"],
    ["an escaped climb out of static", "/_next/static/%2e%2e/secret.js", { "accept-encoding": "br" }, "GET"],
    ["an escaped slash out of static", "/_next/static/..%2fsecret.js", { "accept-encoding": "br" }, "GET"],
    ["a POST", CHUNK, { "accept-encoding": "br" }, "POST"],
  ])("leaves %s to Next", async (_, url, headers, method) => {
    const res = await get(url, headers, method);
    expect(res.headers["content-encoding"]).toBeUndefined();
    expect(res.body.toString()).toBe(NEXT);
  });
});
