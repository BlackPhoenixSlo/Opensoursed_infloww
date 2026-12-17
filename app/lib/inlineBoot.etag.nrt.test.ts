import { afterEach, describe, expect, it, vi } from "vitest";

import { runIdentityResets } from "@/lib/identityReset";
import { clearInline, seedInline } from "@/lib/inlineBoot";
import { startInline } from "@/lib/inlineBoot.server";
import { relay } from "@/lib/relay";
import { forgetScreenBundles, prefetchScreen } from "@/lib/screenBundle";
import type { Screen } from "@/lib/screenKey";

function hdr(init: RequestInit | undefined, name: string): string | null {
  return new Headers(init?.headers).get(name);
}

describe("inlineBoot and screen bundle ETag seeding (NRT)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    clearInline();
    forgetScreenBundles();
    runIdentityResets();
  });

  it("carries ETag through startInline -> seedInline -> relay.get so the follow-up sends If-None-Match and reuses on 304", async () => {
    const payload = { permissions: { role: "owner" } };
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (hdr(init, "If-None-Match") === 'W/"boot-tag-1"') {
        return new Response(null, { status: 304, headers: { ETag: 'W/"boot-tag-1"' } });
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { ETag: 'W/"boot-tag-1"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const inline = startInline(["/admin/settings/applied"], "chatterly_session=tok", "http://127.0.0.1:8787");
    expect(inline).not.toBeNull();
    seedInline(inline!);

    const first = await relay.get<typeof payload>("/admin/settings/applied");
    expect(first).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const second = await relay.get<typeof payload>("/admin/settings/applied");
    expect(second).toBe(first);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBe('W/"boot-tag-1"');
  });

  it("strips focus when caching /admin/screens/* ETags so resync with a focused Creator hits 304", async () => {
    const payload = { answers: [], asOf: 100 };
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (hdr(init, "If-None-Match") === 'W/"inbox-tag-1"') {
        return new Response(null, { status: 304, headers: { ETag: 'W/"inbox-tag-1"' } });
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { ETag: 'W/"inbox-tag-1"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = await relay.get("/admin/screens/inbox?cursor=0");
    const second = await relay.get("/admin/screens/inbox?cursor=0&focus=acc-1");
    expect(second).toBe(first);
    expect(hdr(fetchMock.mock.calls[1][1], "If-None-Match")).toBe('W/"inbox-tag-1"');
  });

  it("seeds per-read ETag from a screen bundle answer so a post-bundle direct GET hits 304", async () => {
    const fanBody = { custom_nickname: "VIP", script_name: null };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/admin/screens/chat")) {
        return new Response(JSON.stringify({
          answers: [{ accountId: null, read: "fan", body: fanBody, etag: 'W/"fan-sub-1"' }],
          asOf: 100,
          thumbs: [],
        }), { status: 200, headers: { ETag: 'W/"chat-screen-1"' } });
      }
      if (hdr(init, "If-None-Match") === 'W/"fan-sub-1"') {
        return new Response(null, { status: 304, headers: { ETag: 'W/"fan-sub-1"' } });
      }
      return new Response(JSON.stringify(fanBody), { status: 200, headers: { ETag: 'W/"fan-sub-1"' } });
    });
    vi.stubGlobal("fetch", fetchMock);

    const screen: Screen = { kind: "chat", accountId: "acc-1", fanId: "55", lacks: [] };
    await prefetchScreen(screen, (p) => relay.get(p));
    const { useScreen } = await import("@/lib/screenBundle");
    expect(typeof useScreen).toBe("function");
    const { renderHook } = await import("@testing-library/react");
    const h = renderHook(() => useScreen(screen));
    try {
      const fromBundle = await relay.get<typeof fanBody>("/admin/fans/acc-1/55");
      expect(fromBundle).toEqual(fanBody);
    } finally {
      h.unmount();
    }
    forgetScreenBundles();

    const direct = await relay.get<typeof fanBody>("/admin/fans/acc-1/55");
    expect(direct).toEqual(fanBody);
    const fanCall = fetchMock.mock.calls.find(([u]) => u === "/admin/fans/acc-1/55");
    expect(fanCall).toBeDefined();
    expect(hdr(fanCall![1], "If-None-Match")).toBe('W/"fan-sub-1"');
  });
});
