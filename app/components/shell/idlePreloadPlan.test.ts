import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/plugins.generated.register", () => ({
  PLUGINS: [
    {
      popoutModeRoutes: ["/messages-pro/mode"],
      idleDashboardRoutes: [{ href: "/growth/plugin-route", onlyfansOnly: true }],
    },
  ],
}));

import { buildIdlePreloadPlan } from "./idlePreloadPlan";

function keysOf(ctx: Parameters<typeof buildIdlePreloadPlan>[0]): string[] {
  return buildIdlePreloadPlan(ctx).map((t) => t.key);
}

describe("buildIdlePreloadPlan", () => {
  const prefetch = vi.fn();

  it("on / for a chatter on desktop with /messages-pro granted, preloads Messages Pro and its lazy chunks, not owner routes", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: true,
      desktop: true,
      grantedPages: new Set(["/", "/messages-pro"]),
      platform: "onlyfans",
      prefetch,
    });
    expect(keys).toContain("route:/messages-pro");
    expect(keys).not.toContain("route:/growth/vault-pro");
    expect(keys).not.toContain("route:/growth/smart-messages");
    expect(keys).not.toContain("route:/growth/plugin-route");
    expect(keys).not.toContain("route:/settings/account");
    expect(keys).not.toContain("route:/creators");
    expect(keys).toHaveLength(8);
  });

  it("on / for a chatter on phone, stays lean: mobile drawer, /messages-pro, and ChatSurface only", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: true,
      desktop: false,
      grantedPages: new Set(["/", "/messages-pro"]),
      platform: "onlyfans",
      prefetch,
    });
    expect(keys).toContain("route:/messages-pro");
    expect(keys).toHaveLength(3);
  });

  it("on / for a chatter denied /messages-pro, preloads neither /messages-pro nor chat chunks", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: true,
      desktop: false,
      grantedPages: new Set(["/"]),
      platform: "onlyfans",
      prefetch,
    });
    expect(keys).not.toContain("route:/messages-pro");
    expect(keys).toHaveLength(1);
  });

  it("on / for an owner on desktop, preloads Messages Pro and owner routes including plugin routes", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: false,
      desktop: true,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    expect(keys.filter((k) => k.startsWith("route:"))).toEqual([
      "route:/messages-pro",
      "route:/growth/vault-pro",
      "route:/settings/account",
      "route:/growth/plugin-route",
      "route:/growth/smart-messages",
      "route:/creators",
    ]);
  });

  it("on / for an owner on non-OnlyFans platform, omits onlyfans-only routes", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: false,
      desktop: true,
      grantedPages: null,
      platform: "fansly",
      prefetch,
    });
    expect(keys.filter((k) => k.startsWith("route:"))).toEqual([
      "route:/messages-pro",
      "route:/growth/vault-pro",
      "route:/settings/account",
      "route:/creators",
    ]);
  });

  it("on / for an owner on phone, stays lean: mobile drawer, Messages Pro + ChatSurface, Vault Pro, and Settings only", () => {
    const keys = keysOf({
      pathname: "/",
      chatterOnly: false,
      desktop: false,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    expect(keys.filter((k) => k.startsWith("route:"))).toEqual([
      "route:/messages-pro",
      "route:/growth/vault-pro",
      "route:/settings/account",
    ]);
    expect(keys).toHaveLength(5);
  });

  it("on /messages-pro warms composer overlays and skips popout mode routes", () => {
    const mpKeys = keysOf({
      pathname: "/messages-pro",
      chatterOnly: true,
      desktop: true,
      grantedPages: new Set(["/messages-pro"]),
      platform: "onlyfans",
      prefetch,
    });
    const modeKeys = keysOf({
      pathname: "/messages-pro/mode",
      chatterOnly: true,
      desktop: true,
      grantedPages: new Set(["/messages-pro"]),
      platform: "onlyfans",
      prefetch,
    });
    expect(mpKeys).toHaveLength(3);
    expect(modeKeys).toHaveLength(0);
  });

  it("preloads page-specific overlays on /growth/vault-pro, /growth/smart-messages, and /creators", () => {
    const vaultDesktop = keysOf({
      pathname: "/growth/vault-pro",
      chatterOnly: false,
      desktop: true,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    const vaultPhone = keysOf({
      pathname: "/growth/vault-pro",
      chatterOnly: false,
      desktop: false,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    const smart = keysOf({
      pathname: "/growth/smart-messages",
      chatterOnly: false,
      desktop: true,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    const creators = keysOf({
      pathname: "/creators",
      chatterOnly: false,
      desktop: true,
      grantedPages: null,
      platform: "onlyfans",
      prefetch,
    });
    expect(vaultDesktop).toHaveLength(6);
    expect(vaultPhone).toHaveLength(4);
    expect(smart).toHaveLength(1);
    expect(creators).toHaveLength(1);
  });
});
