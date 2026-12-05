import { act, createElement } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { POPOUT_FEATURES, POPOUT_WINDOW } from "./nav";
import { inNativeShell, install, leaveTarget, nativePlatform, nativeShare, shellTopic, useInNativeShell } from "./nativeShell";

const IPHONE_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 InflowwwwApp/com.inflowwww.app";
const ANDROID_UA =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP2A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0 Mobile Safari/537.36 InflowwwwApp/com.example.app";

function stubShell(platform: string, ua: string, native = true) {
  window.Capacitor = { isNativePlatform: () => native, getPlatform: () => platform, Plugins: {} };
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);
}

let undo: (() => void) | null = null;
const realOpen = window.open;

afterEach(() => {
  undo?.();
  undo = null;
  window.open = realOpen;
  delete window.Capacitor;
  vi.restoreAllMocks();
});

describe("detection", () => {
  it("a browser and the Desktop app are not the shell", () => {
    expect(inNativeShell()).toBe(false);
    expect(nativePlatform()).toBeNull();
    window.fasttShell = { isDesktop: true };
    expect(inNativeShell()).toBe(false);
    delete window.fasttShell;
  });

  it("Capacitor present but not native (web platform) is not the shell", () => {
    stubShell("web", IPHONE_UA, false);
    expect(inNativeShell()).toBe(false);
    expect(nativePlatform()).toBeNull();
  });

  it("the bridge's first script alone (no platform calls yet) is not the shell", () => {
    window.Capacitor = { Plugins: {} };
    expect(inNativeShell()).toBe(false);
  });

  it("the iOS shell reads as in-shell on ios with its Topic", () => {
    stubShell("ios", IPHONE_UA);
    expect(inNativeShell()).toBe(true);
    expect(nativePlatform()).toBe("ios");
    expect(shellTopic()).toBe("com.inflowwww.app");
  });

  it("the Android shell reads as in-shell on android with its Topic: nothing is iOS-only", () => {
    stubShell("android", ANDROID_UA);
    expect(inNativeShell()).toBe(true);
    expect(nativePlatform()).toBe("android");
    expect(shellTopic()).toBe("com.example.app");
    expect(renderHook(() => useInNativeShell()).result.current).toBe(true);
  });

  it("a native android Capacitor without the UA marker is in-shell, with no Topic", () => {
    stubShell("android", "Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36");
    expect(inNativeShell()).toBe(true);
    expect(nativePlatform()).toBe("android");
    expect(shellTopic()).toBeNull();
  });

  it("an unknown native platform is in-shell but names no platform", () => {
    stubShell("electron", IPHONE_UA);
    expect(inNativeShell()).toBe(true);
    expect(nativePlatform()).toBeNull();
  });
});

