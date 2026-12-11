import { afterEach, describe, expect, it, vi } from "vitest";

import { clearSendStash, DELIVERED_CAP, sendStash } from "@/lib/sendStash";

afterEach(() => { clearSendStash(); vi.unstubAllGlobals(); });

describe("sendStash delivered", () => {
  it("sent is delivered; discarded is not", () => {
    sendStash.set(-1, { input: { text: "a" }, opId: "op", files: [] });
    sendStash.set(-2, { input: { text: "b" }, opId: "op", files: [] });
    sendStash.sent(-1);
    sendStash.discard(-2);
    expect([sendStash.delivered(-1), sendStash.delivered(-2)]).toEqual([true, false]);
    expect(sendStash.get(-1)).toBeUndefined();
  });

  it("keeps only the last DELIVERED_CAP, oldest out first", () => {
    for (let i = 1; i <= DELIVERED_CAP + 1; i++) sendStash.sent(-i);
    expect(sendStash.delivered(-1)).toBe(false);
    expect(sendStash.delivered(-2)).toBe(true);
    expect(sendStash.delivered(-(DELIVERED_CAP + 1))).toBe(true);
  });

  it("an identity switch forgets them", () => {
    sendStash.sent(-1);
    clearSendStash();
    expect(sendStash.delivered(-1)).toBe(false);
  });
});

describe("sendStash sent", () => {
  it("revokes the entry's blob previews except ones the delivered bubble still shows", () => {
    const revoke = vi.fn();
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { revokeObjectURL: revoke }));
    const file = new File(["x"], "a.png");
    sendStash.set(-1, {
      input: { text: "a", attached: [{ id: 1, type: "photo", files: null, _localPreview: "blob:att" }] },
      opId: "op",
      files: [{ file, previewUrl: "blob:gone" }, { file, previewUrl: "blob:shown" }, { file, previewUrl: null }],
    });
    sendStash.sent(-1, new Set(["blob:shown"]));
    expect(revoke.mock.calls.map(([u]) => u).sort()).toEqual(["blob:att", "blob:gone"]);
  });
});
