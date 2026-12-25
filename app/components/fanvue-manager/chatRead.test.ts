import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { outcomeOf } from "@/components/quickReply";
import { relay } from "@/lib/relay";
import { GENERIC_REFUSAL } from "@/lib/refusalText";
import { parseSendFailure } from "@/lib/sendFailure";

import {
  fanReadDenied, isChatAlias, MARK_DENIED, markAllFanvueChats, markDenied, markFanvueChat, rowCircle, SEND_DENIED, sendDenied, sendRefusal,
  UNKNOWN_CHAT,
} from "./chatRead";

afterEach(() => vi.restoreAllMocks());

describe("rowCircle", () => {
  it.each<[string, { unreadMessagesCount?: number; isMutedNotifications?: boolean }, string | null]>([
    ["no count", {}, null],
    ["zero", { unreadMessagesCount: 0 }, null],
    ["one", { unreadMessagesCount: 1 }, "1"],
    ["eight", { unreadMessagesCount: 8 }, "8"],
    ["nine caps", { unreadMessagesCount: 9 }, "9+"],
    ["37 caps", { unreadMessagesCount: 37 }, "9+"],
    ["muted hides", { unreadMessagesCount: 5, isMutedNotifications: true }, null],
    ["unmuted shows", { unreadMessagesCount: 5, isMutedNotifications: false }, "5"],
  ])("%s", (_n, chat, text) => {
    const c = rowCircle(chat);
    expect(c.kind === "count" ? c.text : null).toBe(text);
  });
});

describe("markFanvueChat", () => {
  it.each<[string, boolean, "post" | "delete"]>([
    ["read posts", true, "post"],
    ["unread deletes", false, "delete"],
  ])("%s mark-as-read then invalidates the chat reads", async (_n, read, verb) => {
    const call = vi.spyOn(relay, verb).mockResolvedValue({ success: true });
    const qc = new QueryClient();
    const inv = vi.spyOn(qc, "invalidateQueries");
    await markFanvueChat(qc, "fv-a", "700000000000001", read);
    expect(call.mock.calls[0][0]).toBe("/api/of/v2/chats/700000000000001/mark-as-read");
    expect(inv.mock.calls.map(([f]) => f?.queryKey)).toEqual([
      ["fanvue-manager", "fv-a", "chats"],
      ["fanvue-manager", "fv-a", "chat", "700000000000001"],
      ["fanvue-manager", "fv-a", "messages", "700000000000001"],
    ]);
  });

  it("a refused write invalidates nothing", async () => {
    vi.spyOn(relay, "delete").mockRejectedValue(new Error("relay 502"));
    const qc = new QueryClient();
    const inv = vi.spyOn(qc, "invalidateQueries");
    await expect(markFanvueChat(qc, "fv-a", "1", false)).rejects.toThrow();
    expect(inv).not.toHaveBeenCalled();
  });
});

describe("markAllFanvueChats", () => {
  it("keeps sidebar counts when Relay has only queued the read walk", async () => {
    const post = vi.spyOn(relay, "post").mockResolvedValue({ success: true, background: true });
    const qc = new QueryClient();
    qc.setQueryData(["roster-counts", "u1"], { counts: { "fv-a": { unread: 2, owe_reply: 1 }, "of-1": { unread: 3, owe_reply: 0 } } });
    await markAllFanvueChats("fv-a");
    expect(post.mock.calls).toEqual([["/api/of/v2/chats/mark-as-read", undefined, { accountId: "fv-a" }]]);
    expect(qc.getQueryData(["roster-counts", "u1"])).toEqual({
      counts: { "fv-a": { unread: 2, owe_reply: 1 }, "of-1": { unread: 3, owe_reply: 0 } },
    });
  });

  it("a refused write keeps the sidebar count", async () => {
    vi.spyOn(relay, "post").mockRejectedValue(new Error("relay 502"));
    const qc = new QueryClient();
    qc.setQueryData(["roster-counts", "u1"], { counts: { "fv-a": { unread: 2, owe_reply: 0 } } });
    await expect(markAllFanvueChats("fv-a")).rejects.toThrow();
    expect(qc.getQueryData(["roster-counts", "u1"])).toEqual({ counts: { "fv-a": { unread: 2, owe_reply: 0 } } });
  });
});

