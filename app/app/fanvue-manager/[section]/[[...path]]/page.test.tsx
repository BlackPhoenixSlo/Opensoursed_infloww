import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
  redirect: (to: string) => {
    throw new Error(`NEXT_REDIRECT ${to}`);
  },
}));
vi.mock("@/components/fanvue-manager/FanvueManagerPage", () => ({ FanvueManagerPage: () => null }));

import { FanvueManagerPage } from "@/components/fanvue-manager/FanvueManagerPage";
import { NOTIFICATION_TYPES, inventoryRow } from "@/lib/fanvueManagerRoute";
import Page, { generateMetadata } from "./page";

const doc = readFileSync(join(__dirname, "../../../../../docs/fanvue-mirror-routes.md"), "utf8");
const DOC_ROUTES = [...new Set([...doc.split("## Creator routes")[1].split("\n## ")[0].matchAll(/^\| `([^`]+)` \|/gm)].map((m) => m[1]))];
const SAMPLE: Record<string, readonly string[]> = {
  "{username}": ["profile"], "{isoDay}": ["2024-02-29"], "{type}": NOTIFICATION_TYPES,
};
const concrete = (pattern: string): string[] => {
  let urls = [(inventoryRow(pattern)?.at ?? pattern).split("?")[0]];
  for (const seg of urls[0].match(/\{[^}]+\}/g) ?? []) urls = urls.flatMap((u) => (SAMPLE[seg] ?? ["x-1"]).map((v) => u.replace(seg, v)));
  return urls;
};

const props = (section: string, path?: string[], creator?: string) => ({
  params: Promise.resolve({ section, path }),
  searchParams: Promise.resolve(creator ? { creator } : {}),
});
const open = (section: string, path?: string[], creator?: string) => Page(props(section, path, creator));

describe("/fanvue-manager/[section]/[[...path]]", () => {
  it("home renders the Home page", async () => {
    const el = (await open("home")) as ReactElement<{ pageKey: string; title: string }>;
    expect(el.type).toBe(FanvueManagerPage);
    expect(el.props).toEqual({ pageKey: "/home", title: "Home" });
  });

  it.each([
    ["insights", undefined, "/insights", "Insights"],
    ["vault", undefined, "/vault", "Vault"],
    ["settings", ["account"], "/settings/account", "Account"],
    ["settings", undefined, "/settings", "Settings"],
    ["create", undefined, "/create", "New post"],
  ])("%s %s renders its page", async (section, path, pageKey, title) => {
    const el = (await open(section, path)) as ReactElement<{ pageKey: string; title: string }>;
    expect(el.type).toBe(FanvueManagerPage);
    expect(el.props).toEqual({ pageKey, title });
  });

  it("an alias redirects to its page, keeping ?creator=", async () => {
    await expect(open("settings", ["connect-management"], "B")).rejects.toThrow("NEXT_REDIRECT /fanvue-manager/connect-manager?creator=B");
    await expect(open("my-ai", ["chat"])).rejects.toThrow(/^NEXT_REDIRECT \/fanvue-manager\/my-ai$/);
    expect(await generateMetadata(props("my-ai", ["chat"]))).toEqual({});
  });

  it("the tab title reads 'Fanvue Manager: <page>'", async () => {
    expect(await generateMetadata(props("home"))).toEqual({ title: "Fanvue Manager: Home" });
    expect(await generateMetadata(props("nope"))).toEqual({});
  });

  it.each([
    ["nope", undefined],
    ["home", ["x"]],
    ["feed", undefined],
    ["settings", ["nope"]],
    ["notifications", ["bogus"]],
    ["settings", ["payments"]],
    ["discover", undefined],
    ["vault", ["x"]],
    ["__proto__", undefined],
  ])("answers 404 for %s %s", async (section, path) => {
    await expect(open(section, path)).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it.each(DOC_ROUTES.filter((p) => !p.includes("?")))("%s: concrete samples land as their kind says", async (pattern) => {
    const { kind } = inventoryRow(pattern)!;
    for (const url of concrete(pattern)) {
      const [section, ...path] = url.slice(1).split("/");
      const out = open(section, path, "c");
      if (kind === "hidden") await expect(out, url).rejects.toThrow("NEXT_NOT_FOUND");
      else if (kind === "alias") await expect(out, url).rejects.toThrow(/^NEXT_REDIRECT \/fanvue-manager\/[a-z-/]+\?creator=c$/);
      else expect(((await out) as ReactElement<{ pageKey: string }>).props.pageKey, url).toBe(pattern);
    }
  });
});
