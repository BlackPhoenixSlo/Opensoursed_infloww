import path from "node:path";
import zlib from "node:zlib";

const FONT_EXTS = new Set(["woff2", "woff", "ttf", "otf"]);
const SFNT = new Set([0x00010000, 0x74727565, 0x4f54544f]);
const WOFF2_TAGS = "cmapheadhheahmtxmaxpnameOS/2postcvt fpgmglyflocaprepCFF VORGEBDTEBLCgasphdmxkernLTSHPCLTVDMXvheavmtxBASEGDEFGPOSGSUBEBSCJSTFMATHCBDTCBLCCOLRCPALSVG sbixacntavarbdatblocbslncvarfdscfeatfmtxfvargvarhstyjustlcarmortmorxopbdproptrakZapfSilfGlatGlocFeatSill".match(/.{4}/g);
const TABLES = new Set("cmap,head,hhea,hmtx,maxp,name,OS/2,post,cvt ,fpgm,glyf,loca,prep,CFF ,CFF2,VORG,gasp,hdmx,kern,LTSH,VDMX,vhea,vmtx,BASE,GDEF,GPOS,GSUB,JSTF,MATH,COLR,CPAL,fvar,gvar,avar,cvar,HVAR,MVAR,VVAR,STAT".split(","));
const MAX_TABLES = 64;
const MAX_OUT = 32 << 20;

export const isFontName = (name) => FONT_EXTS.has(path.extname(name).slice(1).toLowerCase());

const zeros = (buf, from, to) => buf.subarray(from, to).every((b) => b === 0);

function tiled(buf, start, blocks) {
  let at = start;
  for (const { offset, length } of [...blocks].sort((a, b) => a.offset - b.offset)) {
    if (!zeros(buf, at, offset) || offset + length > buf.length) return false;
    at = offset + length;
  }
  return zeros(buf, at, buf.length);
}

function sfnt(buf) {
  if (buf.length < 12 || !SFNT.has(buf.readUInt32BE(0))) return null;
  const n = buf.readUInt16BE(4);
  const dirEnd = 12 + 16 * n;
  if (!n || n > MAX_TABLES || dirEnd > buf.length) return null;
  const tables = [];
  for (let i = 0; i < n; i++) {
    const o = 12 + 16 * i;
    const tag = buf.toString("latin1", o, o + 4);
    const offset = buf.readUInt32BE(o + 8);
    const length = buf.readUInt32BE(o + 12);
    tables.push({ tag, offset, length });
  }
  if (!tiled(buf, dirEnd, tables)) return null;
  return tables.map((t) => ({ tag: t.tag, data: buf.subarray(t.offset, t.offset + t.length) }));
}

const unzip = (method, data, size) => {
  const { buffer, engine } = method(data, { maxOutputLength: Math.max(size, 1), info: true });
  if (buffer.length !== size || engine.bytesWritten !== data.length) throw new Error("size");
  return buffer;
};

function woff(buf) {
  if (buf.length < 44 || buf.readUInt32BE(8) !== buf.length || buf.readUInt16BE(14) !== 0) return null;
  const n = buf.readUInt16BE(12);
  const extra = [24, 28, 32, 36, 40].some((o) => buf.readUInt32BE(o));
  const dirEnd = 44 + 20 * n;
  if (!n || n > MAX_TABLES || dirEnd > buf.length || extra) return null;
  const blocks = [];
  const tables = [];
  for (let i = 0; i < n; i++) {
    const o = 44 + 20 * i;
    const tag = buf.toString("latin1", o, o + 4);
    const offset = buf.readUInt32BE(o + 4);
    const comp = buf.readUInt32BE(o + 8);
    const orig = buf.readUInt32BE(o + 12);
    if (comp > orig || orig > MAX_OUT || offset + comp > buf.length) return null;
    const data = buf.subarray(offset, offset + comp);
    tables.push({ tag, data: comp < orig ? unzip(zlib.inflateSync, data, orig) : data });
    blocks.push({ offset, length: comp });
  }
  return tiled(buf, dirEnd, blocks) ? tables : null;
}

