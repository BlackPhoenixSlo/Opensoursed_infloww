import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { OF_MIRROR_SECTIONS } from "./of-mirror-pages";
import { applyPageExtras, applySettings, SETTINGS_MAP } from "./ofMirrorSettings";

const doc = (html: string) => {
  document.body.innerHTML = html;
  return document;
};
const input = (d: Document, id: string) => d.getElementById(id) as HTMLInputElement;

describe("applySettings", () => {
  it("sets checkboxes from /users/me/settings and leaves unmapped or missing ones alone", () => {
    const d = doc(`
      <input id="setting_isAutoFollowBack" type="checkbox">
      <input id="setting_unfollowAutoFollowBack" type="checkbox" checked>
      <input id="setting_recommenderReward" type="checkbox" checked>
      <input id="setting_sendAwardsTop1" type="checkbox">
      <input id="setting_sendAwardsTop5" type="checkbox" checked>
      <input id="dark_mode_switcher" type="checkbox" checked>`);
    applySettings(d, "fans", {
      settings: { isAutoFollowBack: true, unfollowAutoFollowBack: false, recommenderReward: null, sendAwardsTop1: true, streamingRtmpKey: "k" },
    });
    expect(input(d, "setting_isAutoFollowBack").checked).toBe(true);
    expect(input(d, "setting_unfollowAutoFollowBack").checked).toBe(false);
    expect(input(d, "setting_recommenderReward").checked).toBe(false);
    expect(input(d, "setting_sendAwardsTop1").checked).toBe(true);
    expect(input(d, "setting_sendAwardsTop5").checked).toBe(true);
    expect(input(d, "dark_mode_switcher").checked).toBe(true);
  });

  it("sets /users/me checkboxes, text inputs, the watermark help line and the position select", () => {
    const d = doc(`
      <input id="hasWatermarkPhoto" type="checkbox">
      <input id="hasWatermarkVideo" type="checkbox" checked>
      <div class="v-input"><input id="input-watermark-text" type="text"><p class="g-input__help"> Current: yourmodel </p></div>
      <div class="v-select"><div class="v-select__selection">Bottom right</div><input type="hidden" name="watermark_position" value="bottom_right"></div>`);
    applySettings(d, "security/watermarks", {
      me: { hasWatermarkPhoto: true, hasWatermarkVideo: false, watermarkText: "OnlyFans.com/live", watermarkPosition: "top_left" },
    });
    expect(input(d, "hasWatermarkPhoto").checked).toBe(true);
    expect(input(d, "hasWatermarkVideo").checked).toBe(false);
    expect(d.querySelector(".g-input__help")!.textContent).toBe(" Current: OnlyFans.com/live ");
    expect(input(d, "input-watermark-text").value).toBe("");
    expect(d.querySelector<HTMLInputElement>("[name=watermark_position]")!.value).toBe("top_left");
    expect(d.querySelector(".v-select__selection")!.textContent).toBe("Top left");

    document.documentElement.innerHTML = readFileSync(resolve(__dirname, "../public/of-mirror/pages/settings/security/watermarks/state-options.html"), "utf8");
    const marked = () =>
      [...document.querySelectorAll("[role=listbox] .v-list-item")]
        .filter((i) => i.classList.contains("v-list-item--active") || i.getAttribute("aria-selected") === "true")
        .map((i) => [i.textContent?.trim(), i.className.includes("primary--text"), i.getAttribute("aria-selected")]);
    expect(marked()).toEqual([]);
    expect(document.querySelector(".v-select__selection")!.textContent).toBe("");
    expect(document.querySelector<HTMLInputElement>("[name=watermark_position]")!.value).toBe("");
    applySettings(document, "security/watermarks/state-options", { me: { watermarkPosition: "middle_left" } });
    expect(marked()).toEqual([["Middle left", true, "true"]]);
    expect(document.querySelector(".v-select__selection")!.textContent).toBe("Middle left");

    const p = doc(`
      <div class="v-input"><fieldset><legend style="width: 0px;"></legend></fieldset><label class="v-label">Website URL</label><div class="g-input__wrapper"><input id="input-website" type="text"><div class="v-counter">0 / 100</div></div></div>
      <div class="v-input v-input--is-label-active v-input--is-dirty"><label class="v-label v-label--active">Location</label><input id="input-location" type="text" value="x"></div>`);
    applySettings(p, "profile", { me: { website: "https://example.com", location: "" } });
    expect(input(p, "input-website").value).toBe("https://example.com");
    expect(p.querySelector(".v-counter")!.textContent).toBe("19 / 100");
    expect(input(p, "input-website").closest(".v-input")!.className).toBe("v-input v-input--is-label-active v-input--is-dirty");
    expect(p.querySelector("#input-website")!.closest(".v-input")!.querySelector(".v-label")!.className).toBe("v-label v-label--active");
    expect(p.querySelector("legend")!.style.width).toBe("6px");
    expect(input(p, "input-location").closest(".v-input")!.className).toBe("v-input");
    expect(input(p, "input-location").closest(".v-input")!.querySelector(".v-label")!.className).toBe("v-label");
  });

  it("reads per-transport notification toggles by code", () => {
    const d = doc(`
      <input id="toggle_new_tips" type="checkbox">
      <input id="toggle_new_comment" type="checkbox" checked>
      <input id="toggle_new_stream" type="checkbox" checked>`);
    applySettings(d, "notifications/toast", {
      "notifications:toast": [
        { code: "a", items: [{ code: "new_tips", isEnabled: true }] },
        { code: "b", items: [{ code: "new_comment", isEnabled: false }] },
      ],
    });
    expect(input(d, "toggle_new_tips").checked).toBe(true);
    expect(input(d, "toggle_new_comment").checked).toBe(false);
    expect(input(d, "toggle_new_stream").checked).toBe(true);
  });

  it("checks the matching radio and maps story replies", () => {
    const d = doc(`
      <input id="allowSubscribers" name="allow_costreaming" type="radio" value="subscribers" checked>
      <input id="allowFriends" name="allow_costreaming" type="radio" value="friends">
      <input id="allowNobody" name="allow_costreaming" type="radio" value="nobody">`);
    applySettings(d, "streaming", { settings: { coStreamingRequestFrom: "friends" } });
    expect(["allowSubscribers", "allowFriends", "allowNobody"].map((id) => input(d, id).checked)).toEqual([false, true, false]);

    const s = doc(`<input id="show_subscribes_offers" type="checkbox">`);
    applySettings(s, "story", { story: { allowReplyFrom: "subscribers" } });
    expect(input(s, "show_subscribes_offers").checked).toBe(true);
    applySettings(s, "story", { story: { allowReplyFrom: "nobody" } });
    expect(input(s, "show_subscribes_offers").checked).toBe(false);
  });
});

