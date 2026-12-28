import zlib from "node:zlib";

import { TABLES, WOFF2_TAGS, base128, nameStrings } from "./assets.mjs";

const LICENSED = /^(?:Roboto(?: (?:Condensed|Flex|Mono|Serif|Slab))?|Bebas ?Neue|Material (?:Icons|Symbols)(?: \w+)?)$/i;
export const isLicensed = (family) => LICENSED.test(family.trim());

const pad = (n) => (n + 3) & ~3;
const padded = (b) => Buffer.concat([b, Buffer.alloc(pad(b.length) - b.length)]);

function nameTable(family) {
  const strings = [[1, family], [2, "Regular"], [4, family], [6, family.replace(/ /g, "")]].map(([id, s]) => [id, Buffer.from(s, "utf16le").swap16()]);
  const head = Buffer.alloc(6 + 12 * strings.length);
  head.writeUInt16BE(strings.length, 2);
  head.writeUInt16BE(head.length, 4);
  let at = 0;
  strings.forEach(([id, b], i) => {
    [3, 1, 0x409, id, b.length, at].forEach((v, j) => head.writeUInt16BE(v, 6 + 12 * i + 2 * j));
    at += b.length;
  });
  return Buffer.concat([head, ...strings.map(([, b]) => b)]);
}

function readSfnt(buf) {
  return Array.from({ length: buf.readUInt16BE(4) }, (_, i) => {
    const o = 12 + 16 * i;
    const at = buf.readUInt32BE(o + 8);
    return { tag: buf.toString("latin1", o, o + 4), data: buf.subarray(at, at + buf.readUInt32BE(o + 12)) };
  });
}

function readWoff(buf) {
  return Array.from({ length: buf.readUInt16BE(12) }, (_, i) => {
    const o = 44 + 20 * i;
    const [at, size, orig] = [4, 8, 12].map((d) => buf.readUInt32BE(o + d));
    const data = buf.subarray(at, at + size);
    return { tag: buf.toString("latin1", o, o + 4), data: size < orig ? zlib.inflateSync(data) : data };
  });
}

function readWoff2(buf) {
  if (buf.toString("latin1", 4, 8) === "ttcf") return null;
  const pos = { i: 48 };
  const dir = Array.from({ length: buf.readUInt16BE(12) }, () => {
    const flags = buf[pos.i++];
    const tag = (flags & 0x3f) === 63 ? buf.toString("latin1", pos.i, (pos.i += 4)) : WOFF2_TAGS[flags & 0x3f];
    const orig = base128(buf, pos);
    const version = flags >> 6;
    const transformed = tag === "glyf" || tag === "loca" ? version === 0 : version !== 0;
    return { tag, version, orig, transformed, size: transformed ? base128(buf, pos) : orig };
  });
  const data = zlib.brotliDecompressSync(buf.subarray(pos.i, pos.i + buf.readUInt32BE(20)));
  let at = 0;
  return dir.map((t) => ({ ...t, data: data.subarray(at, (at += t.size)) }));
}

function writeSfnt(flavor, tables) {
  const sorted = [...tables].sort((a, b) => (a.tag < b.tag ? -1 : 1));
  const n = sorted.length;
  const power = Math.floor(Math.log2(n));
  const head = Buffer.alloc(12 + 16 * n);
  head.writeUInt32BE(flavor, 0);
  [n, 16 << power, power, 16 * (n - (1 << power))].forEach((v, i) => head.writeUInt16BE(v, 4 + 2 * i));
  let at = head.length;
  sorted.forEach(({ tag, data }, i) => {
    const o = 12 + 16 * i;
    const body = padded(data);
    let sum = 0;
    for (let j = 0; j < body.length; j += 4) sum = (sum + body.readUInt32BE(j)) >>> 0;
    head.write(tag, o, "latin1");
    [sum, at, data.length].forEach((v, j) => head.writeUInt32BE(v, o + 4 + 4 * j));
    at += body.length;
  });
  return Buffer.concat([head, ...sorted.map((t) => padded(t.data))]);
}

function varint(n) {
  const out = [n & 0x7f];
  for (let v = Math.floor(n / 128); v; v = Math.floor(v / 128)) out.unshift(0x80 | (v & 0x7f));
  return out;
}

function writeWoff2(flavor, tables) {
  const dir = Buffer.concat(
    tables.map(({ tag, version, orig, transformed, data }) => {
      const known = WOFF2_TAGS.indexOf(tag);
      return Buffer.concat([Buffer.from([(version << 6) | (known < 0 ? 63 : known)]), Buffer.from(known < 0 ? tag : "", "latin1"), Buffer.from([...varint(orig), ...(transformed ? varint(data.length) : [])])]);
    }),
  );
  const data = zlib.brotliCompressSync(Buffer.concat(tables.map((t) => t.data)));
  const head = Buffer.alloc(48);
  head.write("wOF2", 0, "latin1");
  head.writeUInt32BE(flavor, 4);
  head.writeUInt32BE(pad(48 + dir.length + data.length), 8);
  head.writeUInt16BE(tables.length, 12);
  head.writeUInt32BE(12 + 16 * tables.length + tables.reduce((s, t) => s + pad(t.orig), 0), 16);
  head.writeUInt32BE(data.length, 20);
  return padded(Buffer.concat([head, dir, data]));
}

export function rebuildFont(buf, family) {
  if (!isLicensed(family)) return null;
  try {
    const sig = buf.toString("latin1", 0, 4);
    const two = sig === "wOF2";
    const tables = two ? readWoff2(buf) : sig === "wOFF" ? readWoff(buf) : readSfnt(buf);
    const names = tables?.filter((t) => t.tag === "name").flatMap((t) => nameStrings(t.data) ?? []);
    const plain = (s) => s.toLowerCase().replace(/[ -]/g, "");
    if (!names?.some((s) => plain(s).startsWith(plain(family)))) return null;
    const name = nameTable(family.trim());
    const kept = tables.filter((t) => t.tag !== "name" && TABLES.has(t.tag));
    const flavor = buf.readUInt32BE(two || sig === "wOFF" ? 4 : 0);
    const own = { tag: "name", version: 0, orig: name.length, transformed: false, data: name };
    return two ? { ext: "woff2", format: "woff2", data: writeWoff2(flavor, [...kept, own]) } : { ext: "ttf", format: "truetype", data: writeSfnt(flavor, [...kept, own]) };
  } catch {
    return null;
  }
}
