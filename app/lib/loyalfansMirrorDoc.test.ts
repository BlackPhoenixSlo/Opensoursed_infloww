import { describe, expect, it } from "vitest";

import { prepareLoyalfansDoc } from "./loyalfansMirrorDoc";

const PAGE = '<html class="cdk"><head></head><body class="mat"><app-root><app-header><header><nav data-oi-nav>menu</nav></header></app-header><h1>Your Model</h1></app-root></body></html>';
const NONE = { me: null, accountId: null };
const fresh = () => new DOMParser().parseFromString(PAGE, "text/html");
const theme = (doc: Document) => [doc.documentElement.getAttribute("data-theme"), doc.documentElement.className, doc.body.className];

describe("prepareLoyalfansDoc", () => {
  it("sets LoyalFans' own theme keys both ways on the same document", () => {
    const doc = fresh();
    prepareLoyalfansDoc(doc, { ...NONE, dark: true });
    expect(theme(doc)).toEqual(["dark", "cdk dark", "mat darkMode"]);
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    expect(theme(doc)).toEqual(["light", "cdk", "mat"]);
  });

  it("adds its style once and leaves the placeholders", () => {
    const doc = fresh();
    prepareLoyalfansDoc(doc, { ...NONE, dark: true });
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    expect(doc.querySelectorAll("style")).toHaveLength(1);
    expect(doc.querySelector("h1")!.textContent).toBe("Your Model");
  });

  it("hides LoyalFans' whole top bar and pulls the page up by its height", () => {
    const frame = document.body.appendChild(document.createElement("iframe"));
    const doc = frame.contentDocument!;
    doc.body.innerHTML = fresh().body.innerHTML;
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    const style = (sel: string) => frame.contentWindow!.getComputedStyle(doc.querySelector(sel)!);
    expect(style("nav").display).toBe("none");
    expect(style("app-header header").display).toBe("none");
    expect(style("app-root").marginTop).toBe("-56px");
    frame.remove();
  });

  it.each([
    ["1085px", "auto", "auto", "0px"],
    ["auto", "921px", "0px", "auto"],
    ["120px", "auto", "120px", "auto"],
    ["auto", "137px", "auto", "137px"],
  ])("ties a menu captured at right %s, left %s to the nearer side of the frame", (right, left, toRight, toLeft) => {
    const doc = fresh();
    doc.body.innerHTML = `<div class="cdk-overlay-connected-position-bounding-box" style="top:10px;right:${right};left:${left};width:355px"></div>`;
    for (const dark of [true, false]) prepareLoyalfansDoc(doc, { ...NONE, dark });
    const { style } = doc.querySelector<HTMLElement>("div")!;
    expect([style.right, style.left, style.width]).toEqual([toRight, toLeft, "355px"]);
  });

  it("brings a calendar pane back into the frame and leaves a pane held by its left edge", () => {
    const doc = fresh();
    doc.body.innerHTML = '<div class="cdk-overlay-connected-position-bounding-box"><p class="cdk-overlay-pane" style="right:790px"></p><i class="cdk-overlay-pane" style="left:854px"></i></div>';
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    expect([doc.querySelector("p")!.style.left, doc.querySelector("p")!.style.right]).toEqual(["0px", "auto"]);
    expect(doc.querySelector("i")!.style.left).toBe("854px");
  });

  it("hides the tooltip that was open when the page was captured", () => {
    const frame = document.body.appendChild(document.createElement("iframe"));
    const doc = frame.contentDocument!;
    doc.body.innerHTML = '<div class="tooltip">Filters</div>';
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    expect(frame.contentWindow!.getComputedStyle(doc.querySelector(".tooltip")!).display).toBe("none");
    frame.remove();
  });

  it("keeps the phone rules inside the phone width", () => {
    const frame = document.body.appendChild(document.createElement("iframe"));
    const doc = frame.contentDocument!;
    prepareLoyalfansDoc(doc, { ...NONE, dark: false });
    const rules = [...doc.styleSheets[0].cssRules];
    const phone = rules.filter((rule) => "media" in rule && (rule as CSSMediaRule).media.mediaText.includes("767px")) as CSSMediaRule[];
    expect(phone).toHaveLength(1);
    const selectors = [...phone[0].cssRules].map((rule) => (rule as CSSStyleRule).selectorText);
    expect(selectors).toContain("app-mass-message-sidebar");
    expect(rules.map((rule) => (rule as CSSStyleRule).selectorText)).not.toContain("app-mass-message-sidebar");
    const at = (width: string) => (rules as CSSMediaRule[]).filter((rule) => rule.media?.mediaText.includes(width)).flatMap((rule) => [...rule.cssRules].map((r) => (r as CSSStyleRule).selectorText));
    expect(at("999.98px")).toEqual([".cdk-overlay-connected-position-bounding-box", ".cdk-overlay-connected-position-bounding-box>.cdk-overlay-pane"]);
    expect(at("1279.98px")).toContain(".messages-content-user .messages-user.active .messages-user-wrapper");
    frame.remove();
  });
});

