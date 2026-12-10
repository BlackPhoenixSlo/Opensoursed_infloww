import { describe, expect, it } from "vitest";

import type { OFChatItem } from "@/lib/relay";
import { chatPreview } from "./chatPreview";

const FAN = 200000001;
type Last = NonNullable<OFChatItem["lastMessage"]>;
const chat = (last: Partial<Last> | null): OFChatItem => ({
  withUser: { id: FAN },
  lastMessage: last === null ? undefined
    : { id: 7, text: "hey you", fromUser: { id: FAN }, createdAt: "2026-12-10T10:00:00Z", ...last },
});

describe("chatPreview", () => {
  it.each<[string, Partial<Last> | null]>([
    ["no lastMessage", null],
    ["no sender", { fromUser: undefined }],
    ["no timestamp", { createdAt: undefined }],
    ["optimistic send still in flight", { _tempId: -3 }],
    ["media", { mediaCount: 2 }],
    ["PPV", { price: 5 }],
    ["tip", { isTip: true }],
    ["empty text", { text: "" }],
    ["markup only", { text: "<p> </p>" }],
  ])("%s: no preview (skeletons stay)", (_name, last) => {
    expect(chatPreview(chat(last))).toBeNull();
  });

  it("plain text becomes a media-free message; side is left to the list", () => {
    expect(chatPreview(chat({}))).toEqual(
      { id: 7, text: "hey you", fromUser: { id: FAN }, createdAt: "2026-12-10T10:00:00Z", isFree: undefined, media: [] });
  });

  it("no chat: no preview", () => {
    expect(chatPreview(undefined)).toBeNull();
  });
});
