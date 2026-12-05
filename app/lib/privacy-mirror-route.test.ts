import { describe, expect, it, vi } from "vitest";

const LABELS = vi.hoisted((): Record<string, string> => ({
  "/privacy-manager/home": "Homepage",
  "/privacy-manager/chat": "Messages",
  "/privacy-manager/settings": "Settings",
  "/privacy-manager/vault": "Media Vault",
}));
vi.mock("@/lib/nav", () => ({ findNavLink: (href: string) => (LABELS[href] ? { href, label: LABELS[href] } : undefined) }));

import type { PrivacyMirrorSection } from "@/lib/privacy-mirror-pages";
import { privacyRouteOf } from "./privacy-mirror-route";

const TABLE: Record<string, PrivacyMirrorSection> = {
  home: { index: "", pages: { "": "Home", "state-post-create": "Home: Post create" } },
  chat: { index: "", pages: { "": "Chat", "state-thread": "Chat: Thread" } },
  settings: { index: "", pages: { "": "Settings", "my-profile": "Settings: My profile" } },
  meeting: { index: "", pages: { "": "Meeting" } },
};
const route = (section: string, path: string[] = []) => privacyRouteOf(section, path, TABLE);

describe("the page a /privacy-manager URL shows", () => {
  it.each([
    ["home", [], { label: "Homepage", title: "Homepage: Home", src: "/privacy-mirror/pages/home/index.html" }],
    ["home", ["state-post-create"], { label: "Homepage", title: "Homepage: Home: Post create", src: "/privacy-mirror/pages/home/state-post-create.html" }],
    ["chat", ["state-thread"], { label: "Messages", title: "Messages: Chat: Thread", src: "/privacy-mirror/pages/chat/state-thread.html" }],
    ["settings", ["my-profile"], { label: "Settings", title: "Settings: Settings: My profile", src: "/privacy-mirror/pages/settings/my-profile.html" }],
  ])("%s %j opens its mirror page, titled '<nav label>: <page title>'", (section, path, want) => {
    expect(route(section, path)).toEqual(want);
  });

  it.each([
    ["an unknown section", "nope", []],
    ["an unknown sub", "home", ["nope"]],
    ["a deeper unknown path", "settings", ["my-profile", "x"]],
    ["a prototype section", "__proto__", []],
    ["a prototype sub", "home", ["constructor"]],
    ["a constructor section", "constructor", []],
    ["a table section with no nav entry", "meeting", []],
    ["a nav entry with no table section", "vault", []],
  ])("%s is a 404", (_, section, path) => {
    expect(route(section, path)).toBeNull();
  });
});
