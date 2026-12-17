import { describe, expect, it } from "vitest";
import type { OFChatItem } from "@/lib/relay";
import { fanRowPreview, previewText } from "./fanRowPreview";

type LM = NonNullable<OFChatItem["lastMessage"]>;
const chat = (lm: Partial<LM>): OFChatItem => ({
  __accountId: "7",
  withUser: { id: 9 },
  lastMessage: { id: 1, fromUser: { id: 7 }, ...lm },
} as OFChatItem);

const idle = { typing: false, draft: "", selected: false };

describe("fanRowPreview: the last message", () => {
  it.each([
    ["free text", { text: "hellooo", isFree: true }, "you: hellooo", "hellooo"],
    ["lockedText on a free text: no lock", { text: "hellooo", isFree: true, lockedText: true, price: 0 }, "you: hellooo", "hellooo"],
    ["lockedText without isFree: no lock", { text: "let's talk :))", lockedText: true }, "you: let's talk :))", "let's talk :))"],
    ["/chats PPV (isFree false, no price)", { text: "<p>new set</p>", isFree: false, mediaCount: 3 }, "you: 🔒 new set", "🔒 paid message (PPV)\nnew set"],
    ["WS PPV (price > 0)", { text: "set", price: 5 }, "you: 🔒 set", "🔒 paid message (PPV)\nset"],
    ["PPV media only", { isFree: false, mediaCount: 2 }, "you: 🔒 2 media", "🔒 paid message (PPV)"],
    ["tip from fan", { text: "I sent you a $5.00 tip", isTip: true, lockedText: true, fromUser: { id: 9 } }, "💰 I sent you a $5.00 tip", "💰 tip\nI sent you a $5.00 tip"],
    ["free media only", { isFree: true, mediaCount: 1 }, "you: 📎 1 media", "📎 free media"],
    ["free text + media: no marker", { text: "pic", isFree: true, mediaCount: 1 }, "you: pic", "pic"],
    ["fan's text", { text: "hi", fromUser: { id: 9 } }, "hi", "hi"],
    ["our send was refused", { text: "hey", isFree: true, _sendState: "failed" }, "not sent: hey", "hey"],
    ["our send still pending", { text: "hey", isFree: true, _sendState: "pending" }, "you: hey", "hey"],
  ] as const)("%s", (_n, lm, text, title) => {
    const c = chat(lm as Partial<LM>);
    expect(previewText(c)).toBe(text);
    expect(fanRowPreview(c, idle)).toEqual({ text, title });
  });

  it("title holds the whole message, line breaks kept", () => {
    const long = "should i tease you till youre literally begging me? or should i just show you everything right now";
    const c = chat({ text: `<p>${long}</p><p>second line</p>`, fromUser: { id: 9 } });
    expect(fanRowPreview(c, idle).title).toBe(`${long}\nsecond line`);
  });

  it("no last message", () => {
    expect(previewText({ withUser: { id: 9 } } as OFChatItem)).toBe("");
    expect(fanRowPreview({ withUser: { id: 9 } } as OFChatItem, idle).title).toBeUndefined();
  });
});

describe("fanRowPreview: typing and drafts", () => {
  const c = chat({ text: "set", price: 5 });
  it.each([
    ["typing wins, no title", { typing: true, draft: "hey", selected: false }, { text: "is typing…", typing: true }],
    ["a draft on another chat", { typing: false, draft: "hey", selected: false }, { text: "[Draft] hey", title: "hey" }],
    ["the open chat's draft: the last message", { typing: false, draft: "hey", selected: true }, { text: "you: 🔒 set", title: "🔒 paid message (PPV)\nset" }],
  ] as const)("%s", (_n, s, want) => {
    expect(fanRowPreview(c, s)).toEqual(want);
  });
});
