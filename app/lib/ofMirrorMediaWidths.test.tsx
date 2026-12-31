import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { thumbWidth } from "@/lib/mediaUrl";
import { avatarOf, mirrorImg as makeMirrorImg } from "@/lib/ofMirrorAvatar";
import { applyChats, applyThread } from "@/lib/ofMirrorDataChats";
import { applyVaultLists, applyVaultMedia } from "@/lib/ofMirrorDataVault";
import { setAvatar } from "@/lib/ofMirrorDom";
import { applyPosts } from "@/lib/ofMirrorFeedsPosts";
import { applyPastStreams } from "@/lib/ofMirrorFeedsStatements";
import { applyIdentity } from "@/lib/ofMirrorIdentity";
import { viewerItems } from "@/lib/ofMirrorPostCard";
import { highlightItems } from "@/lib/ofMirrorStory";

const mirrorImg = makeMirrorImg("acct-1");
const loadPage = (p: string) =>
  new DOMParser().parseFromString(readFileSync(resolve(__dirname, `../public/of-mirror/pages/${p}.html`), "utf8"), "text/html");

function imgParams(src: string | null) {
  expect(src).toMatch(/^\/img\?/);
  return new URLSearchParams(src!.split("?")[1]);
}

describe("OF mirror media/data/stats/profile/story proxyImage width params", () => {
  it("avatarOf passes size (36 or 50) with fit=cover", () => {
    const doc = new DOMParser().parseFromString("<!doctype html><html><body></body></html>", "text/html");
    const el36 = avatarOf(doc, { id: 1, name: "A", avatar: "https://cdn.onlyfans.com/a.jpg" }, 36, mirrorImg);
    const el50 = avatarOf(doc, { id: 2, name: "B", avatar: "https://cdn.onlyfans.com/b.jpg" }, 50, mirrorImg);
    const q36 = imgParams(el36.querySelector("img")!.getAttribute("src"));
    const q50 = imgParams(el50.querySelector("img")!.getAttribute("src"));
    expect(q36.get("w")).toBe(String(thumbWidth(36)));
    expect(q36.get("fit")).toBe("cover");
    expect(q50.get("w")).toBe(String(thumbWidth(50)));
    expect(q50.get("fit")).toBe("cover");
  });

  it("setAvatar passes thumbWidth(50) with fit=cover", () => {
    const doc = new DOMParser().parseFromString(
      '<!doctype html><html><body><span class="g-avatar"><span class="g-avatar__placeholder">A</span></span></body></html>',
      "text/html",
    );
    setAvatar(doc.querySelector(".g-avatar"), { id: "1", name: "A", avatar: "https://cdn.onlyfans.com/a.jpg" }, mirrorImg);
    const q = imgParams(doc.querySelector("img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(50)));
    expect(q.get("fit")).toBe("cover");
  });

  it("viewerItems & highlightItems omit w= so full-screen viewer stays uncapped for photos and videos", () => {
    const items = viewerItems(
      [
        { id: 1, type: "photo", files: { full: { url: "https://cdn.onlyfans.com/p.jpg" } } },
        { id: 2, type: "video", videoSources: { "720": "https://cdn.onlyfans.com/v.mp4" } },
      ],
      mirrorImg,
    );
    expect(imgParams(items[0].src).get("w")).toBeNull();
    expect(imgParams(items[1].src).get("w")).toBeNull();

    const hl = highlightItems(
      { stories: [{ media: [{ id: 3, type: "photo", files: { full: { url: "https://cdn.onlyfans.com/h.jpg" } } }] }] },
      mirrorImg,
    );
    expect(imgParams(hl[0].src).get("w")).toBeNull();
  });

  it("applyVaultMedia sizes tile thumbs to thumbWidth(180) cover and keeps data-oi-full uncapped", () => {
    const doc = loadPage("vault/index");
    applyVaultMedia(
      doc,
      [{ id: 7, type: "photo", files: { thumb: { url: "https://cdn.onlyfans.com/t.jpg" }, full: { url: "https://cdn.onlyfans.com/f.jpg" } } }],
      mirrorImg,
    );
    const tile = doc.querySelector<HTMLElement>("[data-oi-media='7']")!;
    const thumbQ = imgParams(tile.querySelector("img")!.getAttribute("src"));
    expect(thumbQ.get("w")).toBe(String(thumbWidth(180)));
    expect(thumbQ.get("fit")).toBe("cover");
    expect(imgParams(tile.dataset.oiFull ?? null).get("w")).toBeNull();
  });

  it("vault folder covers ask for the 48px box they are drawn in, not a vault tile", () => {
    const doc = loadPage("vault/index");
    applyVaultLists(doc, [{ id: 5, name: "Beach", type: "custom", photosCount: 1, medias: [{ type: "photo", url: "https://cdn.onlyfans.com/c.jpg" }] }] as never, null, "/of-manager/vault/list", mirrorImg);
    const q = imgParams(doc.querySelector("[data-oi-data] .b-media-set__item img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(48)));
    expect(q.get("fit")).toBe("cover");
  });

  it("applyThread asks for each chat photo at the width its bubble gives it, never by srcset (Chromium keeps a removed srcset <img> alive), and blurs that same picture behind it, lazily", () => {
    const doc = loadPage("messages/chat");
    const photo = (id: number, height: number) => ({
      id, text: "", createdAt: `2026-10-01T10:0${id}:00Z`, fromUser: { id: id === 3 ? "99" : "1" },
      media: [{ id, type: "photo", width: 1000, height, files: { preview: { url: `https://cdn.onlyfans.com/${id}.jpg` } } }],
    });
    const drawn = [175, 280, 280];
    let asked = 0;
    const real = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth")!;
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get(this: Element) { return this.isConnected && this.matches(".b-chat__message__media") ? drawn[asked++] : 0; } });
    try {
      applyThread(doc, "messages/chat", "99", { fan: { id: "99", name: "Fan", avatar: "https://cdn.onlyfans.com/a.jpg" }, messages: [photo(1, 1250), photo(2, 1250), photo(3, 3000)] } as never, mirrorImg);
    } finally {
      Object.defineProperty(Element.prototype, "clientWidth", real);
    }
    const srcOf = (id: number, css: string) => imgParams(doc.querySelector(`[data-oi-msg='${id}'] ${css}`)!.getAttribute("src"));
    const main = [1, 2, 3].map((id) => srcOf(id, ".b-chat__message__media-wrapper img.b-post__media__img"));
    expect(main.map((q) => q.get("w"))).toEqual([175, 280, 140].map((css) => String(thumbWidth(css))));
    expect(main.map((q) => q.get("fit"))).toEqual([null, null, null]);
    expect(doc.querySelectorAll("img[srcset]")).toHaveLength(0);
    for (const id of [1, 2, 3]) {
      const pics = [...doc.querySelectorAll(`[data-oi-msg='${id}'] .b-chat__message__media img`)];
      expect(pics.map((p) => !!p.closest(".b-post__media-bg")).sort()).toEqual([false, true]);
      expect(new Set(pics.map((p) => p.getAttribute("src"))).size).toBe(1);
      expect(pics.map((p) => p.getAttribute("loading"))).toEqual(["lazy", "lazy"]);
    }
    expect(srcOf(3, ".b-chat__message__content > .g-avatar img").get("w")).toBe(String(thumbWidth(50)));
  });

  const PHOTO = "https://cdn.onlyfans.com/a.jpg";
  const rowAvatar = (page: string, avatar?: string) => {
    const doc = loadPage(page);
    applyChats(doc, [{ withUser: { id: "99", name: "Eve Fox", avatar } }] as never, null, mirrorImg);
    return [doc, "[data-oi-chat='99'] .b-available-users__round-img .g-avatar"] as const;
  };
  const bubbleAvatar = (page: string, avatar?: string) => {
    const doc = loadPage(page);
    applyThread(doc, page, "99", { fan: { id: "99", name: "Eve Fox", avatar }, messages: [{ id: 1, text: "hi", createdAt: "2026-10-01T10:00:00Z", fromUser: { id: "99" } }] } as never, mirrorImg);
    return [doc, "[data-oi-msg='1'] .b-chat__message__content > .g-avatar"] as const;
  };
  it.each([
    ["chat list row, messages/index", "messages/index", rowAvatar],
    ["chat list row, messages/chat", "messages/chat", rowAvatar],
    ["thread bubble, messages/chat", "messages/chat", bubbleAvatar],
  ] as const)("a fan's avatar over the example picture (%s): their photo, or initials the Creator's own avatar never covers", (_, page, draw) => {
    for (const avatar of [PHOTO, undefined]) {
      const [doc, css] = draw(page, avatar);
      applyIdentity(doc, { name: "Live Model", username: "livemodel", avatar: "https://cdn.onlyfans.com/me.jpg" });
      const el = doc.querySelector(css)!;
      expect([...el.querySelectorAll("img")].map((i) => i.getAttribute("src"))).toEqual(avatar ? [mirrorImg(avatar, 50, "cover")] : []);
      const ph = el.querySelector(".g-avatar__placeholder");
      expect(ph?.textContent).toBe(avatar ? undefined : " EF ");
      if (ph) expect([...ph.attributes].map((a) => a.name)).toEqual(expect.arrayContaining(["data-v-8dd7beb8", "data-v-710dd05d"]));
    }
  });

  it("applyPastStreams sizes past-stream preview thumbs to thumbWidth(220) with fit=cover", () => {
    const doc = loadPage("streaming/dashboard");
    applyPastStreams(
      doc,
      [{ id: 42, viewsCount: 12, startedAt: "2026-10-01T10:00:00Z", media: { files: { thumb: { url: "https://cdn.onlyfans.com/stream.jpg" } } } }],
      mirrorImg,
    );
    const q = imgParams(doc.querySelector(".b-s-dashboard__thumb-holder_preview img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(220)));
    expect(q.get("fit")).toBe("cover");
  });

  it("applyPosts keeps main post media at thumbWidth(480) while shrinking blurred media-bg to thumbWidth(48) cover", () => {
    const doc = loadPage("profile/index");
    applyPosts(
      doc,
      [{ id: 77, text: "hi", postedAt: "2026-10-01T10:00:00Z", media: [{ id: 88, type: "photo", canView: true, files: { preview: { url: "https://cdn.onlyfans.com/p.jpg" } } }] }],
      mirrorImg,
    );
    const main = doc.querySelector<HTMLImageElement>("[data-oi-post='77'] .post_media img.b-post__media__img");
    const bg = doc.querySelector<HTMLImageElement>("[data-oi-post='77'] .post_media .b-post__media-bg img");
    expect(imgParams(main?.getAttribute("src") ?? null).get("w")).toBe(String(thumbWidth(480)));
    const bgQ = imgParams(bg?.getAttribute("src") ?? null);
    expect(bgQ.get("w")).toBe(String(thumbWidth(48)));
    expect(bgQ.get("fit")).toBe("cover");
  });
});
