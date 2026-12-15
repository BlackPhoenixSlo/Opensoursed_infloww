import { describe, expect, it } from "vitest";

import { buildZip, buildZipBlob, crc32, crc32Async } from "./zipStore";

interface ParsedEntry {
  name: string;
  data: Uint8Array;
  crc: number;
  method: number;
  flags: number;
}

function parseZip(bytes: Uint8Array): ParsedEntry[] {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const dec = new TextDecoder("utf-8");

  let eocd = -1;
  for (let i = bytes.byteLength - 22; i >= 0; i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  expect(eocd).toBeGreaterThanOrEqual(0);

  const diskEntries = view.getUint16(eocd + 8, true);
  const totalEntries = view.getUint16(eocd + 10, true);
  const cdSize = view.getUint32(eocd + 12, true);
  const cdOffset = view.getUint32(eocd + 16, true);
  expect(diskEntries).toBe(totalEntries);
  expect(cdOffset + cdSize).toBe(eocd);

  const out: ParsedEntry[] = [];
  let pos = cdOffset;
  for (let i = 0; i < totalEntries; i++) {
    expect(view.getUint32(pos, true)).toBe(0x02014b50);
    const flags = view.getUint16(pos + 8, true);
    const method = view.getUint16(pos + 10, true);
    const crc = view.getUint32(pos + 16, true);
    const compSize = view.getUint32(pos + 20, true);
    const uncompSize = view.getUint32(pos + 24, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localOffset = view.getUint32(pos + 42, true);
    const cdName = dec.decode(bytes.subarray(pos + 46, pos + 46 + nameLen));
    expect(compSize).toBe(uncompSize);

    expect(view.getUint32(localOffset, true)).toBe(0x04034b50);
    expect(view.getUint16(localOffset + 6, true)).toBe(flags);
    expect(view.getUint16(localOffset + 8, true)).toBe(method);
    expect(view.getUint32(localOffset + 14, true)).toBe(crc);
    expect(view.getUint32(localOffset + 18, true)).toBe(compSize);
    expect(view.getUint32(localOffset + 22, true)).toBe(uncompSize);
    const localNameLen = view.getUint16(localOffset + 26, true);
    const localExtraLen = view.getUint16(localOffset + 28, true);
    const localName = dec.decode(bytes.subarray(localOffset + 30, localOffset + 30 + localNameLen));
    expect(localName).toBe(cdName);

    const dataStart = localOffset + 30 + localNameLen + localExtraLen;
    const data = bytes.subarray(dataStart, dataStart + compSize);
    expect(crc32(data)).toBe(crc);

    out.push({ name: cdName, data, crc, method, flags });
    pos += 46 + nameLen + extraLen + commentLen;
  }
  expect(pos).toBe(cdOffset + cdSize);
  return out;
}

describe("crc32", () => {
  it.each<[string, string | Uint8Array, number]>([
    ["empty string", "", 0x00000000],
    ["standard check vector", "123456789", 0xcbf43926],
    ["hello", "hello", 0x3610a686],
    ["raw bytes", new Uint8Array([0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39]), 0xcbf43926],
  ])("%s", (_label, input, want) => {
    expect(crc32(input)).toBe(want);
  });
});

describe("buildZip", () => {
  it("packs multiple CSV files into a valid store-only ZIP archive", () => {
    const zip = buildZip(
      [
        { name: "creator_months.csv", data: "creator,month,total\nAlice,2026-12,100\n" },
        { name: "chatter_months.csv", data: "chatter,month,total\nBob,2026-12,50\n" },
        { name: "sales.csv", data: "id,kind,amount\n1,tip,25\n" },
      ],
      new Date(Date.UTC(2026, 11, 15, 14, 30, 0)),
    );

    const parsed = parseZip(zip);
    const dec = new TextDecoder("utf-8");
    expect(parsed.map((e) => e.name)).toEqual(["creator_months.csv", "chatter_months.csv", "sales.csv"]);
    expect(parsed.map((e) => dec.decode(e.data))).toEqual([
      "creator,month,total\nAlice,2026-12,100\n",
      "chatter,month,total\nBob,2026-12,50\n",
      "id,kind,amount\n1,tip,25\n",
    ]);
    for (const e of parsed) {
      expect(e.method).toBe(0);
      expect(e.flags).toBe(0x0800);
    }
  });

  it("handles empty entry list and UTF-8 filenames/content", () => {
    expect(parseZip(buildZip([]))).toEqual([]);

    const zip = buildZip([{ name: "café.csv", data: "name\nCrème\n" }]);
    const parsed = parseZip(zip);
    expect(parsed).toHaveLength(1);
    expect(parsed[0].name).toBe("café.csv");
    expect(new TextDecoder("utf-8").decode(parsed[0].data)).toBe("name\nCrème\n");
  });

  it("throws RangeError when ZIP32 bounds are exceeded", () => {
    expect(() => buildZip([{ name: "a".repeat(65536), data: "" }])).toThrow(RangeError);
    expect(() => buildZip({ length: 65536 } as unknown as readonly { name: string; data: string }[])).toThrow(
      RangeError,
    );
  });

  it("buildZipBlob matches buildZip byte-for-byte and crc32Async matches crc32 across chunks", async () => {
    const fixedDate = new Date(Date.UTC(2026, 11, 15, 14, 30, 0));
    const entries = [
      { name: "creator_months.csv", data: "creator,month,total\nAlice,2026-12,100\n" },
      { name: "sales.csv", data: "row\n".repeat(2000) },
    ];
    const syncBytes = buildZip(entries, fixedDate);
    const blob = await buildZipBlob(entries, fixedDate);
    const asyncBytes = new Uint8Array(await blob.arrayBuffer());
    expect(asyncBytes).toEqual(syncBytes);
    expect(parseZip(asyncBytes).map((e) => e.name)).toEqual(["creator_months.csv", "sales.csv"]);

    const payload = new TextEncoder().encode("0123456789abcdef".repeat(200));
    expect(await crc32Async(payload, 256)).toBe(crc32(payload));
  });
});
