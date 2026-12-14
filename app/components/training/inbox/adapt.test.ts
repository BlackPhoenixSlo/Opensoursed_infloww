import { describe, expect, it } from "vitest";

import { previewText } from "@/components/chat/fanRowPreview";
import type { Msg, SessionRow, VaultItem } from "@/lib/training";
import { CREATOR_ID, difficultyLabel, FAN_ID, latestNotice, toChatItem, toOfMessages } from "./adapt";

const vault: VaultItem[] = [{ id: "v1", kind: "photo", label: "Gym", note: "", thumb: "/training/v1.svg" }];
const msg = (p: Partial<Msg>): Msg => ({
  id: 1, side: "fan", text: "", media: [], price_cents: 0, ppv_status: null, block: null, created_at: "2026-11-21T10:00:00Z", ...p,
});
const row = (p: Partial<SessionRow>): SessionRow => ({
  id: 7, trainee: "Ana", scenario: "open", fan_type: "big_spender", status: "active", score_total: null,
  created_at: "2026-11-21T09:00:00Z", ...p,
});

describe("toOfMessages", () => {
  const out = toOfMessages([
    msg({ id: 1, side: "fan", text: "hey" }),
    msg({ id: 2, side: "system", text: "A few hours later" }),
    msg({ id: 3, side: "trainee", text: "just for you", media: ["v1"], price_cents: 1500, ppv_status: "unlocked" }),
    msg({ id: 4, side: "trainee", text: "free one", media: ["v1"] }),
  ], vault, "Mia", "jake");

  it.each([
    ["drops system lines", out.map((m) => m.id), [1, 3, 4]],
    ["the fan writes as the fan", out[0].fromUser.id, FAN_ID],
    ["the trainee writes as the creator", out[1].fromUser.id, CREATOR_ID],
    ["a PPV carries its dollar price", out[1].price, 15],
    ["an unlocked PPV is opened", out[1].isOpened, true],
    ["a priced message is not free", out[1].isFree, false],
    ["free media is free with no price", [out[2].isFree, out[2].price], [true, undefined]],
    ["media points at the practice thumb", out[1].media[0].files?.thumb?.url, "/training/v1.svg"],
  ])("%s", (_, got, want) => expect(got).toEqual(want));
});

describe("toChatItem", () => {
  it.each([
    ["open chat is online", toChatItem(row({}), "jake").isOnline, true],
    ["scored chat is offline", toChatItem(row({ status: "scored" }), "jake").isOnline, false],
    ["his newest line is unread", toChatItem(row({ last_side: "fan", last_text: "hi" }), "jake").hasUnread, true],
    ["her newest line is read", toChatItem(row({ last_side: "trainee", last_text: "hi" }), "jake").hasUnread, false],
    ["her line reads 'you: '", previewText(toChatItem(row({ last_side: "trainee", last_text: "hi" }), "jake")), "you: hi"],
    ["his line has no prefix", previewText(toChatItem(row({ last_side: "fan", last_text: "hi" }), "jake")), "hi"],
    ["time falls back to the start", toChatItem(row({}), "jake").lastMessage?.createdAt, "2026-11-21T09:00:00Z"],
  ])("%s", (_, got, want) => expect(got).toEqual(want));
});

it("latestNotice is the newest system line", () => {
  expect(latestNotice([msg({ side: "system", text: "a" }), msg({ side: "fan" }), msg({ side: "system", text: "b" })])).toBe("b");
  expect(latestNotice([msg({})])).toBeNull();
});

it("difficultyLabel names the matching preset, else Custom", () => {
  const presets = [{ id: "hard", label: "Hard", values: { budget: 1, patience: 2 } }];
  expect(difficultyLabel(presets, { budget: 1, patience: 2 })).toBe("Hard");
  expect(difficultyLabel(presets, { budget: 3, patience: 2 })).toBe("Custom");
});