describe("prepareLoyalfansDoc with a linked Creator", () => {
  const OWN = `<div class="menu-profile"><img class="avatar" data-oi-avatar src="blank.png"><b class="user-display-name"><span class="ellipsis"> @yourmodel </span><span class="user-handle ellipsis"> @yourmodel </span></b></div>
    <div class="username-field-wrapper"><mat-hint> @yourmodel </mat-hint></div>
    <h2 class="user-info__name"> @yourmodel </h2><span class="user-info__slug"> @yourmodel </span><a class="username"><h1> @yourmodel </h1><h2 class="user-handle"> @yourmodel </h2></a>
    <p class="fan">@fan1</p><img class="fan-avatar" src="blank.png">
    <div class="cover-wrapper"><img class="default-cover-photo" src="blank.png"><img class="cover-logo" src="logo.svg"></div>`;
  const ME = { name: "Ava Test", username: "ava_test", avatar: "https://public-cdn2.loyalfans.com/a.jpg" };
  const mount = () => {
    const frame = document.body.appendChild(document.createElement("iframe"));
    const doc = frame.contentDocument!;
    doc.body.innerHTML = OWN;
    return { frame, doc, text: (sel: string) => doc.querySelector(sel)!.textContent!.trim() };
  };

  it("puts the name in the name spots and @handle in the handle spots, fans untouched", () => {
    const { frame, doc, text } = mount();
    prepareLoyalfansDoc(doc, { me: ME, accountId: "la", dark: false });
    expect([text(".ellipsis"), text(".user-info__name"), text("h1")]).toEqual(["Ava Test", "Ava Test", "Ava Test"]);
    expect([text(".user-display-name .user-handle"), text(".user-info__slug"), text("h2.user-handle"), text("mat-hint")]).toEqual(["@ava_test", "@ava_test", "@ava_test", "@ava_test"]);
    expect(text(".fan")).toBe("@fan1");
    expect(doc.body.textContent).not.toContain("@yourmodel");
    frame.remove();
  });

  it("swaps the avatar through the image proxy and keeps the site's plain cover with its logo", () => {
    const { frame, doc } = mount();
    prepareLoyalfansDoc(doc, { me: ME, accountId: "la", dark: false });
    const src = (sel: string) => decodeURIComponent(doc.querySelector(sel)!.getAttribute("src")!);
    expect(src(".avatar")).toContain(ME.avatar);
    expect(src(".avatar")).not.toMatch(/^https?:/);
    expect([src(".fan-avatar"), src(".default-cover-photo")]).toEqual(["blank.png", "blank.png"]);
    expect(frame.contentWindow!.getComputedStyle(doc.querySelector(".cover-logo")!).display).not.toBe("none");
    frame.remove();
  });

  it("keeps the placeholder for each value the site left empty", () => {
    const { frame, doc, text } = mount();
    prepareLoyalfansDoc(doc, { me: { name: " ", username: null, avatar: null }, accountId: "la", dark: false });
    expect([text("h1"), text(".user-info__slug")]).toEqual(["@yourmodel", "@yourmodel"]);
    expect(doc.querySelector(".avatar")!.getAttribute("src")).toBe("blank.png");
    frame.remove();
  });
});