describe("sendDenied", () => {
  it.each([
    ["all pages (owner)", null, undefined],
    ["Manager read only", ["/fanvue-manager/messages"], SEND_DENIED],
    ["nothing", [], SEND_DENIED],
    ["main chat writer", ["/of-manager/messages"], undefined],
    ["messages pro", ["/messages-pro"], undefined],
  ] as [string, string[] | null, string | undefined][])("%s", (_k, pages, want) => {
    expect(sendDenied(pages && new Set(pages))).toBe(want);
  });
});

describe("markDenied", () => {
  it.each([
    ["all pages (owner)", null, undefined],
    ["Manager read only", ["/fanvue-manager/messages"], MARK_DENIED],
    ["main chat writer", ["/of-manager/messages"], undefined],
  ] as [string, string[] | null, string | undefined][])("%s", (_k, pages, want) => {
    expect(markDenied(pages && new Set(pages))).toBe(want);
  });
});

describe("fanReadDenied", () => {
  it.each([
    ["all pages (owner)", null, false],
    ["Manager read only", ["/fanvue-manager/messages"], true],
    ["nothing", [], true],
    ["messages pro", ["/messages-pro"], false],
    ["message dashboard", ["/analytics/message-dashboard"], false],
    ["smart messages", ["/growth/smart-messages"], false],
    ["auto post", ["/growth/auto-post"], false],
  ] as [string, string[] | null, boolean][])("%s", (_k, pages, want) => {
    expect(fanReadDenied(pages && new Set(pages))).toBe(want);
  });
});

describe("isChatAlias", () => {
  it.each<[string, string, boolean]>([
    ["alias", "700000000000001", true],
    ["one", "1", true],
    ["raw Fanvue uuid", "00000000-0000-4000-8000-000f00000001", false],
    ["zero", "0", false],
    ["leading zero", "0700", false],
    ["negative", "-5", false],
    ["decimal", "1.5", false],
    ["spaces", " 12", false],
    ["empty", "", false],
    ["letters", "12a", false],
  ])("%s", (_n, id, ok) => {
    expect(isChatAlias(id)).toBe(ok);
  });
});

describe("sendRefusal", () => {
  it.each<[string, string, string]>([
    ["bare 422", "HTTP 422", GENERIC_REFUSAL],
    ["bare 404 is the unknown alias", "HTTP 404", UNKNOWN_CHAT],
    ["pydantic message", "Input should be a valid integer, unable to parse string as an integer", GENERIC_REFUSAL],
    ["other bare status", "HTTP 500", GENERIC_REFUSAL],
    ["plain reason kept", "Your role can't send messages.", "Your role can't send messages."],
  ])("%s", (_n, reason, shown) => {
    const out = sendRefusal({ reason });
    expect(out).toBe(shown);
    expect(out).not.toMatch(/HTTP \d|Input should be/);
  });

  it("an unknown fan alias from the relay reads as a chat not in this inbox", () => {
    const body = { detail: {
      upstream_status: 404, upstream_body: "unknown_alias",
      message: "This isn't on this creator's Fanvue anymore. Refresh the page.",
    } };
    const outcome = outcomeOf({ sent: false, failure: parseSendFailure(body) });
    expect(!outcome.ok && sendRefusal(outcome)).toBe(UNKNOWN_CHAT);
  });

  it("another relay code keeps the relay's sentence", () => {
    const body = { detail: { upstream_status: 404, upstream_body: "not_found", message: "This post is gone." } };
    const outcome = outcomeOf({ sent: false, failure: parseSendFailure(body) });
    expect(!outcome.ok && outcome.code).toBe("not_found");
    expect(!outcome.ok && sendRefusal(outcome)).toBe("This post is gone.");
  });
});
