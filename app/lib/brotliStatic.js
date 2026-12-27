/* eslint-disable @typescript-eslint/no-require-imports -- next.config.ts requires it while its config runs, in the build and in `next start` */
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { pipeline } = require("node:stream");
const { promisify } = require("node:util");
const zlib = require("node:zlib");

const brotli = promisify(zlib.brotliCompress);
const URL_PREFIX = "/_next/static/";
const TYPES = { ".js": "application/javascript; charset=UTF-8", ".css": "text/css; charset=UTF-8" };
const TAKES_BR = /(?:^|,)\s*br\s*(?:$|,|;(?!\s*q=0(?:\.0*)?\s*(?:$|,)))/i;

function list(root) {
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root, { recursive: true, encoding: "utf8" }).map((f) => f.split(path.sep).join("/"));
}

async function compress(dist) {
  const root = path.join(dist, "static");
  const files = list(root).filter((f) => /^(chunks|css)\//.test(f) && path.extname(f) in TYPES);
  await Promise.all(files.map(async (f) => {
    const raw = await fs.promises.readFile(path.join(root, f));
    const params = { [zlib.constants.BROTLI_PARAM_SIZE_HINT]: raw.length };
    const br = await brotli(raw, { params });
    if (br.length < raw.length) await fs.promises.writeFile(path.join(root, `${f}.br`), br);
  }));
}

function index(dist) {
  const root = path.join(dist, "static");
  return new Map(list(root).filter((f) => f.endsWith(".br")).map((f) => {
    const file = path.join(root, f);
    const { size, mtimeMs } = fs.statSync(file);
    return [f.slice(0, -3), {
      file, size, type: TYPES[path.extname(f.slice(0, -3))],
      modified: new Date(mtimeMs).toUTCString(), etag: `W/"${size.toString(16)}-${Math.floor(mtimeMs).toString(16)}-br"`,
    }];
  }));
}

function find(files, req) {
  if (!["GET", "HEAD"].includes(req.method) || !req.url.startsWith(URL_PREFIX) || req.headers.range) return undefined;
  if (!TAKES_BR.test(req.headers["accept-encoding"] || "")) return undefined;
  try {
    return files.get(decodeURIComponent(req.url.slice(URL_PREFIX.length).split("?")[0]));
  } catch {
    return undefined;
  }
}

function unchanged(hit, headers) {
  const tags = headers["if-none-match"];
  if (tags === undefined) return Date.parse(headers["if-modified-since"]) >= Date.parse(hit.modified);
  const weak = (tag) => tag.trim().replace(/^W\//, "");
  return tags.trim() === "*" || tags.split(",").some((tag) => weak(tag) === weak(hit.etag));
}

function serve(files, req, res) {
  const hit = find(files, req);
  if (!hit) return false;
  const headers = {
    "Cache-Control": "public, max-age=31536000, immutable",
    Vary: "Accept-Encoding",
    ETag: hit.etag,
    "Last-Modified": hit.modified,
    "Accept-Ranges": "bytes",
  };
  if (unchanged(hit, req.headers)) {
    res.writeHead(304, headers).end();
    return true;
  }
  res.writeHead(200, { ...headers, "Content-Type": hit.type, "Content-Encoding": "br", "Content-Length": hit.size });
  if (req.method === "HEAD") res.end();
  else pipeline(fs.createReadStream(hit.file), res, () => {});
  return true;
}

let files = null;
let uninstall = () => {};

// `next start` only gzips on the fly, has no hook for static files, and creates its server before it loads the config.
function install(dist) {
  const first = files === null;
  files = index(dist);
  if (!first) return uninstall;
  const emit = http.Server.prototype.emit;
  http.Server.prototype.emit = function (event, req, res) {
    return (event === "request" && serve(files, req, res)) || emit.apply(this, arguments);
  };
  uninstall = () => {
    http.Server.prototype.emit = emit;
    files = null;
  };
  return uninstall;
}

module.exports = { compress, install };
