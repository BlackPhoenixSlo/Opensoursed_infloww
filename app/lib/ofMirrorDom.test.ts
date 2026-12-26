import { describe, expect, it, vi } from "vitest";
import { bindMirrorFrame } from "./ofMirrorDom";

function fakeFrame(initialDoc: { readyState: string; body: object | null } | null) {
  const listeners = new Set<() => void>();
  const frame = {
    contentDocument: initialDoc,
    addEventListener(type: string, fn: () => void) {
      if (type === "load") listeners.add(fn);
    },
    removeEventListener(type: string, fn: () => void) {
      if (type === "load") listeners.delete(fn);
    },
  };
  return {
    frame: frame as unknown as HTMLIFrameElement,
    setDoc(doc: { readyState: string; body: object | null } | null) {
      frame.contentDocument = doc;
    },
    fireLoad() {
      for (const fn of [...listeners]) fn();
    },
    listenerCount: () => listeners.size,
  };
}

describe("bindMirrorFrame", () => {
  it("binds immediately when complete and cleans up unbind + load listener on stop", () => {
    const doc = { readyState: "complete", body: {} };
    const f = fakeFrame(doc);
    const unbind = vi.fn();
    const bind = vi.fn(() => unbind);

    const stop = bindMirrorFrame(f.frame, bind);
    expect(bind).toHaveBeenCalledTimes(1);
    expect(bind).toHaveBeenCalledWith(doc);
    expect(f.listenerCount()).toBe(1);

    stop();
    expect(unbind).toHaveBeenCalledTimes(1);
    expect(f.listenerCount()).toBe(0);

    f.fireLoad();
    expect(bind).toHaveBeenCalledTimes(1);
  });

  it("waits for load when frame is not yet complete", () => {
    const f = fakeFrame({ readyState: "loading", body: null });
    const unbind = vi.fn();
    const bind = vi.fn(() => unbind);

    const stop = bindMirrorFrame(f.frame, bind);
    expect(bind).not.toHaveBeenCalled();

    const loaded = { readyState: "complete", body: {} };
    f.setDoc(loaded);
    f.fireLoad();
    expect(bind).toHaveBeenCalledTimes(1);
    expect(bind).toHaveBeenCalledWith(loaded);

    stop();
    expect(unbind).toHaveBeenCalledTimes(1);
  });

  it("calls previous unbind before rebinding on reload and clears unbind on empty body", () => {
    const doc1 = { readyState: "complete", body: { id: 1 } };
    const doc2 = { readyState: "complete", body: { id: 2 } };
    const f = fakeFrame(doc1);
    const order: string[] = [];
    const unbind1 = vi.fn(() => order.push("unbind1"));
    const unbind2 = vi.fn(() => order.push("unbind2"));
    const bind = vi.fn((doc: Document) => {
      const id = (doc.body as unknown as { id: number }).id;
      order.push(`bind${id}`);
      return id === 1 ? unbind1 : unbind2;
    });

    const stop = bindMirrorFrame(f.frame, bind);
    expect(order).toEqual(["bind1"]);

    f.setDoc(doc2);
    f.fireLoad();
    expect(order).toEqual(["bind1", "unbind1", "bind2"]);

    f.setDoc({ readyState: "complete", body: null });
    f.fireLoad();
    expect(order).toEqual(["bind1", "unbind1", "bind2", "unbind2"]);

    stop();
    expect(unbind2).toHaveBeenCalledTimes(1);
  });
});
