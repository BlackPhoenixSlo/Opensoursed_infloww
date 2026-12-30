"use client";


import { useEffect, type RefObject } from "react";

export const OF_CHROME_STYLE_ID = "oi-of-chrome";

export const OF_INSIGHTS_ATTR = "data-oi-insights";
export const OF_INSIGHTS_PX = 280;

export const FAN_INFO_PARAM = "fan_info";
export const chatRowHref = (fanId: string | number, query = "") =>
  `/of-manager/messages/chat?chat=${encodeURIComponent(String(fanId))}${query ? `&${query}` : ""}`;
export const fanInfoHref = (fanId: string | number, query = "") => `${chatRowHref(fanId, query)}&${FAN_INFO_PARAM}=1`;

export const OF_CHROME_CSS = `
.l-header{position:absolute!important;pointer-events:none!important;background:none!important}
.l-header>nav{opacity:0!important;visibility:hidden!important}
.main-wrapper{padding-bottom:env(safe-area-inset-bottom,0px)!important}
#content{border-right:none!important;max-width:100%!important}
#content:after{display:none!important}
.l-wrapper__content{margin-left:0!important;max-width:100%}
.container{max-width:100%!important;padding:0!important}
@media(min-width:1004px){
  .l-wrapper__sidebar{flex:1 0 300px!important;min-width:300px!important;max-width:none!important;margin-right:0!important;padding-right:16px!important}
}
@media(width < 1004px){
  #content .l-wrapper{display:block}
  .l-wrapper__holder-content{min-height:0}
  .l-wrapper__sidebar{position:static!important;height:auto!important;padding:16px}
  .m-queue-page .v-calendar-weekly__head-weekday:last-child{margin-right:0}
  #content>.l-container>.l-sidebar-column{position:relative;min-height:0;max-height:none}
  #content>.l-container>.l-sidebar-column>:is(.g-page__header,.b-tabs__nav){position:relative;top:auto}
  #content>.l-container>.l-sidebar-column .l-sidebar-column__scroll-section__inner{position:relative;max-height:max(180px,40vh)}
}
.l-main-content [data-oi-user] .b-tabs__nav__list{flex-wrap:wrap;row-gap:8px}
@media(width < 768px){
  .l-main-content .b-wrapper-recycle-scroller{flex-direction:column}
  .l-main-content .b-col-recycle-scroller.m-cols-2{width:100%!important;flex:none!important}
  .l-main-content [data-oi-user]{left:16px!important;max-width:calc(100% - 32px)!important}
  .l-main-content .b-col-recycle-scroller .vue-recycle-scroller__item-wrapper{padding:0!important}
}
@media(min-width:1004px){.b-chats__conversations-list{max-width:345px!important;flex:0 0 345px!important}}
@media(max-width:1003.98px){.b-chats__conversations-list{flex:1 1 auto!important}.b-chats__conversations-content.m-empty-chat{display:none!important}}
.b-chats__conversations{max-width:100%!important}
html[${OF_INSIGHTS_ATTR}] .b-chats__conversations{padding-right:${OF_INSIGHTS_PX}px!important}
html[${OF_INSIGHTS_ATTR}] .b-chats__conversations-content{max-width:none!important}
#content>*{max-width:100%!important;margin-left:0!important}
.banner_place,.b-login-posts-wrapper,.l-footer-static,.b-login-posts-outer,.contact_button.visible-lg{display:none!important}
.b-make-post__actions{min-width:0!important;max-width:100%!important}
.b-make-post__actions__btns{flex:0 1 auto!important;min-width:0!important;overflow-x:auto;overflow-y:hidden;scrollbar-width:none}
.b-make-post__actions .b-chat__btn-submit{flex:0 0 auto!important}
.b-chats__conversations-list .vue-recycle-scroller__item-view,.b-chats__conversations-list .vue-recycle-scroller__item-view .g-btn,.b-chats__conversations-list .swipeout .swipeout-content{will-change:auto!important}
.b-chats__conversations-list .vue-recycle-scroller__item-view .g-btn .g-icon{transform:none!important}
.g-btn,.vue-recycle-scroller.ready .vue-recycle-scroller__item-view,.swipeout .swipeout-action,.swipeout .swipeout-content,.l-wrapper__sidebar .b-profile__content__item,.l-wrapper__sidebar .b-profile__content__item:after,.b-profile-list,.g-page__header.m-real-sticky,.l-stories .swiper-slide,.swiper-button-prev,.swiper-button-next,.b-memory-post__body .b-post{will-change:auto!important}
.post_media .swiper-wrapper,.post_media .swiper-slide{transform:none!important}
`;

export function injectOfChrome(doc: Document | null | undefined): boolean {
  if (!doc?.head) return false;
  if (doc.getElementById(OF_CHROME_STYLE_ID)) return true;
  const style = doc.createElement("style");
  style.id = OF_CHROME_STYLE_ID;
  style.textContent = OF_CHROME_CSS;
  doc.head.appendChild(style);
  return true;
}

export function useOfChrome(frameRef: RefObject<HTMLIFrameElement | null>, src: string): void {
  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    let raf = 0;
    const apply = () => {
      cancelAnimationFrame(raf);
      injectOfChrome(frame.contentDocument);
    };
    const poll = () => {
      const doc = frame.contentDocument;
      // The fresh frame starts on about:blank; wait for the mirror page's own document.
      if (doc && doc.URL !== "about:blank" && injectOfChrome(doc)) return;
      raf = requestAnimationFrame(poll);
    };
    poll();
    frame.addEventListener("load", apply);
    return () => {
      cancelAnimationFrame(raf);
      frame.removeEventListener("load", apply);
    };
  }, [frameRef, src]);
}
