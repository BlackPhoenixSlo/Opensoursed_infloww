import { describe, expect, it } from "vitest";

import { bootScreen } from "@/lib/screenEntry";

import { chatLacks } from "./useChatScreen";

const NOW = 1_000_000_000;
type S = { data: unknown; dataUpdatedAt: number; isInvalidated: boolean } | undefined;
const at = (m: Record<string, S>) => (k: readonly unknown[]) =>
  k[0] === "applied-settings" ? (k[1] === "P1" && k[2] === "A1" ? m["applied-settings"] : undefined) : m[String(k[0])];
const FRESH = { data: {}, dataUpdatedAt: NOW - 1000, isInvalidated: false };

describe("chatLacks", () => {
  it("a cold cache asks for the lacks the server inlines for a chat deep link", () => {
    const server = bootScreen("/messages-pro/A1/604", () => undefined);
    expect(server?.kind === "chat" && server.lacks).toEqual(chatLacks(at({}), "A1", "P1", NOW));
  });

  it.each<[string, Record<string, S>, string[]]>([
    ["nothing cached", {}, ["savedReplies", "sensitiveWords", "settings"]],
    ["all fresh", {
      "saved-replies": FRESH, "sensitive-words": FRESH, "applied-settings": FRESH,
    }, []],
    ["words + settings past 60 s", {
      "saved-replies": { data: {}, dataUpdatedAt: NOW - 61_000, isInvalidated: false },
      "sensitive-words": { data: {}, dataUpdatedAt: NOW - 61_000, isInvalidated: false },
      "applied-settings": { data: {}, dataUpdatedAt: NOW - 61_000, isInvalidated: false },
    }, ["sensitiveWords", "settings"]],
    ["replies invalidated", {
      "saved-replies": { data: {}, dataUpdatedAt: NOW, isInvalidated: true },
      "sensitive-words": FRESH, "applied-settings": FRESH,
    }, ["savedReplies"]],
    ["errored, no data", {
      "saved-replies": { data: undefined, dataUpdatedAt: 0, isInvalidated: false },
      "sensitive-words": FRESH, "applied-settings": FRESH,
    }, ["savedReplies"]],
    ["settings invalidated", {
      "saved-replies": FRESH, "sensitive-words": FRESH,
      "applied-settings": { data: {}, dataUpdatedAt: NOW, isInvalidated: true },
    }, ["settings"]],
  ])("%s", (_n, m, want) => {
    expect(chatLacks(at(m), "A1", "P1", NOW)).toEqual(want);
  });
});
