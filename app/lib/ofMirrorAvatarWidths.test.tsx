import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it, vi } from "vitest";

import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { applyIdentity } from "@/lib/ofMirrorIdentity";
import { bindTags } from "@/lib/ofMirrorPostTags";
import { bindReleaseForms } from "@/lib/ofMirrorReleaseForms";

const AVATAR = "https://cdn.onlyfans.com/avatar.jpg";
const HEADER = "https://cdn.onlyfans.com/header.jpg";

function imgParams(src: string | null) {
  expect(src).toMatch(/^\/img\?/);
  return new URLSearchParams(src!.split("?")[1]);
}

describe("OF mirror avatar/thumb proxyImage width params", () => {
  it("applyIdentity sizes cover banner (600, no cover), profile avatar (100, cover), and nav avatar (36, cover)", () => {
    const doc = new DOMParser().parseFromString(
      `<!doctype html><html><body>
        <nav><span class="g-avatar__placeholder m-text-avatar">Y</span></nav>
        <div class="b-profile__header"><img class="b-profile__header__cover-img" src=""></div>
        <div class="b-profile__user"><span class="g-avatar__placeholder m-text-avatar">Y</span></div>
      </body></html>`,
      "text/html",
    );
    applyIdentity(
      doc,
      { id: 1, name: "Ava", username: "ava", avatar: AVATAR, header: HEADER },
      (u, cssPx, fit) => proxyImage(u, "acct-1", null, thumbWidth(cssPx ?? 100), fit),
    );
    const coverQ = imgParams(doc.querySelector("img.b-profile__header__cover-img")!.getAttribute("src"));
    expect(coverQ.get("w")).toBe(String(thumbWidth(600)));
    expect(coverQ.get("fit")).toBeNull();

    const navQ = imgParams(doc.querySelector("nav img[data-oi-avatar]")!.getAttribute("src"));
    expect(navQ.get("w")).toBe(String(thumbWidth(36)));
    expect(navQ.get("fit")).toBe("cover");

    const profileQ = imgParams(doc.querySelector(".b-profile__user img[data-oi-avatar]")!.getAttribute("src"));
    expect(profileQ.get("w")).toBe(String(thumbWidth(100)));
    expect(profileQ.get("fit")).toBe("cover");
  });

  it("bindTags renders tag row avatars with thumbWidth(36) and fit=cover", () => {
    const doc = new DOMParser().parseFromString(
      `<!doctype html><html><body>
        <div class="modal show">
          <label class="b-rows-lists__item">
            <div class="b-rows-lists__item__icon"><span class="g-avatar"></span></div>
            <div class="b-rows-lists__item__name">Sample</div>
            <div class="b-content-inside-thumbs"><span>@sample</span></div>
          </label>
        </div>
      </body></html>`,
      "text/html",
    );
    const unbind = bindTags(
      doc,
      {
        accountId: "acct-1",
        storage: window.sessionStorage,
        handlers: { navigate: vi.fn(), toggleTag: vi.fn(), inviteGuest: vi.fn() },
        tagItems: [{ id: 10, type: "user", user: { id: 10, name: "Friend", username: "friend", avatar: AVATAR } }],
      },
      vi.fn(),
      "new-post",
    );
    const q = imgParams(doc.querySelector(".b-rows-lists__item img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(36)));
    expect(q.get("fit")).toBe("cover");
    unbind();
  });

  it("bindReleaseForms renders release-form row avatars with thumbWidth(36) and fit=cover", () => {
    const doc = new DOMParser().parseFromString(
      `<!doctype html><html><body>
        <div class="b-release-form">
          <label class="b-rows-lists__item">
            <div class="b-rows-lists__item__icon"><span class="g-avatar"></span></div>
            <div class="b-rows-lists__item__name">Sample</div>
            <div class="b-content-inside-thumbs"><span>@sample</span></div>
          </label>
        </div>
      </body></html>`,
      "text/html",
    );
    const unbind = bindReleaseForms(doc, {
      accountId: "acct-1",
      handlers: { navigate: vi.fn(), toggleTag: vi.fn() },
      items: [{ id: 11, type: "user", user: { id: 11, name: "Model", username: "model", avatar: AVATAR } }],
      view: { tab: "users", q: null, sort: "date", order: "desc", filter: "all" },
    });
    const q = imgParams(doc.querySelector(".b-rows-lists__item img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(36)));
    expect(q.get("fit")).toBe("cover");
    unbind();
  });

  it("every proxyImage call in the 10 OF mirror avatar/thumb modules passes a thumbWidth argument", () => {
    const files = [
      "ofMirrorIdentity.ts",
      "ofMirrorQr.ts",
      "ofMirrorPostTags.ts",
      "ofMirrorReleaseForms.ts",
      "ofMirrorStreamBlocked.ts",
      "ofMirrorHome.ts",
      "ofMirrorSubscription.ts",
      "ofMirrorChatTools.ts",
      "ofMirrorSettings.ts",
      "ofMirrorQueue.ts",
    ];
    for (const f of files) {
      const src = readFileSync(resolve(__dirname, f), "utf8");
      const calls = [...src.matchAll(/proxyImage\(([^;\n]+)\)/g)].map((m) => m[1]);
      expect(calls.length, f).toBeGreaterThan(0);
      for (const call of calls) {
        expect(call, `${f}: proxyImage(${call})`).toContain("thumbWidth(");
      }
    }
  });
});