describe("leaveTarget", () => {
  const OLD = "https://app.inflowwww.com/messages-pro?x=1";
  it.each<[string, unknown, string, string | null]>([
    ["another https server", "https://other.example/", OLD, "https://other.example/"],
    ["no trailing slash, path and query dropped", "https://other.example:8443/a?b=1#c", OLD, "https://other.example:8443/"],
    ["already on the target", "https://app.inflowwww.com/", OLD, null],
    ["target differs only by path", "https://app.inflowwww.com/chat", OLD, null],
    ["same host, other port", "https://app.inflowwww.com:8443/", OLD, "https://app.inflowwww.com:8443/"],
    ["dev http", "http://localhost:3000/", OLD, "http://localhost:3000/"],
    ["not set", undefined, OLD, null],
    ["not a string", { href: "https://other.example/" }, OLD, null],
    ["empty", "", OLD, null],
    ["not a URL", "other.example", OLD, null],
    ["javascript:", "javascript:alert(1)", OLD, null],
    ["credentials", "https://u:p@other.example/", OLD, null],
    ["unparseable here", "https://other.example/", "not a url", null],
    ["target redirected to its own subdomain", "https://other.example/", "https://app.other.example/login", null],
    ["subdomain, other port", "https://other.example:8443/", "https://app.other.example/", "https://other.example:8443/"],
    ["lookalike host is not a subdomain", "https://other.example/", "https://evilother.example/", "https://other.example/"],
  ])("%s", (_l, raw, here, want) => {
    expect(leaveTarget(raw, here)).toBe(want);
  });

  it.each([
    ["https://app.target.example/", "https://app.target.example/messages", "https://target.example/"],
    ["https://app.target.example/", "https://app.target.example:443/messages", "https://target.example/"],
    ["https://app.target.example/", "https://new.target.example:443/login", null],
    ["https://app.target.example/", "https://target.example/messages", null],
    ["https://old.example/", "https://app.target.example/login", null],
    ["https://app.target.example/", "https://new.target.example/login", null],
    ["https://target.example/", "https://app.target.example/login", null],
  ])("handles arrival from %s at %s", (loaded, here, want) => {
    expect(leaveTarget("https://target.example/", here, loaded)).toBe(want);
  });

  it.each([
    ["https://app.old.example.test/login", "https://example.test/"],
    ["https://app.example.test/login", null],
  ])("checks parent-server arrival at %s", (here, want) => {
    expect(leaveTarget("https://example.test/", here, "https://old.example.test/")).toBe(want);
  });

  it("allows the old page after leaving once and still accepts a different target", () => {
    const old = "https://app.target.example/";
    const to = "https://target.example/";
    window.sessionStorage.setItem("native-shell:left-server", to);
    try {
      expect(leaveTarget(to, old + "messages", old)).toBeNull();
      expect(leaveTarget("https://other.example/", old, old)).toBe("https://other.example/");
    } finally {
      window.sessionStorage.removeItem("native-shell:left-server");
    }
  });
});

describe("shellTopic", () => {
  it.each([
    ["marker last", "Mozilla/5.0 Mobile/15E148 InflowwwwApp/com.inflowwww.app", "com.inflowwww.app"],
    ["marker mid-UA", "Mozilla/5.0 InflowwwwApp/com.example.App2 Safari/604.1", "com.example.App2"],
    ["no marker", "Mozilla/5.0 Mobile/15E148", null],
    ["empty appId", "Mozilla/5.0 InflowwwwApp/", null],
    ["underscore in appId", "Mozilla/5.0 InflowwwwApp/com.inflowwww_app", null],
    ["slash in appId", "Mozilla/5.0 InflowwwwApp/com.inflowwww/app", null],
    ["glued to another token", "Mozilla/5.0 XInflowwwwApp/com.inflowwww.app", null],
    ["wrong case", "Mozilla/5.0 inflowwwwapp/com.inflowwww.app", null],
  ])("%s", (_, ua, topic) => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);
    expect(shellTopic()).toBe(topic);
  });
});

describe("useInNativeShell", () => {
  function Probe() {
    return createElement("i", null, String(useInNativeShell()));
  }

  it("server render reads as in-shell so Shell-hidden UI never flashes inside the app", () => {
    expect(renderToString(createElement(Probe))).toContain("true");
  });

  it.each([
    ["false in a browser", false, "false"],
    ["true in the iOS shell", true, "true"],
  ])("hydrates the server markup to the truth without a recoverable error: %s", async (_, shell, settled) => {
    if (shell) stubShell("ios", IPHONE_UA);
    const el = document.createElement("div");
    el.innerHTML = renderToString(createElement(Probe));
    document.body.appendChild(el);
    const onRecoverableError = vi.fn();
    let root: ReturnType<typeof hydrateRoot> | undefined;
    await act(async () => {
      root = hydrateRoot(el, createElement(Probe), { onRecoverableError });
    });
    expect(el.textContent).toBe(settled);
    expect(onRecoverableError).not.toHaveBeenCalled();
    act(() => root?.unmount());
    el.remove();
  });
});

const ORIGIN = "http://localhost:3000";

