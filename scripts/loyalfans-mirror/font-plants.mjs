import zlib from "node:zlib";

const pad = (b) => Buffer.concat([b, Buffer.alloc(((b.length + 3) & ~3) - b.length)]);
const edited = (buf, edit) => {
  const copy = Buffer.from(buf);
  edit(copy);
  return copy;
};
const junk = Buffer.from("leak");

function nameTable(strings, { platform = 3, langTags } = {}) {
  const bytes = [...strings, ...(langTags ?? [])].map((s, i) => (platform === 1 && i < strings.length ? Buffer.from(s, "latin1") : Buffer.from(s, "utf16le").swap16()));
  const head = Buffer.alloc(6 + 12 * strings.length + (langTags ? 2 + 4 * langTags.length : 0));
  head.writeUInt16BE(langTags ? 1 : 0, 0);
  head.writeUInt16BE(strings.length, 2);
  head.writeUInt16BE(head.length, 4);
  const tagsAt = 6 + 12 * strings.length;
  if (langTags) head.writeUInt16BE(langTags.length, tagsAt);
  let at = 0;
  bytes.forEach((b, i) => {
    if (i < strings.length) [platform, 1, 0x409, i, b.length, at].forEach((v, j) => head.writeUInt16BE(v, 6 + 12 * i + 2 * j));
    else [b.length, at].forEach((v, j) => head.writeUInt16BE(v, tagsAt + 2 + 4 * (i - strings.length) + 2 * j));
    at += b.length;
  });
  return Buffer.concat([head, ...bytes]);
}

function sfnt(tables) {
  const head = Buffer.alloc(12 + 16 * tables.length);
  head.writeUInt32BE(0x00010000, 0);
  head.writeUInt16BE(tables.length, 4);
  let at = head.length;
  tables.forEach(([tag, data], i) => {
    head.write(tag, 12 + 16 * i, "latin1");
    head.writeUInt32BE(at, 12 + 16 * i + 8);
    head.writeUInt32BE(data.length, 12 + 16 * i + 12);
    at += pad(data).length;
  });
  return Buffer.concat([head, ...tables.map(([, data]) => pad(data))]);
}

function woff(name, { tail = Buffer.alloc(0), meta } = {}) {
  const data = Buffer.concat([zlib.deflateSync(name), tail]);
  const head = Buffer.alloc(64);
  const extra = meta ? zlib.deflateSync(Buffer.from(meta)) : Buffer.alloc(0);
  const body = Buffer.concat([meta ? pad(data) : data, extra]);
  head.write("wOFF", 0, "latin1");
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(64 + body.length, 8);
  head.writeUInt16BE(1, 12);
  if (meta) [64 + pad(data).length, extra.length, Buffer.byteLength(meta)].forEach((v, i) => head.writeUInt32BE(v, 24 + 4 * i));
  head.write("name", 44, "latin1");
  [64, data.length, name.length].forEach((v, i) => head.writeUInt32BE(v, 48 + 4 * i));
  return Buffer.concat([head, body]);
}

function woff2(tables, { tail = Buffer.alloc(0) } = {}) {
  const base128 = (n) => (n > 127 ? [0x80 | (n >> 7), n & 127] : [n]);
  const dir = Buffer.concat(tables.map(([tag, data]) => Buffer.from([...(tag === "name" ? [5] : [63, ...Buffer.from(tag, "latin1")]), ...base128(data.length)])));
  const data = Buffer.concat([zlib.brotliCompressSync(Buffer.concat(tables.map(([, d]) => d))), tail]);
  const head = Buffer.alloc(48);
  head.write("wOF2", 0, "latin1");
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(48 + dir.length + data.length, 8);
  head.writeUInt16BE(tables.length, 12);
  head.writeUInt32BE(data.length, 20);
  return Buffer.concat([head, dir, data]);
}

const NAME = nameTable(["Rubik"]);
const LONG = nameTable(["Rubik Rubik Rubik Rubik Rubik Rubik"]);
const WIDE = (s) => Buffer.from(s, "utf16le").swap16();

export const CLEAN_FONTS = [
  ["ttf", sfnt([["name", NAME], ["cvt ", Buffer.from([1, 2, 3])]])],
  ["woff", woff(LONG)],
  ["woff2", woff2([["name", NAME]])],
];

export const FONT_PLANTS = [
  ["file-type", "font", "woff2", Buffer.concat([Buffer.from("wOF2"), Buffer.alloc(60)])],
  ["file-type", "font-table-dsig", "ttf", sfnt([["name", NAME], ["DSIG", junk]])],
  ["file-type", "font-table-meta", "woff2", woff2([["name", NAME], ["meta", junk]])],
  ["file-type", "font-metadata", "woff", woff(LONG, { meta: "<metadata>leak@example.com</metadata>" })],
  ["file-type", "font-metadata-woff2", "woff2", edited(woff2([["name", NAME]]), (b) => b.writeUInt32BE(1, 28))],
  ["file-type", "font-metadata-offset", "woff", edited(woff(LONG), (b) => b.writeUInt32BE(1, 24))],
  ["file-type", "font-no-name", "ttf", sfnt([["prep", junk]])],
  ["file-type", "font-table-twice", "ttf", sfnt([["name", NAME], ["prep", junk], ["prep", junk]])],
  ["file-type", "font-name-format", "ttf", sfnt([["name", edited(NAME, (b) => b.writeUInt16BE(2, 0))]])],
  ["file-type", "font-tail", "ttf", Buffer.concat([sfnt([["name", NAME]]), junk])],
  ["file-type", "font-padding", "ttf", edited(sfnt([["name", NAME], ["cvt ", Buffer.from([1])]]), (b) => (b[b.length - 1] = 1))],
  ["file-type", "font-gap", "ttf", edited(sfnt([["prep", junk], ["name", NAME]]), (b) => b.write("cvt ", 12, "latin1") && b.writeUInt32BE(0, 24))],
  ["file-type", "font-deflate-tail", "woff", woff(LONG, { tail: junk })],
  ["file-type", "font-brotli-tail", "woff2", woff2([["name", NAME]], { tail: junk })],
  ["email", "font-name", "ttf", sfnt([["name", nameTable(["Rubik", "leak@example.com"])]])],
  ["email", "font-name-latin", "ttf", sfnt([["name", nameTable(["leak@example.com"], { platform: 1 })]])],
  ["email", "font-language-tag", "ttf", sfnt([["name", nameTable(["Rubik"], { langTags: ["leak@example.com"] })]])],
  ["loyalfans-host", "font-bytes", "ttf", sfnt([["name", NAME], ["prep", Buffer.from("www.loyalfans.com")]])],
  ["loyalfans-host", "font-bytes-odd", "ttf", sfnt([["name", NAME], ["prep", Buffer.concat([Buffer.alloc(1), WIDE("www.loyalfans.com")])]])],
  ["identity", "font-bytes-wide", "ttf", sfnt([["name", NAME], ["prep", WIDE("Planted Person")]])],
];
