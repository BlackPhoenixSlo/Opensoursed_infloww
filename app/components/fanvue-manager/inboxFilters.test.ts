import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";

import {
  buildChatsParams, emptyLine, INBOX_FILTERS, inboxFilters, isPlain, listGone, type InboxAction, type InboxFilters,
} from "./inboxFilters";

const run = (actions: InboxAction[]) => actions.reduce(inboxFilters, INBOX_FILTERS);
const type = (text: string): InboxAction => ({ type: "type", text });
const settle: InboxAction = { type: "settle" };
const unread: InboxAction = { type: "unread" };
const list = (id: string): InboxAction => ({ type: "list", id });

describe("inboxFilters", () => {
  it.each<[string, InboxAction[], Partial<InboxFilters>]>([
    ["typing alone does not search", [type("mar")], { typed: "mar", query: "" }],
    ["settle searches the trimmed text", [type("  mar "), settle], { typed: "  mar ", query: "mar" }],
    ["clearing the box and settling drops the search", [type("mar"), settle, type(""), settle], { query: "" }],
    ["unread toggles on and off", [unread, unread], { unread: false }],
    ["a list chip turns unread off", [unread, list("7")], { unread: false, listId: "7" }],
    ["unread turns a list chip off", [list("7"), unread], { unread: true, listId: null }],
    ["the same list chip toggles off", [list("7"), list("7")], { listId: null }],
    ["another list chip swaps", [list("7"), list("8")], { listId: "8" }],
    ["search combines with a list", [list("7"), type("mar"), settle], { listId: "7", query: "mar" }],
    ["search combines with unread", [unread, type("mar"), settle], { unread: true, query: "mar" }],
    ["a gone list clears the chip and keeps the search", [type("mar"), settle, list("7"), { type: "listGone" }], { listId: null, query: "mar" }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  it("settle with nothing new keeps the same state object", () => {
    const s = run([type("mar"), settle]);
    expect(inboxFilters(s, settle)).toBe(s);
    expect(inboxFilters(INBOX_FILTERS, { type: "listGone" })).toBe(INBOX_FILTERS);
  });
});

describe("buildChatsParams / emptyLine / isPlain", () => {
  it.each<[string, InboxAction[], object, string, boolean]>([
    ["plain", [], { limit: 20, order: "recent" }, "No chats yet.", true],
    ["unread", [unread], { limit: 20, order: "recent", filter: "unread" }, "No unread chats.", false],
    ["list", [list("7")], { limit: 20, order: "recent", list_id: "7" }, "No chats in this list.", false],
    ["search", [type("mar"), settle], { limit: 20, order: "recent", query: "mar" }, "No chats match this search.", false],
    ["typed, not settled", [type("mar")], { limit: 20, order: "recent" }, "No chats yet.", true],
    ["list and search", [list("7"), type("mar"), settle], { limit: 20, order: "recent", list_id: "7", query: "mar" }, "No chats match this search.", false],
  ])("%s", (_n, actions, params, line, plain) => {
    const s = run(actions);
    expect(buildChatsParams(s, 20)).toEqual(params);
    expect(emptyLine(s)).toBe(line);
    expect(isPlain(s)).toBe(plain);
  });
});

describe("listGone", () => {
  const onList = run([list("7")]);
  it.each<[string, InboxFilters, unknown, boolean]>([
    ["404 on a list", onList, new RelayError(404, { detail: "not found" }), true],
    ["501 ListGone on a list", onList, new RelayError(501, { ok: false, detail: "list 7 is not a Fanvue custom list" }), true],
    ["501 lacks on a list", onList, new RelayError(501, { detail: "platform_lacks:chat_filter_dynamic_list" }), false],
    ["503 on a list", onList, new RelayError(503, { detail: "upstream unavailable" }), false],
    ["404 with no list", INBOX_FILTERS, new RelayError(404, { detail: "not found" }), false],
    ["a plain Error", onList, new Error("x"), false],
  ])("%s", (_n, s, err, want) => {
    expect(listGone(s, err)).toBe(want);
  });
});
