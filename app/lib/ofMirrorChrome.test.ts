import { describe, expect, it } from "vitest";
import { OF_CHROME_CSS, OF_CHROME_STYLE_ID, injectOfChrome } from "./ofMirrorChrome";

describe("injectOfChrome", () => {
  it("adds Infloww's nav-hiding stylesheet to the page once", () => {
    document.head.innerHTML = "";
    expect(injectOfChrome(document)).toBe(true);
    expect(injectOfChrome(document)).toBe(true);
    const styles = document.head.querySelectorAll(`#${OF_CHROME_STYLE_ID}`);
    expect(styles).toHaveLength(1);
    expect(styles[0].textContent).toContain(".l-header>nav{opacity:0!important;visibility:hidden!important}");
    expect(styles[0].textContent).toContain(".l-wrapper__content{margin-left:0!important");
  });

  it("reserves the 300px sidebar only in a two-column frame and stacks narrow pages", () => {
    injectOfChrome(document);
    const sheet = document.querySelector<HTMLStyleElement>(`#${OF_CHROME_STYLE_ID}`)!.sheet!;
    const rules = Array.from(sheet.cssRules);
    const media = (query: string) => rules
      .filter((rule): rule is CSSMediaRule => rule instanceof CSSMediaRule && rule.conditionText.replaceAll(" ", "") === query)
      .flatMap((rule) => Array.from(rule.cssRules));
    const style = (list: CSSRule[], selector: string) =>
      list.find((rule): rule is CSSStyleRule => rule instanceof CSSStyleRule && rule.selectorText === selector)?.style;
    expect(style(rules, ".l-wrapper__sidebar")?.minWidth).toBeFalsy();
    expect(style(media("(min-width:1004px)"), ".l-wrapper__sidebar")?.minWidth).toBe("300px");
    const narrow = media("(width<1004px)");
    expect(style(narrow, "#content .l-wrapper")?.display).toBe("block");
    expect(style(narrow, ".l-wrapper__sidebar")?.position).toBe("static");
  });

  it("keeps the chat list's 345px column only from OF's 1004px two-pane width; below it the list fills, no empty pane", () => {
    const css = OF_CHROME_CSS.replace(/@media[^{]*\{(?:[^{}]*\{[^}]*\})*\s*\}/g, "");
    expect(css).not.toContain(".b-chats__conversations-list{");
    expect(OF_CHROME_CSS).toContain("@media(min-width:1004px){.b-chats__conversations-list{max-width:345px!important;flex:0 0 345px!important}}");
    expect(OF_CHROME_CSS).toContain("@media(max-width:1003.98px){.b-chats__conversations-list{flex:1 1 auto!important}.b-chats__conversations-content.m-empty-chat{display:none!important}}");
  });

  it("scopes the recycle-layer overrides to the chat list", () => {
    const prefix = ".b-chats__conversations-list ";
    expect(OF_CHROME_CSS).toContain(
      [".vue-recycle-scroller__item-view", ".vue-recycle-scroller__item-view .g-btn", ".swipeout .swipeout-content"]
        .map((selector) => prefix + selector).join(",") + "{will-change:auto!important}",
    );
    expect(OF_CHROME_CSS).toContain(
      prefix + ".vue-recycle-scroller__item-view .g-btn .g-icon{transform:none!important}",
    );
  });

  it("clears gratuitous permanent will-change and stationary swiper 3d layers across mirror pages", () => {
    expect(OF_CHROME_CSS).toContain(".g-btn,.vue-recycle-scroller.ready .vue-recycle-scroller__item-view");
    expect(OF_CHROME_CSS).toContain(".l-wrapper__sidebar .b-profile__content__item");
    expect(OF_CHROME_CSS).toContain(".post_media .swiper-wrapper,.post_media .swiper-slide{transform:none!important}");
  });

  it("waits for a document with a head", () => {
    expect(injectOfChrome(null)).toBe(false);
  });
});
