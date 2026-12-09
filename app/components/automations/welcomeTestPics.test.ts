import { describe, expect, it, vi } from "vitest";

import { loadTestPic, picTitle, TEST_PICS } from "./welcomeTestPics";

const ok = (type: string) =>
  vi.fn(async () => ({ ok: true, blob: async () => new Blob([new Uint8Array(3)], { type }) })) as unknown as typeof fetch;
const CAT = TEST_PICS.find((p) => p.id === "cat")!;

describe("TEST_PICS", () => {
  it("hotlinks Wikimedia only, standard widths, unique ids, a credit each", () => {
    expect(new Set(TEST_PICS.map((p) => p.id)).size).toBe(TEST_PICS.length);
    for (const p of TEST_PICS) {
      expect(p.src).toMatch(/^https:\/\/upload\.wikimedia\.org\/wikipedia\/commons\//);
      expect(p.thumb).toMatch(/^https:\/\/upload\.wikimedia\.org\/wikipedia\/commons\/thumb\/.+\/250px-/);
      expect(p.page).toMatch(/^https:\/\/commons\.wikimedia\.org\/wiki\/File:/);
      expect(p.src.match(/\/(\d+)px-/)?.[1] ?? "960").toMatch(/^(500|960)$/);
      expect(p.credit).toMatch(/, (CC|GFDL|public domain)/);
    }
  });

  it("carries exactly one non-penis pic for the not_dick_pic path", () => {
    expect(TEST_PICS.filter((p) => /not a dick pic/.test(p.label))).toEqual([CAT]);
  });

  it("carries a face-only bust and a face + dick statue for the rated-fan bot ask", () => {
    expect(TEST_PICS.filter((p) => /statue/.test(p.label)).map((p) => p.id)).toEqual(["face_bust", "package_statue"]);
  });

  it("titles show label and credit", () => {
    expect(picTitle(TEST_PICS[0])).toBe("Soft, uncut: Abhsn, CC BY-SA 3.0, Wikimedia Commons");
  });
});

describe("loadTestPic", () => {
  it("fetches the full-size src and returns the same data URL an upload gives", async () => {
    const get = ok("image/jpeg");
    await expect(loadTestPic(TEST_PICS[1], get)).resolves.toBe("data:image/jpeg;base64,AAAA");
    expect(get).toHaveBeenCalledWith(TEST_PICS[1].src);
  });

  it.each<[string, typeof fetch, string]>([
    ["http error", vi.fn(async () => ({ ok: false, status: 404 })) as unknown as typeof fetch,
      'Could not load "Cat (not a dick pic)" from Wikimedia.'],
    ["network error", vi.fn(async () => { throw new TypeError("Failed to fetch"); }) as unknown as typeof fetch,
      'Could not load "Cat (not a dick pic)" from Wikimedia.'],
    ["not an image", ok("text/html"), "Pick a JPG, PNG, GIF or WebP image."],
  ])("%s rejects with a readable message", async (_n, get, msg) => {
    await expect(loadTestPic(CAT, get)).rejects.toThrow(msg);
  });
});
