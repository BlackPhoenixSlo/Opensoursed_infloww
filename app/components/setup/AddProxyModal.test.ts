import { describe, expect, it } from "vitest";

import { EMPTY_DRAFT, draftBody, draftLabel, draftProblem, editDraft, type DraftProblem, type ProxyDraft } from "./AddProxyModal";

const OK: ProxyDraft = { ...EMPTY_DRAFT, scheme: "http", host: "1.2.3.4", port: "8080" };
const NAMED: ProxyDraft = { ...OK, label: "x", labelEdited: true };

describe("draftLabel", () => {
  it.each<[ProxyDraft, string]>([
    [EMPTY_DRAFT, ""],
    [OK, "1.2.3.4:8080"],
    [{ ...OK, host: "  1.2.3.4 " }, "1.2.3.4:8080"],
    [{ ...OK, host: "  " }, ""],
    [{ ...OK, port: "" }, ""],
    [{ ...OK, label: "typed", labelEdited: false }, "1.2.3.4:8080"],
    [{ ...OK, label: " mine ", labelEdited: true }, " mine "],
    [{ ...OK, label: "", labelEdited: true }, ""],
  ])("%j -> %j", (d, want) => {
    expect(draftLabel(d)).toBe(want);
  });
});

describe("draftProblem", () => {
  const TAKEN = ["1.2.3.4:9090", "Proxy-A"];

  it.each<[ProxyDraft, string[] | null, DraftProblem | null]>([
    [OK, null, { kind: "loading", text: "Proxy list has not loaded yet" }],
    [EMPTY_DRAFT, null, { kind: "loading", text: "Proxy list has not loaded yet" }],
    [EMPTY_DRAFT, [], { kind: "invalid", text: "Fill in Proxy label" }],
    [{ ...OK, label: "  ", labelEdited: true }, [], { kind: "invalid", text: "Fill in Proxy label" }],
    [{ ...OK, scheme: "" }, [], { kind: "invalid", text: "Choose a Type" }],
    [{ ...NAMED, host: " " }, [], { kind: "invalid", text: "Fill in IP address" }],
    [{ ...NAMED, port: "" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "0" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "00" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "abc" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "-1" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "1.5" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "65536" }, [], { kind: "invalid", text: "Port must be 1–65535" }],
    [{ ...OK, port: "1" }, [], null],
    [{ ...OK, port: "65535" }, [], null],
    [{ ...OK, port: "1e3" }, [], null],
    [{ ...OK, port: "9090" }, TAKEN, { kind: "duplicate", text: 'A proxy named "1.2.3.4:9090" already exists' }],
    [{ ...OK, label: " Proxy-A ", labelEdited: true }, TAKEN, { kind: "duplicate", text: 'A proxy named "Proxy-A" already exists' }],
    [{ ...OK, label: "proxy-a", labelEdited: true }, TAKEN, null],
    [OK, TAKEN, null],
    [OK, [], null],
  ])("%j taken %j -> %j", (d, taken, want) => {
    expect(draftProblem(d, taken)).toEqual(want);
  });
});

describe("editDraft", () => {
  const src = { label: "P", host: "1.2.3.4", port: 8080 };
  it.each([
    ["http", "http"], ["https", "https"], ["socks5", "socks5"], ["socks4", ""], ["", ""],
  ] as const)("stored scheme %j edits as %j", (stored, want) => {
    const d = editDraft({ ...src, scheme: stored });
    expect(d.scheme).toBe(want);
    if (!want) expect(draftProblem(d, [])).toEqual({ kind: "invalid", text: "Choose a Type" });
  });
});

describe("draftBody", () => {
  it.each([
    [{ label: "P", scheme: "socks5", host: "1.2.3.4", port: 8080, username: "u", password: "pw", notes: "n" }],
    [{ label: "P", scheme: "http", host: "h", port: 1, username: null, password: null, notes: "" }],
  ] as const)("round-trips stored proxy %j through editDraft", (src) => {
    expect(draftBody(editDraft(src), src.label)).toEqual(src);
  });

  it("trims and nulls blank fields", () => {
    const d = { ...EMPTY_DRAFT, scheme: "http" as const, host: " h ", port: "80", username: "  ", notes: " x " };
    expect(draftBody(d, "L")).toEqual({ label: "L", scheme: "http", host: "h", port: 80, username: null, password: null, notes: "x" });
  });
});
