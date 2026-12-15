export interface ZipEntry {
  name: string;
  data: Uint8Array | string;
}

const UTF8 = new TextEncoder();

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[i] = c >>> 0;
  }
  return table;
})();

export function crc32(input: Uint8Array | string): number {
  const bytes = typeof input === "string" ? UTF8.encode(input) : input;
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) {
    crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export async function crc32Async(bytes: Uint8Array, chunkBytes = 256 * 1024): Promise<number> {
  let crc = 0xffffffff;
  for (let off = 0; off < bytes.length; off += chunkBytes) {
    const end = Math.min(bytes.length, off + chunkBytes);
    for (let i = off; i < end; i++) {
      crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
    }
    if (end < bytes.length) {
      await new Promise<void>((resolve) => setTimeout(resolve, 0));
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function dosTimeDate(d: Date): { time: number; date: number } {
  const year = Math.max(1980, Math.min(2107, d.getUTCFullYear()));
  const date = ((year - 1980) << 9) | ((d.getUTCMonth() + 1) << 5) | d.getUTCDate();
  const time = (d.getUTCHours() << 11) | (d.getUTCMinutes() << 5) | (d.getUTCSeconds() >> 1);
  return { time, date };
}

const MAX_UINT16 = 0xffff;
const MAX_UINT32 = 0xffffffff;

export function buildZip(entries: readonly ZipEntry[], date = new Date()): Uint8Array<ArrayBuffer> {
  if (entries.length > MAX_UINT16) {
    throw new RangeError(`ZIP32 supports at most ${MAX_UINT16} entries`);
  }

  const { time, date: dosDate } = dosTimeDate(date);
  const prepared: { nameBytes: Uint8Array; dataBytes: Uint8Array; crc: number; offset: number }[] = [];

  let localSize = 0;
  let cdSize = 0;
  for (const entry of entries) {
    const nameBytes = UTF8.encode(entry.name);
    if (nameBytes.byteLength > MAX_UINT16) {
      throw new RangeError(`ZIP32 filename exceeds ${MAX_UINT16} bytes`);
    }
    const dataBytes = typeof entry.data === "string" ? UTF8.encode(entry.data) : entry.data;
    if (dataBytes.byteLength > MAX_UINT32) {
      throw new RangeError(`ZIP32 entry exceeds ${MAX_UINT32} bytes`);
    }
    const nextLocalSize = localSize + 30 + nameBytes.byteLength + dataBytes.byteLength;
    const nextCdSize = cdSize + 46 + nameBytes.byteLength;
    if (localSize > MAX_UINT32 || nextLocalSize > MAX_UINT32) {
      throw new RangeError(`ZIP32 offset exceeds ${MAX_UINT32} bytes`);
    }
    if (nextCdSize > MAX_UINT32) {
      throw new RangeError(`ZIP32 central directory exceeds ${MAX_UINT32} bytes`);
    }
    prepared.push({ nameBytes, dataBytes, crc: crc32(dataBytes), offset: localSize });
    localSize = nextLocalSize;
    cdSize = nextCdSize;
  }

  const buf = new ArrayBuffer(localSize + cdSize + 22);
  const out = new Uint8Array(buf);
  const view = new DataView(buf);

  let pos = 0;
  for (const item of prepared) {
    view.setUint32(pos, 0x04034b50, true);
    view.setUint16(pos + 4, 20, true);
    view.setUint16(pos + 6, 0x0800, true);
    view.setUint16(pos + 8, 0, true);
    view.setUint16(pos + 10, time, true);
    view.setUint16(pos + 12, dosDate, true);
    view.setUint32(pos + 14, item.crc, true);
    view.setUint32(pos + 18, item.dataBytes.byteLength, true);
    view.setUint32(pos + 22, item.dataBytes.byteLength, true);
    view.setUint16(pos + 26, item.nameBytes.byteLength, true);
    view.setUint16(pos + 28, 0, true);
    pos += 30;
    out.set(item.nameBytes, pos);
    pos += item.nameBytes.byteLength;
    out.set(item.dataBytes, pos);
    pos += item.dataBytes.byteLength;
  }

  const cdOffset = pos;
  for (const item of prepared) {
    view.setUint32(pos, 0x02014b50, true);
    view.setUint16(pos + 4, 20, true);
    view.setUint16(pos + 6, 20, true);
    view.setUint16(pos + 8, 0x0800, true);
    view.setUint16(pos + 10, 0, true);
    view.setUint16(pos + 12, time, true);
    view.setUint16(pos + 14, dosDate, true);
    view.setUint32(pos + 16, item.crc, true);
    view.setUint32(pos + 20, item.dataBytes.byteLength, true);
    view.setUint32(pos + 24, item.dataBytes.byteLength, true);
    view.setUint16(pos + 28, item.nameBytes.byteLength, true);
    view.setUint16(pos + 30, 0, true);
    view.setUint16(pos + 32, 0, true);
    view.setUint16(pos + 34, 0, true);
    view.setUint16(pos + 36, 0, true);
    view.setUint32(pos + 38, 0, true);
    view.setUint32(pos + 42, item.offset, true);
    pos += 46;
    out.set(item.nameBytes, pos);
    pos += item.nameBytes.byteLength;
  }

  view.setUint32(pos, 0x06054b50, true);
  view.setUint16(pos + 4, 0, true);
  view.setUint16(pos + 6, 0, true);
  view.setUint16(pos + 8, prepared.length, true);
  view.setUint16(pos + 10, prepared.length, true);
  view.setUint32(pos + 12, cdSize, true);
  view.setUint32(pos + 16, cdOffset, true);
  view.setUint16(pos + 20, 0, true);

  return out;
}

export async function buildZipBlob(entries: readonly ZipEntry[], date = new Date()): Promise<Blob> {
  if (entries.length > MAX_UINT16) {
    throw new RangeError(`ZIP32 supports at most ${MAX_UINT16} entries`);
  }

  const { time, date: dosDate } = dosTimeDate(date);
  const parts: BlobPart[] = [];
  const cdItems: { nameBytes: Uint8Array; size: number; crc: number; offset: number }[] = [];

  let localSize = 0;
  let cdSize = 0;
  for (const entry of entries) {
    const nameBytes = UTF8.encode(entry.name);
    if (nameBytes.byteLength > MAX_UINT16) {
      throw new RangeError(`ZIP32 filename exceeds ${MAX_UINT16} bytes`);
    }
    const dataBytes = typeof entry.data === "string" ? UTF8.encode(entry.data) : entry.data;
    if (dataBytes.byteLength > MAX_UINT32) {
      throw new RangeError(`ZIP32 entry exceeds ${MAX_UINT32} bytes`);
    }
    const nextLocalSize = localSize + 30 + nameBytes.byteLength + dataBytes.byteLength;
    const nextCdSize = cdSize + 46 + nameBytes.byteLength;
    if (localSize > MAX_UINT32 || nextLocalSize > MAX_UINT32) {
      throw new RangeError(`ZIP32 offset exceeds ${MAX_UINT32} bytes`);
    }
    if (nextCdSize > MAX_UINT32) {
      throw new RangeError(`ZIP32 central directory exceeds ${MAX_UINT32} bytes`);
    }
    const crc = await crc32Async(dataBytes);
    const headerBuf = new ArrayBuffer(30 + nameBytes.byteLength);
    const view = new DataView(headerBuf);
    view.setUint32(0, 0x04034b50, true);
    view.setUint16(4, 20, true);
    view.setUint16(6, 0x0800, true);
    view.setUint16(8, 0, true);
    view.setUint16(10, time, true);
    view.setUint16(12, dosDate, true);
    view.setUint32(14, crc, true);
    view.setUint32(18, dataBytes.byteLength, true);
    view.setUint32(22, dataBytes.byteLength, true);
    view.setUint16(26, nameBytes.byteLength, true);
    view.setUint16(28, 0, true);
    new Uint8Array(headerBuf, 30).set(nameBytes);
    const partBytes: Uint8Array<ArrayBuffer> = dataBytes.buffer instanceof ArrayBuffer
      ? new Uint8Array(dataBytes.buffer, dataBytes.byteOffset, dataBytes.byteLength)
      : new Uint8Array(dataBytes);
    parts.push(new Uint8Array(headerBuf), partBytes);
    cdItems.push({ nameBytes, size: dataBytes.byteLength, crc, offset: localSize });
    localSize = nextLocalSize;
    cdSize = nextCdSize;
  }

  const tailBuf = new ArrayBuffer(cdSize + 22);
  const tailOut = new Uint8Array(tailBuf);
  const tailView = new DataView(tailBuf);
  let pos = 0;
  for (const item of cdItems) {
    tailView.setUint32(pos, 0x02014b50, true);
    tailView.setUint16(pos + 4, 20, true);
    tailView.setUint16(pos + 6, 20, true);
    tailView.setUint16(pos + 8, 0x0800, true);
    tailView.setUint16(pos + 10, 0, true);
    tailView.setUint16(pos + 12, time, true);
    tailView.setUint16(pos + 14, dosDate, true);
    tailView.setUint32(pos + 16, item.crc, true);
    tailView.setUint32(pos + 20, item.size, true);
    tailView.setUint32(pos + 24, item.size, true);
    tailView.setUint16(pos + 28, item.nameBytes.byteLength, true);
    tailView.setUint16(pos + 30, 0, true);
    tailView.setUint16(pos + 32, 0, true);
    tailView.setUint16(pos + 34, 0, true);
    tailView.setUint16(pos + 36, 0, true);
    tailView.setUint32(pos + 38, 0, true);
    tailView.setUint32(pos + 42, item.offset, true);
    pos += 46;
    tailOut.set(item.nameBytes, pos);
    pos += item.nameBytes.byteLength;
  }

  tailView.setUint32(pos, 0x06054b50, true);
  tailView.setUint16(pos + 4, 0, true);
  tailView.setUint16(pos + 6, 0, true);
  tailView.setUint16(pos + 8, cdItems.length, true);
  tailView.setUint16(pos + 10, cdItems.length, true);
  tailView.setUint32(pos + 12, cdSize, true);
  tailView.setUint32(pos + 16, localSize, true);
  tailView.setUint16(pos + 20, 0, true);
  parts.push(tailOut);

  return new Blob(parts, { type: "application/zip" });
}