function stubPage() {
  const assign = vi.fn();
  vi.spyOn(window, "location", "get").mockReturnValue({
    origin: ORIGIN, href: `${ORIGIN}/dashboard`, pathname: "/dashboard", search: "", assign,
  } as unknown as Location);
  const original = vi.fn(() => ({}) as Window);
  window.open = original;
  return { assign, original };
}

describe("install: window.open", () => {
  it.each([
    ["relative popout route", "/messages-pro/300/555?fanTab=Ann", `${ORIGIN}/messages-pro/300/555?fanTab=Ann`],
    ["absolute same-origin", `${ORIGIN}/of-manager?account=7`, `${ORIGIN}/of-manager?account=7`],
    ["URL object", new URL(`${ORIGIN}/groups/9`), `${ORIGIN}/groups/9`],
  ])("same-origin %s navigates the one window and returns null", (_, url, landed) => {
    stubShell("ios", IPHONE_UA);
    const { assign, original } = stubPage();
    undo = install();
    expect(window.open(url, POPOUT_WINDOW, POPOUT_FEATURES)).toBeNull();
    expect(assign).toHaveBeenCalledWith(landed);
    expect(original).not.toHaveBeenCalled();
  });

  it.each([
    ["empty, named popout", "", POPOUT_WINDOW],
    ["empty, no name", "", undefined],
    ["about:blank, named popout", "about:blank", POPOUT_WINDOW],
    ["about:blank, no name", "about:blank", undefined],
    ["no URL at all", undefined, undefined],
    ["ABOUT:blank, any case", "ABOUT:blank", POPOUT_WINDOW],
    ["about:blank with spaces", " about:blank ", undefined],
    ["about:blank with a tab inside", "a\tbout:blank", undefined],
    ["about:blank with a newline inside", "about:bla\nnk", POPOUT_WINDOW],
  ])("%s opens nothing and returns null", (_, url, name) => {
    stubShell("ios", IPHONE_UA);
    const { assign, original } = stubPage();
    undo = install();
    expect(window.open(url, name, POPOUT_FEATURES)).toBeNull();
    expect(original).not.toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it("cross-origin passes to the shell unchanged", () => {
    stubShell("ios", IPHONE_UA);
    const { assign, original } = stubPage();
    undo = install();
    window.open("https://www.google.com/search?q=x", "_blank", "noopener,noreferrer");
    window.open("http://127.0.0.1:3000/x", "_blank");
    expect(original.mock.calls).toEqual([
      ["https://www.google.com/search?q=x", "_blank", "noopener,noreferrer"],
      ["http://127.0.0.1:3000/x", "_blank"],
    ]);
    expect(assign).not.toHaveBeenCalled();
  });

  it("is idempotent and its uninstall restores the original", () => {
    stubShell("ios", IPHONE_UA);
    const { assign, original } = stubPage();
    const first = install();
    const wrapped = window.open;
    expect(install()).toBe(first);
    expect(window.open).toBe(wrapped);
    window.open("/x");
    expect(assign).toHaveBeenCalledTimes(1);
    first();
    expect(window.open).toBe(original);
    const again = install();
    expect(window.open).not.toBe(original);
    again();
    expect(window.open).toBe(original);
  });

  it("does nothing outside the shell (browser, Desktop app)", () => {
    const { assign, original } = stubPage();
    undo = install();
    expect(window.open).toBe(original);
    window.open("", POPOUT_WINDOW, POPOUT_FEATURES);
    window.open("/messages-pro", POPOUT_WINDOW, POPOUT_FEATURES);
    expect(original).toHaveBeenCalledTimes(2);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("install: target=_blank links", () => {
  function link(href: string, target = "_blank") {
    const a = document.createElement("a");
    a.href = href;
    a.target = target;
    const span = document.createElement("span");
    a.appendChild(span);
    document.body.appendChild(a);
    return { a, span };
  }
  function click(el: Element, init: MouseEventInit = {}) {
    const e = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0, ...init });
    el.dispatchEvent(e);
    return e;
  }

  afterEach(() => {
    cleanup();
    document.body.innerHTML = "";
  });

  it("a plain left-click on a same-origin _blank link navigates in place, also from a child element", () => {
    stubShell("ios", IPHONE_UA);
    const { assign } = stubPage();
    undo = install();
    const { a, span } = link(`${ORIGIN}/messages-pro/300/555?fanTab=Ann`);
    expect(click(a).defaultPrevented).toBe(true);
    expect(click(span).defaultPrevented).toBe(true);
    expect(assign.mock.calls).toEqual([
      [`${ORIGIN}/messages-pro/300/555?fanTab=Ann`],
      [`${ORIGIN}/messages-pro/300/555?fanTab=Ann`],
    ]);
  });

  it("modifier-clicks, other buttons, cross-origin and non-_blank links are untouched", () => {
    stubShell("ios", IPHONE_UA);
    const { assign } = stubPage();
    undo = install();
    const same = link(`${ORIGIN}/vault`).a;
    for (const mod of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
      expect(click(same, mod).defaultPrevented).toBe(false);
    }
    expect(click(link("https://onlyfans.com/x").a).defaultPrevented).toBe(false);
    expect(click(link(`${ORIGIN}/vault`, "").a).defaultPrevented).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });

  it("an app handler that already took the click (preventDefault) keeps it: no navigation", () => {
    stubShell("ios", IPHONE_UA);
    const { assign } = stubPage();
    undo = install();
    const { a } = link(`${ORIGIN}/proxy/image?u=1`);
    a.addEventListener("click", (e) => e.preventDefault());
    click(a);
    expect(assign).not.toHaveBeenCalled();
  });

  it("a React onClick that opens in-page (chat photo lightbox) wins over the takeover", () => {
    stubShell("ios", IPHONE_UA);
    const { assign } = stubPage();
    undo = install();
    const opened = vi.fn();
    render(
      createElement(
        "a",
        { href: `${ORIGIN}/proxy/image?u=1`, target: "_blank", onClick: (e: { preventDefault(): void }) => { e.preventDefault(); opened(); } },
        "photo",
      ),
    );
    fireEvent.click(screen.getByText("photo"));
    expect(opened).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it("does nothing outside the shell, and nothing after uninstall", () => {
    const { assign } = stubPage();
    install();
    expect(click(link(`${ORIGIN}/vault`).a).defaultPrevented).toBe(false);
    stubShell("ios", IPHONE_UA);
    install()();
    expect(click(link(`${ORIGIN}/vault`).a).defaultPrevented).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("nativeShare", () => {
  const URL_ = "https://inflowwww.com/s/abc";

  it("shares the url through the shell's Share plugin and resolves true", async () => {
    stubShell("ios", IPHONE_UA);
    const share = vi.fn().mockResolvedValue({});
    window.Capacitor!.Plugins.Share = { share };
    await expect(nativeShare(URL_)).resolves.toBe(true);
    expect(share).toHaveBeenCalledExactlyOnceWith({ url: URL_ });
  });

  it("resolves false with no shell or no Share plugin, so the caller copies", async () => {
    await expect(nativeShare(URL_)).resolves.toBe(false);
    const share = vi.fn().mockResolvedValue({});
    stubShell("web", IPHONE_UA, false);
    window.Capacitor!.Plugins.Share = { share };
    await expect(nativeShare(URL_)).resolves.toBe(false);
    expect(share).not.toHaveBeenCalled();
    stubShell("ios", IPHONE_UA);
    await expect(nativeShare(URL_)).resolves.toBe(false);
  });

  it("rejects when the user cancels the share sheet", async () => {
    stubShell("ios", IPHONE_UA);
    window.Capacitor!.Plugins.Share = { share: vi.fn().mockRejectedValue(new Error("Share canceled")) };
    await expect(nativeShare(URL_)).rejects.toThrow("Share canceled");
  });
});
