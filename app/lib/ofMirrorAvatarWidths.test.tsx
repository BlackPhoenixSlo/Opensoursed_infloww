import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it, vi } from "vitest";

import { thumbWidth } from "@/lib/mediaUrl";
import { mirrorImg } from "@/lib/ofMirrorAvatar";
import { applyIdentity, bindSwitcher } from "@/lib/ofMirrorIdentity";
import { bindTags } from "@/lib/ofMirrorPostTags";
import { bindProfile } from "@/lib/ofMirrorProfile";
import { postEditDraft } from "@/lib/ofMirrorQueue";
import { bindReleaseForms } from "@/lib/ofMirrorReleaseForms";
import { applyPageExtras } from "@/lib/ofMirrorSettings";
import { applyBlocked } from "@/lib/ofMirrorStreamBlocked";
import { applySubscription } from "@/lib/ofMirrorSubscription";

const AVATAR = "https://cdn.onlyfans.com/avatar.jpg";
const HEADER = "https://cdn.onlyfans.com/header.jpg";
const THUMB = "https://cdn.onlyfans.com/thumb.jpg";

function imgParams(src: string | null) {
  expect(src).toMatch(/^\/img\?/);
  return new URLSearchParams(src!.split("?")[1]);
}

const loadPage = (p: string) =>
  new DOMParser().parseFromString(readFileSync(resolve(__dirname, `../public/of-mirror/pages/${p}.html`), "utf8"), "text/html");

describe("OF mirror avatar/thumb mirrorImg width params", () => {
  it("mirrorImg leaves omitted cssPx uncapped and applies thumbWidth + fit when cssPx is given", () => {
    const img = mirrorImg("acct-1");
    const uncapped = imgParams(img(AVATAR));
    expect(uncapped.get("w")).toBeNull();
    expect(uncapped.get("fit")).toBeNull();

    const sized = imgParams(img(AVATAR, 50, "cover"));
    expect(sized.get("w")).toBe(String(thumbWidth(50)));
    expect(sized.get("fit")).toBe("cover");

    const widthOnly = imgParams(img(HEADER, 600));
    expect(widthOnly.get("w")).toBe(String(thumbWidth(600)));
    expect(widthOnly.get("fit")).toBeNull();

    expect(mirrorImg(null)(AVATAR, 50, "cover")).toBe(AVATAR);
  });

  it("applyIdentity sizes cover banner (600, no cover), profile avatar (100, cover), and nav avatar (36, cover)", () => {
    const doc = new DOMParser().parseFromString(
      `<!doctype html><html><body>
        <nav><span class="g-avatar__placeholder m-text-avatar">Y</span></nav>
        <div class="b-profile__header"><img class="b-profile__header__cover-img" src=""></div>
        <div class="b-profile__user"><span class="g-avatar__placeholder m-text-avatar">Y</span></div>
      </body></html>`,
      "text/html",
    );
    applyIdentity(doc, { id: 1, name: "Ava", username: "ava", avatar: AVATAR, header: HEADER }, mirrorImg("acct-1"));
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

  it("bindSwitcher sizes account switcher avatars to thumbWidth(36) with fit=cover", () => {
    const doc = new DOMParser().parseFromString(
      `<!doctype html><html><body><div data-oi-switcher><button type="button">Switch</button></div></body></html>`,
      "text/html",
    );
    const unbind = bindSwitcher(doc, [{ id: "1", name: "Ava", username: "ava", avatar: AVATAR }], "1", vi.fn(), mirrorImg("acct-1"));
    doc.querySelector<HTMLButtonElement>("[data-oi-switcher] button")!.click();
    const q = imgParams(doc.querySelector("[data-oi-switcher-menu] img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(36)));
    expect(q.get("fit")).toBe("cover");
    unbind();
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

  it("applyBlocked, applySubscription, postEditDraft, settings welcome media, and story archive pass explicit thumbWidth params", async () => {
    const img = mirrorImg("acct-1");

    const blockedDoc = loadPage("settings/streaming/blocked");
    applyBlocked(blockedDoc, [{ id: 1, name: "Fan", username: "fan", avatar: AVATAR }], img, false);
    const blockedQ = imgParams(blockedDoc.querySelector("[data-oi-blocked] img")!.getAttribute("src"));
    expect(blockedQ.get("w")).toBe(String(thumbWidth(50)));
    expect(blockedQ.get("fit")).toBe("cover");

    const subDoc = loadPage("settings/subscription");
    applySubscription(
      subDoc,
      "settings/subscription",
      { promotions: { rows: [{ id: 1, message: "Hi", price: 3, canClaim: true }] } },
      { id: 1, name: "Ava", username: "ava", avatar: AVATAR },
      false,
      img,
    );
    const subQ = imgParams(subDoc.querySelector(".b-offer-join__bubble img")!.getAttribute("src"));
    expect(subQ.get("w")).toBe(String(thumbWidth(50)));
    expect(subQ.get("fit")).toBe("cover");

    const draft = postEditDraft({ id: 5, text: "Hi", media: [{ id: 12, type: "photo", files: { thumb: { url: THUMB } } }] }, img);
    const draftQ = imgParams(draft.thumbs[0]);
    expect(draftQ.get("w")).toBe(String(thumbWidth(64)));
    expect(draftQ.get("fit")).toBe("cover");

    const msgDoc = loadPage("settings/messaging");
    applyPageExtras(
      msgDoc,
      "messaging",
      {
        me: { canChat: true },
        settings: { replyOnSubscribe: true },
        templates: [{ template: "reply_on_subscribe", text: "Welcome", media: [{ id: 1, type: "photo", files: { preview: { url: THUMB } } }] }],
      },
      false,
      img,
    );
    const welcomeQ = imgParams(msgDoc.querySelector("[data-oi-welcome] img")!.getAttribute("src"));
    expect(welcomeQ.get("w")).toBe(String(thumbWidth(300)));
    expect(welcomeQ.get("fit")).toBeNull();

    const profDoc = loadPage("profile/index");
    const unbind = bindProfile(profDoc, {
      username: "ava",
      read: async () => [{ id: 1, media: [{ id: 2, type: "photo", files: { thumb: { url: THUMB } } }] }],
      img,
    });
    profDoc.querySelector<HTMLElement>("[data-oi-story-archive]")!.click();
    await new Promise((r) => setTimeout(r, 0));
    const archiveQ = imgParams(profDoc.querySelector("[data-oi-story-archive-box] img")!.getAttribute("src"));
    expect(archiveQ.get("w")).toBe(String(thumbWidth(96)));
    expect(archiveQ.get("fit")).toBeNull();
    unbind();
  });
});
