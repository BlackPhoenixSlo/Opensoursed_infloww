import { describe, expect, it } from "vitest";

import { type FgAction, fgInit, fgMsAt, fgReduce, slowInit, slowName, slowReduce, type SlowAction } from "./perfSignals";

describe("fgReduce", () => {
  it.each<[string, boolean, FgAction[], number, number]>([
    ["visible all along", true, [], 1000, 1000],
    ["hidden all along", false, [], 1000, 0],
    ["hidden span excluded", true, [{ type: "hidden", at: 300 }, { type: "visible", at: 800 }], 1000, 500],
    ["still hidden at read", true, [{ type: "hidden", at: 400 }], 1000, 400],
    ["repeat visible keeps first start", true, [{ type: "visible", at: 500 }], 1000, 1000],
    ["repeat hidden counts once", true, [{ type: "hidden", at: 200 }, { type: "hidden", at: 700 }], 1000, 200],
    ["opened hidden then shown", false, [{ type: "visible", at: 600 }], 1000, 400],
    ["clock going back never negative", true, [{ type: "hidden", at: -50 }], 0, 0],
  ])("%s", (_n, visible, actions, at, want) => {
    expect(fgMsAt(actions.reduce(fgReduce, fgInit(visible, 0)), at)).toBe(want);
  });
});

describe("slowReduce", () => {
  const e = (id: number, name: string, duration: number): SlowAction => ({ type: "entry", id, name, duration });
  it.each<[string, SlowAction[], Record<string, number>]>([
    ["under 200 ms ignored", [e(1, "button", 199)], {}],
    ["200 ms counted", [e(1, "button", 200)], { button: 1 }],
    ["one interaction, many entries, counted once", [e(1, "button", 250), e(1, "button", 300)], { button: 1 }],
    ["non-interaction entry ignored", [e(0, "button", 900)], {}],
    ["per name", [e(1, "button", 250), e(2, "link", 300), e(3, "button", 400)], { button: 2, link: 1 }],
    ["unnamed bucket", [e(4, "", 250)], { "": 1 }],
    ["drain resets", [e(1, "button", 250), { type: "drain" }, e(2, "link", 300)], { link: 1 }],
    ["same interaction across a drain counted once", [e(1, "button", 250), { type: "drain" }, e(1, "button", 300)], {}],
  ])("%s", (_n, actions, want) => {
    expect(actions.reduce(slowReduce, slowInit()).counts).toEqual(want);
  });

  it("tracks maxMs, maxInputMs, maxProcMs per (name, normalized route) bucket and updates maxima for repeat interactionId before drain", () => {
    const actions: SlowAction[] = [
      { type: "entry", id: 1, name: "button", duration: 240.4, inputMs: 12.6, procMs: 80.2, route: "/messages-pro/1/2" },
      { type: "entry", id: 2, name: "button", duration: 512.8, inputMs: 9.1, procMs: 210.7, route: "/messages-pro/9/8" },
      { type: "entry", id: 2, name: "button", duration: 750.2, inputMs: 18.4, procMs: 320.5, route: "/messages-pro/9/8" },
      { type: "entry", id: 3, name: "button", duration: 220, inputMs: 5, procMs: 40, route: "/analytics/acct-1" },
    ];
    const s = actions.reduce(slowReduce, slowInit());
    expect(s.counts).toEqual({ button: 3 });
    expect(Object.values(s.buckets)).toEqual([
      { name: "button", count: 2, maxMs: 750.2, maxInputMs: 18.4, maxProcMs: 320.5, route: "/messages-pro/{id}/{id}" },
      { name: "button", count: 1, maxMs: 220, maxInputMs: 5, maxProcMs: 40, route: "/analytics/{id}" },
    ]);
    const drained = slowReduce(s, { type: "drain" });
    expect(drained.buckets).toEqual({});
    expect(slowReduce(drained, { type: "entry", id: 2, name: "button", duration: 999 }).buckets).toEqual({});
  });
});

describe("slowName", () => {
  function el(html: string): Element {
    document.body.innerHTML = html;
    return document.querySelector("[data-hit]")!;
  }
  it.each([
    ["nearest named element wins", '<div data-track="tab"><button><span data-hit>x</span></button></div>', "button"],
    ["decorative img inside tracked button resolves tracked button", '<button data-track="vault-tile"><img alt="" aria-hidden="true" data-hit></button>', "vault-tile"],
    ["meaningful img still resolves img", '<img alt="preview" data-hit>', "img"],
    ["data-track on target", '<button data-track="menuitem" data-hit>x</button>', "menuitem"],
    ["unregistered data-track falls through to role", '<button data-track="Sentinel_Q7" data-hit>x</button>', "button"],
    ["explicit role", '<div role="checkbox"><span data-hit>x</span></div>', "checkbox"],
    ["link needs href", '<a href="/x"><span data-hit>x</span></a>', "link"],
    ["input type", '<input type="search" data-hit>', "searchbox"],
    ["select", '<select data-hit></select>', "combobox"],
    ["textarea", '<textarea data-hit>secret text</textarea>', "textbox"],
    ["label resolves associated checkbox control", '<label><input type="checkbox"><span data-hit>Hide $0</span></label>', "checkbox"],
    ["deeply nested click past depth 12 resolves outer data-track",
      '<div data-track="dialog-backdrop"><div><div><div><div><div><div><div><div><div><div><div><div><div><span data-hit>x</span></div></div></div></div></div></div></div></div></div></div></div></div></div></div>',
      "dialog-backdrop"],
    ["nothing interactive", '<div><span data-hit>secret text</span></div>', ""],
  ])("%s", (_n, html, want) => {
    expect(slowName(el(html))).toBe(want);
  });

  it("null target", () => {
    expect(slowName(null)).toBe("");
  });
});
