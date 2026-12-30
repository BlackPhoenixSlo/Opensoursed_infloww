import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { MediaTile } from "@/components/chat/MediaTile";
import { resetActorRenewal } from "@/lib/actorRenew";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { cachedImg, imgIdentity, resetImgBlobs } from "@/lib/imgBlobs";

class IOStub {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords(): unknown[] {
    return [];
  }
}

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", IOStub);
});
afterEach(() => {
  cleanup();
  resetImgBlobs();
  vi.unstubAllGlobals();
  delete (URL as unknown as { createObjectURL?: unknown }).createObjectURL;
  delete (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL;
});

describe("MediaTile skeleton", () => {
  it("reserved-box: the skeleton reserves a min-height and uses no hard aspect ratio", () => {
    const { container } = render(
      <MediaTile
        proxiedUrl="https://cdn.test/a.jpg"
        eager={false}
        className="rounded-md border border-black/10"
      />,
    );

    const ph = container.firstElementChild as HTMLElement;
    expect(ph.tagName).toBe("DIV");
    expect(container.querySelector("img")).toBeNull();
    expect(ph.className).toMatch(/min-h-\[/);
    expect(ph.className).not.toContain("aspect-[4/5]");
  });

  it("reserved-box: once loaded, the image fills the box with object-cover", async () => {
    const blob = new Blob(["x"], { type: "image/jpeg" });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        headers: { get: () => null },
        blob: async () => blob,
      })),
    );
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => "blob:obj-1";
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = () => {};

    const { container } = render(
      <MediaTile
        proxiedUrl="https://cdn.test/b.jpg"
        eager
        alt="photo"
        className="rounded-md border border-black/10"
      />,
    );

    const img = await waitFor(() => {
      const el = container.querySelector("img");
      if (!el) throw new Error("img not yet rendered");
      return el as HTMLImageElement;
    });

    expect(img.getAttribute("src")).toBe("blob:obj-1");
    expect(img.className).toContain("object-cover");
    expect(img.className).not.toContain("aspect-[4/5]");
  });

  it("Cells: an actor 401 (sibling device logged out) renews oi_actor once and paints, not failed", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    const blob = new Blob(["x"], { type: "image/jpeg" });
    const painted = { ok: true, status: 200, headers: { get: () => null }, blob: async () => blob } as unknown as Response;
    let imgCalls = 0;
    const fetchSpy = vi.fn(async (u: string) => {
      if (u === "/auth/actor") return Response.json({ exp: 9e9 });
      return imgCalls++ ? painted : Response.json({ detail: { error: "actor_revoked" } }, { status: 401 });
    });
    vi.stubGlobal("fetch", fetchSpy);
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => "blob:renewed";
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = () => {};
    try {
      const { container } = render(<MediaTile proxiedUrl="/img?u=https%3A%2F%2Fcdn.test%2Fr.jpg" eager />);
      await waitFor(() => expect(container.querySelector("img")?.getAttribute("src")).toBe("blob:renewed"));
      expect(container.textContent).not.toContain("failed");
      expect(fetchSpy.mock.calls.map(([u]) => u)).toEqual(
        ["/auth/actor", "/img?u=https%3A%2F%2Fcdn.test%2Fr.jpg", "/img?u=https%3A%2F%2Fcdn.test%2Fr.jpg"]);
    } finally {
      meta.remove();
      resetCellFlagForTests();
      resetActorRenewal();
    }
  });

  it("revokes its blob: URL on unmount and reuses the cached Blob on remount without refetching", async () => {
    const blob = new Blob(["x"], { type: "image/jpeg" });
    const fetchSpy = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      blob: async () => blob,
    }));
    vi.stubGlobal("fetch", fetchSpy);
    let seq = 0;
    const revoke = vi.fn();
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => `blob:tile-${++seq}`;
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = revoke;

    const first = render(<MediaTile proxiedUrl="https://cdn.test/c.jpg" eager />);
    await waitFor(() => expect(first.container.querySelector("img")?.getAttribute("src")).toBe("blob:tile-1"));
    expect(revoke).not.toHaveBeenCalled();

    first.unmount();
    expect(revoke).toHaveBeenCalledWith("blob:tile-1");

    const second = render(<MediaTile proxiedUrl="https://cdn.test/c.jpg" eager />);
    await waitFor(() => expect(second.container.querySelector("img")?.getAttribute("src")).toBe("blob:tile-2"));
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    second.unmount();
    expect(revoke).toHaveBeenCalledWith("blob:tile-2");
  });

  it("NMP guard: displays a 200 no-store fallback once without caching it, then caches the next WebP on remount", async () => {
    const fallbackBlob = new Blob(["orig"], { type: "image/jpeg" });
    const webpBlob = new Blob(["webp"], { type: "image/webp" });
    let calls = 0;
    const fetchSpy = vi.fn(async () => {
      calls += 1;
      return calls === 1
        ? { ok: true, status: 200, headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "no-store" : null) }, blob: async () => fallbackBlob }
        : { ok: true, status: 200, headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "private, max-age=86400" : null) }, blob: async () => webpBlob };
    });
    vi.stubGlobal("fetch", fetchSpy);
    const created: Blob[] = [];
    (URL as unknown as { createObjectURL: (b: Blob) => string }).createObjectURL = (b: Blob) => {
      created.push(b);
      return `blob:ns-${created.length}`;
    };
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = () => {};

    const url = "/img?u=https%3A%2F%2Fcdn.test%2Fbusy.jpg%3FPolicy%3D1&account_id=A&w=240&fit=cover";
    const first = render(<MediaTile proxiedUrl={url} eager />);
    await waitFor(() => expect(first.container.querySelector("img")?.getAttribute("src")).toBe("blob:ns-1"));
    expect(created[0]).toBe(fallbackBlob);
    first.unmount();

    const second = render(<MediaTile proxiedUrl={url} eager />);
    await waitFor(() => expect(second.container.querySelector("img")?.getAttribute("src")).toBe("blob:ns-2"));
    expect(created[1]).toBe(webpBlob);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    second.unmount();

    const third = render(<MediaTile proxiedUrl={url} eager />);
    await waitFor(() => expect(third.container.querySelector("img")?.getAttribute("src")).toBe("blob:ns-3"));
    expect(created[2]).toBe(webpBlob);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    third.unmount();
  });

  it("NMP guard: concurrent tiles share one in-flight no-store fallback without refetching", async () => {
    const origBlob = new Blob(["orig"], { type: "image/jpeg" });
    let resolveFetch!: (v: unknown) => void;
    const fetchSpy = vi.fn(() => new Promise((r) => { resolveFetch = r; }));
    vi.stubGlobal("fetch", fetchSpy);
    let seq = 0;
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => `blob:cns-${++seq}`;
    (URL as unknown as { revokeObjectURL: () => void }).revokeObjectURL = () => {};

    const url = "/img?u=https%3A%2F%2Fcdn.test%2Fbusy2.jpg%3FPolicy%3D1&account_id=A&w=320&fit=contain";
    const view = render(
      <>
        <MediaTile proxiedUrl={url} eager />
        <MediaTile proxiedUrl={url} eager />
      </>,
    );
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    resolveFetch({
      ok: true,
      status: 200,
      headers: { get: (k: string) => (k.toLowerCase() === "cache-control" ? "no-store" : null) },
      blob: async () => origBlob,
    });
    await waitFor(() => expect(view.container.querySelectorAll("img")).toHaveLength(2));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(cachedImg(imgIdentity(url)!)).toBeUndefined();
    view.unmount();
  });

  it("NMP guard: keeps gallery cover and chat contain variants separate in imgBlobs while deduplicating re-signs", async () => {
    const fetchSpy = vi.fn(async (u: string) => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      blob: async () => new Blob([String(u)], { type: "image/webp" }),
    }));
    vi.stubGlobal("fetch", fetchSpy);
    const seen = new Map<string, Blob>();
    let seq = 0;
    (URL as unknown as { createObjectURL: (b: Blob) => string }).createObjectURL = (b: Blob) => {
      const id = `blob:v-${++seq}`;
      seen.set(id, b);
      return id;
    };
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = () => {};

    const cover = "/img?u=https%3A%2F%2Fcdn.test%2Fp.jpg%3FPolicy%3D1&account_id=A&w=240&fit=cover";
    const chat = "/img?u=https%3A%2F%2Fcdn.test%2Fp.jpg%3FPolicy%3D1&account_id=A&w=320&fit=contain";
    const chatResigned = "/img?u=https%3A%2F%2Fcdn.test%2Fp.jpg%3FPolicy%3D2&account_id=A&w=320&fit=contain";
    const compact = "/img?u=https%3A%2F%2Fcdn.test%2Fp.jpg%3FPolicy%3D1&account_id=A&w=160&fit=contain";

    const v1 = render(<MediaTile proxiedUrl={cover} eager />);
    await waitFor(() => expect(v1.container.querySelector("img")).not.toBeNull());
    const v2 = render(<MediaTile proxiedUrl={chat} eager />);
    await waitFor(() => expect(v2.container.querySelector("img")).not.toBeNull());
    const v3 = render(<MediaTile proxiedUrl={compact} eager />);
    await waitFor(() => expect(v3.container.querySelector("img")).not.toBeNull());
    expect(fetchSpy).toHaveBeenCalledTimes(3);

    const v4 = render(<MediaTile proxiedUrl={chatResigned} eager />);
    await waitFor(() => expect(v4.container.querySelector("img")).not.toBeNull());
    expect(fetchSpy).toHaveBeenCalledTimes(3);
    expect(seen.get(v4.container.querySelector("img")!.getAttribute("src")!)).toBe(
      seen.get(v2.container.querySelector("img")!.getAttribute("src")!),
    );
  });

  it("recovers from failed B back to previously loaded A without staying stuck failed", async () => {
    const urlA = "/img?u=https%3A%2F%2Fcdn.test%2Fa.jpg%3FPolicy%3D1&account_id=A";
    const urlB = "/img?u=https%3A%2F%2Fcdn.test%2Fb.jpg%3FPolicy%3D1&account_id=A";
    const fetchSpy = vi.fn(async (u: string) => (
      u.includes("a.jpg")
        ? { ok: true, status: 200, headers: { get: () => null }, blob: async () => new Blob(["a"], { type: "image/webp" }) }
        : { ok: false, status: 500, headers: { get: () => null }, blob: async () => new Blob() }
    ));
    vi.stubGlobal("fetch", fetchSpy);
    let seq = 0;
    const revoked: string[] = [];
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => `blob:rec-${++seq}`;
    (URL as unknown as { revokeObjectURL: (u: string) => void }).revokeObjectURL = (u) => { revoked.push(u); };

    const { container, rerender, unmount } = render(<MediaTile proxiedUrl={urlA} eager />);
    await waitFor(() => expect(container.querySelector("img")?.getAttribute("src")).toBe("blob:rec-1"));

    rerender(<MediaTile proxiedUrl={urlB} eager />);
    await waitFor(() => expect(container.querySelector("img")).toBeNull());

    rerender(<MediaTile proxiedUrl={urlA} eager />);
    await waitFor(() => expect(container.querySelector("img")?.getAttribute("src")).toBe("blob:rec-1"));

    unmount();
    expect(revoked).toContain("blob:rec-1");
  });
});

