import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { MEDIA_HASH_CAP, MediaTile, mediaHashCount, rememberMediaHash } from "@/components/chat/MediaTile";
import { runIdentityResets } from "@/lib/identityReset";
import { resetImgBlobs } from "@/lib/imgBlobs";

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
        mediaId={1}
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
        mediaId={2}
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

    const first = render(<MediaTile mediaId={3} proxiedUrl="https://cdn.test/c.jpg" eager />);
    await waitFor(() => expect(first.container.querySelector("img")?.getAttribute("src")).toBe("blob:tile-1"));
    expect(revoke).not.toHaveBeenCalled();

    first.unmount();
    expect(revoke).toHaveBeenCalledWith("blob:tile-1");

    const second = render(<MediaTile mediaId={3} proxiedUrl="https://cdn.test/c.jpg" eager />);
    await waitFor(() => expect(second.container.querySelector("img")?.getAttribute("src")).toBe("blob:tile-2"));
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    second.unmount();
    expect(revoke).toHaveBeenCalledWith("blob:tile-2");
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
        <MediaTile key={i} mediaId={1000 + i} proxiedUrl={`https://cdn.test/io-${i}.jpg`} eager={false} />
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

describe("MediaTile media-id hash map", () => {
  it(`keeps at most ${MEDIA_HASH_CAP} entries and empties on identity reset`, () => {
    runIdentityResets();
    for (let i = 0; i < MEDIA_HASH_CAP + 100; i++) rememberMediaHash(`m${i}`, `h${i}`);
    expect(mediaHashCount()).toBe(MEDIA_HASH_CAP);
    runIdentityResets();
    expect(mediaHashCount()).toBe(0);
  });
});
