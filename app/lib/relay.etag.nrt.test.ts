import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "@/lib/identityReset";
import { relay, resetCellGens } from "@/lib/relay";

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

  it("retries unconditionally if cell gen resets while a conditional GET is in flight", async () => {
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
    resetCellGens();
    release(new Response(null, { status: 304, headers: { ETag: 'W/"old"' } }));
    expect(await pending).toEqual({ who: "new" });
    expect(calls).toBe(3);
  });

  it("aborts an in-flight GET on identity reset instead of retrying or returning stale principal data", async () => {
    let release304!: (r: Response) => void;
    let release200!: (r: Response) => void;
    let calls = 0;
    const fetchMock = vi.fn(async () => {
      calls += 1;
      if (calls === 1) return new Response(JSON.stringify({ who: "old" }), { status: 200, headers: { ETag: 'W/"old"' } });
      if (calls === 2) return new Promise<Response>((r) => { release304 = r; });
      if (calls === 3) return new Promise<Response>((r) => { release200 = r; });
      return new Response(JSON.stringify({ who: "unexpected-retry" }), { status: 200, headers: { ETag: 'W/"retry"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await relay.get("/admin/settings/applied")).toEqual({ who: "old" });
    const pending304 = relay.get("/admin/settings/applied");
    const pending200 = relay.get("/admin/employees");
    runIdentityResets();
    release304(new Response(null, { status: 304, headers: { ETag: 'W/"old"' } }));
    release200(new Response(JSON.stringify({ who: "old-emp" }), { status: 200, headers: { ETag: 'W/"e1"' } }));

    await expect(pending304).rejects.toMatchObject({ name: "AbortError" });
    await expect(pending200).rejects.toMatchObject({ name: "AbortError" });
    expect(calls).toBe(3);
  });

  it("does not roll back a newer cached ETag when a delayed 304 arrives", async () => {
    let releaseDelayed!: (r: Response) => void;
    let calls = 0;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      calls += 1;
      if (calls === 1) return new Response(JSON.stringify({ v: 1 }), { status: 200, headers: { ETag: 'W/"v1"' } });
      if (calls === 2) return new Promise<Response>((r) => { releaseDelayed = r; });
      if (calls === 3) return new Response(JSON.stringify({ v: 2 }), { status: 200, headers: { ETag: 'W/"v2"' } });
      if (calls === 4) {
        expect(hdr(init, "If-None-Match")).toBeNull();
        return new Response(JSON.stringify({ v: 2 }), { status: 200, headers: { ETag: 'W/"v2"' } });
      }
      expect(hdr(init, "If-None-Match")).toBe('W/"v2"');
      return new Response(null, { status: 304, headers: { ETag: 'W/"v2"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await relay.get("/admin/accounts/roster-counts")).toEqual({ v: 1 });
    const delayed = relay.get("/admin/accounts/roster-counts");
    const fresh = relay.get("/admin/accounts/roster-counts");
    expect(await fresh).toEqual({ v: 2 });

    releaseDelayed(new Response(null, { status: 304, headers: { ETag: 'W/"v1"' } }));
    expect(await delayed).toEqual({ v: 2 });
    expect(await relay.get("/admin/accounts/roster-counts")).toEqual({ v: 2 });
  });

  it("skips caching oversized responses even when Content-Length is omitted", async () => {
    const big = { blob: "x".repeat(600 * 1024) };
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(big), {
      status: 200,
      headers: { ETag: 'W/"big"' },
    }));
    vi.stubGlobal("fetch", fetchMock);

    await relay.get("/admin/large");
    await relay.get("/admin/large");
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBeNull();
  });

  it("retires cached ETag on oversized or untagged 200 so a delayed 304 cannot restore stale data", async () => {
    const big = { blob: "x".repeat(600 * 1024) };
    let releaseDelayed!: (r: Response) => void;
    let calls = 0;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      calls += 1;
      if (calls === 1) return new Response(JSON.stringify({ v: 1 }), { status: 200, headers: { ETag: 'W/"v1"' } });
      if (calls === 2) return new Promise<Response>((r) => { releaseDelayed = r; });
      if (calls === 3) return new Response(JSON.stringify(big), { status: 200, headers: { ETag: 'W/"big"' } });
      expect(hdr(init, "If-None-Match")).toBeNull();
      return new Response(JSON.stringify({ v: 3 }), { status: 200, headers: { ETag: 'W/"v3"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await relay.get("/admin/retire")).toEqual({ v: 1 });
    const delayed = relay.get("/admin/retire");
    const bigRes = await relay.get("/admin/retire");
    expect(bigRes).toEqual(big);

    releaseDelayed(new Response(null, { status: 304, headers: { ETag: 'W/"v1"' } }));
    expect(await delayed).toEqual({ v: 3 });
  });

  it("enforces MAX_ETAG_BODY_BYTES using UTF-8 byte length rather than UTF-16 code units", async () => {
    const cjk = { text: "漢".repeat(250 * 1024) };
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(cjk), {
      status: 200,
      headers: { ETag: 'W/"cjk"' },
    }));
    vi.stubGlobal("fetch", fetchMock);

    await relay.get("/admin/cjk");
    await relay.get("/admin/cjk");
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBeNull();
  });

  it("does not clear the new session ETag cache when an old GET errors after identity reset", async () => {
    let releaseText!: (s: string) => void;
    let calls = 0;
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      calls += 1;
      if (calls === 1) {
        return {
          ok: false,
          status: 409,
          headers: new Headers(),
          text: () => new Promise<string>((r) => { releaseText = r; }),
        } as unknown as Response;
      }
      if (hdr(init, "If-None-Match") === 'W/"fresh"') {
        return new Response(null, { status: 304, headers: { ETag: 'W/"fresh"' } });
      }
      return new Response(JSON.stringify({ ok: 1 }), { status: 200, headers: { ETag: 'W/"fresh"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const oldReq = relay.get("/api/of/v2/chats/1", { accountId: "100" });
    await Promise.resolve();
    runIdentityResets();
    expect(await relay.get("/admin/employees")).toEqual({ ok: 1 });
    releaseText(JSON.stringify({ detail: { error: "stale_cell_gen" } }));
    await expect(oldReq).rejects.toMatchObject({ name: "AbortError" });

    await relay.get("/admin/employees");
    expect(hdr(fetchMock.mock.calls[2][1], "If-None-Match")).toBe('W/"fresh"');
  });

  it("aborts a queued background GET if identity resets before dispatch", async () => {
    const releases: ((r: Response) => void)[] = [];
    const fetchMock = vi.fn(async () => new Promise<Response>((r) => { releases.push(r); }));
    vi.stubGlobal("fetch", fetchMock);

    const inflight = [
      relay.get("/api/of/v2/users/list?ids=1", { accountId: "100", priority: "background" }),
      relay.get("/api/of/v2/users/list?ids=2", { accountId: "100", priority: "background" }),
    ];
    const queued = relay.get("/api/of/v2/users/list?ids=3", { accountId: "100", priority: "background" });
    await Promise.resolve();
    await Promise.resolve();
    const callsBeforeReset = fetchMock.mock.calls.length;

    runIdentityResets();
    for (const r of releases) r(new Response(JSON.stringify({}), { status: 200 }));

    for (const p of inflight) await expect(p).rejects.toMatchObject({ name: "AbortError" });
    await expect(queued).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock.mock.calls.length).toBe(callsBeforeReset);
  });
});
