import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { messageWrites } from "@/lib/ofMirrorMessageMenu";
import { relay, type OFMessage } from "@/lib/relay";
import { revokeOnceReplaced, shownPreviews } from "@/lib/shownPreviews";

const KEY = ["messages", "acct1", 42];
const row = (tempId: number, url: string): OFMessage => ({
  id: 1000 - tempId, _tempId: tempId, text: "pic",
  media: [{ id: 5, type: "photo", files: { thumb: { url }, source: { url } } }],
} as unknown as OFMessage);

let qc: QueryClient;
let revoked: string[];
const listeners = () => (qc.getQueryCache() as unknown as { listeners: Set<unknown> }).listeners.size;

function sent(tempId: number) {
  qc.setQueryData<OFMessage[]>(KEY, (prev = []) => [...prev, row(tempId, `blob:p${-tempId}`)]);
  revokeOnceReplaced(qc, shownPreviews(qc, tempId));
}

beforeEach(() => {
  qc = new QueryClient();
  revoked = [];
  vi.stubGlobal("URL", Object.assign(Object.create(URL), { revokeObjectURL: (u: string) => revoked.push(u) }));
});
afterEach(() => { qc.clear(); vi.unstubAllGlobals(); });

describe("a sent photo's local preview", () => {
  it("20 sent photos: every preview is freed once OF's own URLs are in the thread, and nothing listens after", () => {
    for (let i = 1; i <= 20; i++) sent(-i);
    expect(revoked).toEqual([]);
    expect(listeners()).toBe(1);
    qc.setQueryData<OFMessage[]>(KEY, (prev = []) => prev.map((m) => row(m._tempId!, "https://cdn/x")));
    expect(revoked).toHaveLength(20);
    expect(listeners()).toBe(0);
  });

  it("stays while a bubble still shows it, whatever else changes", () => {
    sent(-1);
    sent(-2);
    qc.setQueryData(["messages", "acct1", 43], []);
    qc.setQueryData(["chats"], []);
    qc.setQueryData<OFMessage[]>(KEY, (prev = []) => prev.map((m) => (m._tempId === -2 ? row(-2, "https://cdn/x") : m)));
    expect(revoked).toEqual(["blob:p2"]);
  });

  it("survives a row that is taken out and put back", () => {
    sent(-1);
    const thread = qc.getQueryData<OFMessage[]>(KEY);
    qc.setQueryData<OFMessage[]>(KEY, []);
    expect(revoked).toEqual([]);
    qc.setQueryData(KEY, thread);
    qc.setQueryData<OFMessage[]>(KEY, (prev = []) => prev.map((m) => row(m._tempId!, "https://cdn/x")));
    expect(revoked).toEqual(["blob:p1"]);
    expect(listeners()).toBe(0);
  });

  it("is still there when OF refuses to hide the message", async () => {
    sent(-1);
    vi.spyOn(relay, "put").mockRejectedValueOnce(new Error("refused"));
    await messageWrites("acct1", "42", qc, vi.fn()).hide("1001").catch(() => null);
    expect(JSON.stringify(qc.getQueryData(KEY))).toContain("blob:p1");
    expect(revoked).toEqual([]);
  });

  it("is freed when its thread leaves the cache", () => {
    sent(-1);
    qc.removeQueries({ queryKey: KEY });
    expect(revoked).toEqual(["blob:p1"]);
    expect(listeners()).toBe(0);
  });

  it("a thread with OF's own URLs starts no listener", () => {
    qc.setQueryData(KEY, [row(-1, "https://cdn/x")]);
    revokeOnceReplaced(qc, shownPreviews(qc, -1));
    expect(listeners()).toBe(0);
  });
});