describe("MediaTile lazy-load observer", () => {
  it("20 lazy tiles share one IntersectionObserver and each fires its own load once", async () => {
    const made: CountingIO[] = [];
    class CountingIO {
      els = new Set<Element>();
      constructor(public cb: IntersectionObserverCallback) { made.push(this); }
      observe(el: Element) { this.els.add(el); }
      unobserve(el: Element) { this.els.delete(el); }
      disconnect() { this.els.clear(); }
      takeRecords(): unknown[] { return []; }
    }
    vi.stubGlobal("IntersectionObserver", CountingIO);
    const fetchSpy = vi.fn((..._a: unknown[]) => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", fetchSpy);
    const { unmount } = render(
      <>{Array.from({ length: 20 }, (_, i) => (
        <MediaTile key={i} proxiedUrl={`https://cdn.test/io-${i}.jpg`} eager={false} />
      ))}</>,
    );
    expect(made).toHaveLength(1);
    const io = made[0];
    expect(io.els.size).toBe(20);
    const [first] = io.els;
    io.cb([{ isIntersecting: true, target: first } as unknown as IntersectionObserverEntry], io as unknown as IntersectionObserver);
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    expect(io.els.size).toBe(19);
    unmount();
    expect(io.els.size).toBe(0);
  });
});

describe("MediaTile reload recovery without mediaIdToHash mirror", () => {
  it("NDC3 guard: never rewrites /img?u= to /img/by-hash across reload or distinct variants of the same mediaId", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (u: string) => {
      urls.push(String(u));
      return {
        ok: true, status: 200,
        headers: { get: (k: string) => (k.toLowerCase() === "x-img-hash" ? "deadbeef01" : null) },
        blob: async () => new Blob([String(u)], { type: "image/webp" }),
      };
    }));
    let seq = 0;
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = () => `blob:ndc-${++seq}`;
    (URL as unknown as { revokeObjectURL: () => void }).revokeObjectURL = () => {};

    const thumb1 = "/img?u=https%3A%2F%2Fcdn.test%2Fthumb_77.jpg%3FPolicy%3D1&account_id=A&w=160&fit=contain";
    const thumb2 = "/img?u=https%3A%2F%2Fcdn.test%2Fthumb_77.jpg%3FPolicy%3D2&account_id=A&w=160&fit=contain";
    const preview2 = "/img?u=https%3A%2F%2Fcdn.test%2Fpreview_77.jpg%3FPolicy%3D2&account_id=A&w=320&fit=contain";

    const first = render(<MediaTile proxiedUrl={thumb1} eager />);
    await waitFor(() => expect(first.container.querySelector("img")).not.toBeNull());
    first.unmount();

    resetImgBlobs();

    const reloaded = render(<MediaTile proxiedUrl={thumb2} eager />);
    await waitFor(() => expect(reloaded.container.querySelector("img")?.getAttribute("src")).toBe("blob:ndc-2"));
    const variant = render(<MediaTile proxiedUrl={preview2} eager />);
    await waitFor(() => expect(variant.container.querySelector("img")?.getAttribute("src")).toBe("blob:ndc-3"));

    expect(urls).toEqual([thumb1, thumb2, preview2]);
  });
});
