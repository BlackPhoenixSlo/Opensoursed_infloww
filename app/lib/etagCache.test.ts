import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  MAX_ETAG_ENTRY_BYTES, MAX_ETAG_TOTAL_BYTES, clearScopedEtagCache,
  scopedEtagBytes, scopedEtagGet, scopedEtagKey, scopedEtagSet,
} from "./etagCache";
import { relay } from "./relay";

describe("scopedEtagCache", () => {
  beforeEach(() => {
    clearScopedEtagCache();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    clearScopedEtagCache();
  });

  it("isolates keys by account, employee, and URL and evicts LRU beyond 128", () => {
    const h1 = new Headers({ "X-Account-Id": "a1" });
    const h2 = new Headers({ "X-Account-Id": "a2" });
    const h3 = new Headers({ "X-Account-Id": "a1", "X-Employee-Id": "7" });
    expect(scopedEtagKey(h1, "/api/of/v2/users/me")).not.toBe(scopedEtagKey(h2, "/api/of/v2/users/me"));
    expect(scopedEtagKey(h1, "/api/of/v2/users/me")).not.toBe(scopedEtagKey(h3, "/api/of/v2/users/me"));

    for (let i = 0; i < 130; i++) {
      scopedEtagSet(`k${i}`, `W/"${i}"`, `{"i":${i}}`);
    }
    expect(scopedEtagGet("k0")).toBeUndefined();
    expect(scopedEtagGet("k1")).toBeUndefined();
    expect(scopedEtagGet("k129")?.etag).toBe('W/"129"');
  });

  it("enforces total-byte cap with LRU eviction and drops oversized entries", () => {
    const chunk = "x".repeat(200_000);
    for (let i = 0; i < 12; i++) {
      if (i === 10) expect(scopedEtagGet("b0")).toBeDefined();
      scopedEtagSet(`b${i}`, `W/"${i}"`, chunk);
      expect(scopedEtagBytes()).toBeLessThanOrEqual(MAX_ETAG_TOTAL_BYTES);
    }
    expect(scopedEtagGet("b0")).toBeDefined();
    expect(scopedEtagGet("b1")).toBeUndefined();
    expect(scopedEtagGet("b11")).toBeDefined();

    const oversized = "y".repeat(MAX_ETAG_ENTRY_BYTES);
    scopedEtagSet("b11", 'W/"huge"', oversized);
    expect(scopedEtagGet("b11")).toBeUndefined();
    clearScopedEtagCache();
    expect(scopedEtagBytes()).toBe(0);
  });

  it("revalidates unscoped GETs in memory while server keeps Cache-Control: no-store", async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ employees: [{ id: 1 }] }), {
        status: 200,
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ETag: 'W/"emp1"' },
      }))
      .mockResolvedValueOnce(new Response(null, {
        status: 304,
        headers: { "Cache-Control": "no-store", ETag: 'W/"emp1"' },
      }));
    vi.stubGlobal("fetch", fetchMock);

    const r1 = await relay.get<{ employees: Array<{ id: number }> }>("/admin/employees");
    const r2 = await relay.get<{ employees: Array<{ id: number }> }>("/admin/employees");
    expect(r1).toEqual({ employees: [{ id: 1 }] });
    expect(r2).toEqual(r1);
    expect(fetchMock.mock.calls[1][1]?.cache).toBe("no-store");
    expect((fetchMock.mock.calls[1][1]?.headers as Headers).get("If-None-Match")).toBe('W/"emp1"');
  });

  it("sends If-None-Match on scoped GETs while keeping cache=no-store and resolves 304 from cache", async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ list: [{ id: 1 }] }), {
        status: 200,
        headers: { "Content-Type": "application/json", ETag: 'W/"abc123"' },
      }))
      .mockResolvedValueOnce(new Response(null, {
        status: 304,
        headers: { ETag: 'W/"abc123"' },
      }));
    vi.stubGlobal("fetch", fetchMock);

    const r1 = await relay.get<{ list: Array<{ id: number }> }>("/api/of/v2/users/notifications/money", { accountId: "acc1" });
    expect(r1).toEqual({ list: [{ id: 1 }] });
    expect(fetchMock.mock.calls[0][1]?.cache).toBe("no-store");
    expect((fetchMock.mock.calls[0][1]?.headers as Headers).get("If-None-Match")).toBeNull();

    const r2 = await relay.get<{ list: Array<{ id: number }> }>("/api/of/v2/users/notifications/money", { accountId: "acc1" });
    expect(r2).toEqual({ list: [{ id: 1 }] });
    expect(r2).not.toBe(r1);
    expect(fetchMock.mock.calls[1][1]?.cache).toBe("no-store");
    expect((fetchMock.mock.calls[1][1]?.headers as Headers).get("If-None-Match")).toBe('W/"abc123"');
  });

  it("clears scoped ETag cache on 401", async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: 1 }), {
        status: 200,
        headers: { "Content-Type": "application/json", ETag: 'W/"v1"' },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: 2 }), {
        status: 200,
        headers: { "Content-Type": "application/json", ETag: 'W/"v2"' },
      }));
    vi.stubGlobal("fetch", fetchMock);

    await relay.get("/api/of/v2/users/me", { accountId: "acc1" });
    await expect(relay.get("/api/of/v2/users/me", { accountId: "acc1" })).rejects.toThrow();
    await relay.get("/api/of/v2/users/me", { accountId: "acc1" });
    expect((fetchMock.mock.calls[2][1]?.headers as Headers).get("If-None-Match")).toBeNull();
  });
});