describe("Messaging (OF's settings-messaging.js)", () => {
  const page = () =>
    doc(readFileSync(resolve(__dirname, "../public/of-mirror/pages/settings/messaging.html"), "utf8").replace(/^[\s\S]*?<body[^>]*>/, ""));

  it("the welcome message's media: each still above the text, read-only, through the image proxy; a voice note none", () => {
    const d = page();
    const media = [
      { id: 1, type: "photo", files: { preview: { url: "https://cdn.example.invalid/p1.jpg" }, thumb: { url: "https://cdn.example.invalid/t1.jpg" } } },
      { id: 2, type: "video", files: { full: { url: "https://cdn.example.invalid/v2.mp4" }, preview: { url: "https://cdn.example.invalid/v2.jpg" } } },
      { id: 3, type: "audio", files: { full: { url: "https://cdn.example.invalid/a3.mp3" } } },
    ];
    const run = (text: string) =>
      applyPageExtras(
        d,
        "messaging",
        { me: { subscribePrice: 5, canChat: true }, settings: { replyOnSubscribe: true }, templates: [{ id: "1", template: "reply_on_subscribe", text, media }] },
        true, (u) => `/img?u=${encodeURIComponent(u)}`,
      );
    run("<p>Synthetic hello</p>");
    run("<p>Synthetic hello</p>");
    const msg = d.querySelector(".b-settings__message .b-chat__message")!;
    expect(msg.className).toBe("b-chat__message m-has-media m-photo m-text m-from-me");
    const body = msg.querySelector(".b-chat__message__body")!;
    expect([...body.children].map((c) => c.className)).toEqual([
      "b-chat__message__media-wrapper",
      "b-chat__message__media-wrapper",
      "b-chat__message__text-wrapper",
    ]);
    expect([...body.querySelectorAll("img")].map((i) => i.getAttribute("src"))).toEqual([
      `/img?u=${encodeURIComponent("https://cdn.example.invalid/p1.jpg")}`,
      `/img?u=${encodeURIComponent("https://cdn.example.invalid/v2.jpg")}`,
    ]);
    run("");
    expect(d.querySelector(".b-settings__message .b-chat__message")!.className).toBe("b-chat__message m-has-media m-photo m-from-me");
    expect(d.querySelector(".b-settings__message .b-chat__message__text-wrapper")).toBeNull();
  });

});

describe("SETTINGS_MAP", () => {
  it("names only mirrored pages and controls that exist in them", () => {
    const pages = OF_MIRROR_SECTIONS.settings.pages;
    for (const [page, entries] of Object.entries(SETTINGS_MAP)) {
      expect(Object.hasOwn(pages, page), page).toBe(true);
      const html = readFileSync(resolve(__dirname, `../public/of-mirror/pages/settings/${page}.html`), "utf8");
      for (const key of Object.keys(entries)) {
        expect(html.includes(`id="${key}"`) || html.includes(`name="${key}"`), `${page}: ${key}`).toBe(true);
      }
    }
  });
});

describe("the disabled sort menus (state-kebab)", () => {
  it("show OF's default sort checked: Created, Descending", () => {
    for (const page of ["tracking-links", "trial-links"]) {
      document.documentElement.innerHTML = readFileSync(resolve(__dirname, `../public/of-mirror/pages/settings/subscription/${page}/state-kebab.html`), "utf8");
      const checked = [...document.querySelectorAll<HTMLInputElement>(".m-radio-dropdown-item input[type=radio]")].filter((r) => r.checked);
      expect(checked.map((r) => [r.labels?.[0]?.textContent?.trim() ?? r.closest(".m-radio-dropdown-item")?.textContent?.trim(), r.disabled]), page).toEqual([
        ["Created", true],
        ["Descending", true],
      ]);
    }
  });
});

describe("Edit profile's header and avatar icons", () => {
  it("stay disabled with the tooltip but are not dimmed (OF shows them at full opacity)", () => {
    document.documentElement.innerHTML = readFileSync(resolve(__dirname, "../public/of-mirror/pages/settings/profile.html"), "utf8");
    const icons = [...document.querySelectorAll<HTMLButtonElement>(".b-profile__header button.m-light, .b-profile__user button.m-light")];
    expect(icons.length).toBeGreaterThanOrEqual(3);
    for (const b of icons) expect([b.disabled, b.title, b.style.opacity]).toEqual([true, "Not available in Inflowwww yet", "1"]);
  });
});