function base128(buf, pos) {
  let v = 0;
  for (let i = 0; i < 5 && pos.i < buf.length; i++) {
    const b = buf[pos.i++];
    if (i === 0 && b === 0x80) return -1;
    v = v * 128 + (b & 0x7f);
    if (v > 0xffffffff) return -1;
    if (!(b & 0x80)) return v;
  }
  return -1;
}

function woff2(buf) {
  if (buf.length < 48 || buf.readUInt32BE(8) !== buf.length || buf.readUInt16BE(14) !== 0 || buf.readUInt32BE(4) === 0x74746366) return null;
  const n = buf.readUInt16BE(12);
  const compressed = buf.readUInt32BE(20);
  const extra = [28, 32, 36, 40, 44].some((o) => buf.readUInt32BE(o));
  if (!n || n > MAX_TABLES || extra) return null;
  const pos = { i: 48 };
  const dir = [];
  for (let i = 0; i < n; i++) {
    if (pos.i >= buf.length) return null;
    const flags = buf[pos.i++];
    let tag = WOFF2_TAGS[flags & 0x3f];
    if ((flags & 0x3f) === 63) {
      if (pos.i + 4 > buf.length) return null;
      tag = buf.toString("latin1", pos.i, (pos.i += 4));
    }
    const orig = base128(buf, pos);
    const version = flags >> 6;
    const transformed = tag === "glyf" || tag === "loca" ? version === 0 : version !== 0;
    const length = transformed ? base128(buf, pos) : orig;
    if (orig < 0 || length < 0) return null;
    dir.push({ tag, length });
  }
  const total = dir.reduce((s, t) => s + t.length, 0);
  if (total > MAX_OUT || pos.i + compressed > buf.length) return null;
  const out = unzip(zlib.brotliDecompressSync, buf.subarray(pos.i, pos.i + compressed), total);
  let at = 0;
  const tables = dir.map((t) => ({ tag: t.tag, data: out.subarray(at, (at += t.length)) }));
  return tiled(buf, pos.i, [{ offset: pos.i, length: compressed }]) ? tables : null;
}

const utf16be = (b) => Buffer.from(b.subarray(0, b.length & ~1)).swap16().toString("utf16le");

function nameStrings(data) {
  if (data.length < 6) return null;
  const format = data.readUInt16BE(0);
  const count = data.readUInt16BE(2);
  const storage = data.readUInt16BE(4);
  let end = 6 + 12 * count;
  if (format > 1 || end > data.length) return null;
  const out = [];
  const read = (offset, length, wide) => {
    if (storage + offset + length > data.length) return false;
    const raw = data.subarray(storage + offset, storage + offset + length);
    out.push(wide ? utf16be(raw) : raw.toString("latin1"));
    return true;
  };
  for (let i = 0; i < count; i++) {
    const o = 6 + 12 * i;
    const platform = data.readUInt16BE(o);
    if (!read(data.readUInt16BE(o + 10), data.readUInt16BE(o + 8), platform === 0 || platform === 3)) return null;
  }
  if (format === 1) {
    if (end + 2 > data.length) return null;
    const tags = data.readUInt16BE(end);
    end += 2;
    if (end + 4 * tags > data.length) return null;
    for (let i = 0; i < tags; i++) if (!read(data.readUInt16BE(end + 4 * i + 2), data.readUInt16BE(end + 4 * i), true)) return null;
  }
  return out;
}

export function readFont(name, buf) {
  if (!isFontName(name) || buf.length < 4) return null;
  let tables;
  try {
    const sig = buf.toString("latin1", 0, 4);
    tables = sig === "wOF2" ? woff2(buf) : sig === "wOFF" ? woff(buf) : sfnt(buf);
  } catch {
    return null;
  }
  if (!tables?.every((t) => TABLES.has(t.tag))) return null;
  const named = tables.filter((t) => t.tag === "name");
  if (new Set(tables.map((t) => t.tag)).size !== tables.length || named.length !== 1) return null;
  const names = nameStrings(named[0].data);
  return names && { names, tables: tables.map((t) => t.data) };
}

export { TABLES, WOFF2_TAGS, base128, nameStrings };
