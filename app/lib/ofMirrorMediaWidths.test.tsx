import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { thumbWidth } from "@/lib/mediaUrl";
import { avatarOf, mirrorImg as makeMirrorImg } from "@/lib/ofMirrorAvatar";
import { applyThread } from "@/lib/ofMirrorDataChats";
import { applyVaultMedia } from "@/lib/ofMirrorDataVault";
import { setAvatar } from "@/lib/ofMirrorDom";
import { applyPosts } from "@/lib/ofMirrorFeedsPosts";
import { applyPastStreams } from "@/lib/ofMirrorFeedsStatements";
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

  it("applyThread sizes chat media bubbles to thumbWidth(280) without cover", () => {
    const doc = loadPage("messages/chat");
    applyThread(
      doc,
      "messages/chat",
      "99",
      {
        fan: { id: "99", name: "Fan" },
        messages: [{ id: 1, text: "", createdAt: "2026-10-01T10:00:00Z", fromUser: { id: "1" }, media: [{ id: 10, type: "photo", files: { preview: { url: "https://cdn.onlyfans.com/m.jpg" } } }] }],
      },
      mirrorImg,
    );
    const q = imgParams(doc.querySelector("[data-oi-msg='1'] .b-chat__message__media-wrapper img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(280)));
    expect(q.get("fit")).toBeNull();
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
