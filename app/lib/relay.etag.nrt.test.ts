import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "@/lib/identityReset";
import { relay } from "@/lib/relay";

function hdr(init: RequestInit | undefined, name: string): string | null {
  return new Headers(init?.headers).get(name);
}

describe("relay conditional ETag / 304 (NRT)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    runIdentityResets();
  });

  it("sends If-None-Match on repeat GETs and returns the cached reference on 304", async () => {
    const payload = { counts: { a1: { unread: 2, owe_reply: 1 } } };
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (hdr(init, "If-None-Match") === 'W/"abc123"') {
        return new Response(null, { status: 304, headers: { ETag: 'W/"abc123"' } });
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { ETag: 'W/"abc123"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = await relay.get<typeof payload>("/admin/accounts/roster-counts");
    const second = await relay.get<typeof payload>("/admin/accounts/roster-counts");

    expect(first).toEqual(payload);
    expect(second).toBe(first);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(hdr(fetchMock.mock.calls[0][1], "If-None-Match")).toBeNull();
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBe('W/"abc123"');
  });

  it("isolates ETag entries by X-Account-Id, X-Employee-Id and X-Cell-Id", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const aid = hdr(init, "X-Account-Id") ?? "";
      const eid = hdr(init, "X-Employee-Id") ?? "";
      const cid = hdr(init, "X-Cell-Id") ?? "";
      const tag = `W/"${aid}-${eid}-${cid}"`;
      if (hdr(init, "If-None-Match") === tag) {
        return new Response(null, { status: 304, headers: { ETag: tag } });
      }
      return new Response(JSON.stringify({ aid, eid, cid }), { status: 200, headers: { ETag: tag } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const a = await relay.get("/api/of/v2/scheduled-sends", { accountId: "100" });
    const b = await relay.get("/api/of/v2/scheduled-sends", { accountId: "200" });
    const emp = await relay.get("/api/of/v2/scheduled-sends", { accountId: "100", employeeId: 7 });
    const cell = await relay.get("/api/of/v2/scheduled-sends", { accountId: "100", cellId: "c2" });

    expect(await relay.get("/api/of/v2/scheduled-sends", { accountId: "100" })).toBe(a);
    expect(await relay.get("/api/of/v2/scheduled-sends", { accountId: "200" })).toBe(b);
    expect(await relay.get("/api/of/v2/scheduled-sends", { accountId: "100", employeeId: 7 })).toBe(emp);
    expect(await relay.get("/api/of/v2/scheduled-sends", { accountId: "100", cellId: "c2" })).toBe(cell);
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBeNull();
  });

  it("updates cached body on a new 200 and clears on identity reset", async () => {
    let version = 1;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const tag = `W/"v${version}"`;
      if (hdr(init, "If-None-Match") === tag) return new Response(null, { status: 304, headers: { ETag: tag } });
      return new Response(JSON.stringify({ version }), { status: 200, headers: { ETag: tag } });
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await relay.get("/admin/employees")).toEqual({ version: 1 });
    version = 2;
    expect(await relay.get("/admin/employees")).toEqual({ version: 2 });
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBe('W/"v1"');

    runIdentityResets();
    expect(await relay.get("/admin/employees")).toEqual({ version: 2 });
    expect(hdr(fetchMock.mock.calls[2][1], "If-None-Match")).toBeNull();
  });

  it("retries unconditionally if identity resets while a conditional GET is in flight", async () => {
    let release!: (r: Response) => void;
    let calls = 0;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      calls += 1;
      if (calls === 1) return new Response(JSON.stringify({ who: "old" }), { status: 200, headers: { ETag: 'W/"old"' } });
      if (calls === 2) return new Promise<Response>((r) => { release = r; });
      expect(hdr(init, "If-None-Match")).toBeNull();
      return new Response(JSON.stringify({ who: "new" }), { status: 200, headers: { ETag: 'W/"new"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await relay.get("/admin/settings/applied")).toEqual({ who: "old" });
    const pending = relay.get("/admin/settings/applied");
    runIdentityResets();
    release(new Response(null, { status: 304, headers: { ETag: 'W/"old"' } }));
    expect(await pending).toEqual({ who: "new" });
    expect(calls).toBe(3);
  });
});
