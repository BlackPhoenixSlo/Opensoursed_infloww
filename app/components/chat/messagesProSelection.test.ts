import { describe, expect, it } from "vitest";

import type { FanListSelection } from "@/components/chat/FanList";
import {
  initialMessagesProSelection, messagesProSelectionReducer, pressRevert, type MessagesProSelection, type MessagesProSelectionAction,
} from "@/components/chat/messagesProSelection";
import type { OFChatItem } from "@/lib/relay";

const sel = (fanId: number): FanListSelection => ({ accountId: "1000001", fanId, chat: { withUser: { id: fanId } } as OFChatItem });
const settling: MessagesProSelection = { selected: sel(42), linkState: "settling", press: null };
const arrived: MessagesProSelection = { ...settling, linkState: "arrived" };
const inApp: MessagesProSelection = { selected: sel(7), linkState: null, press: null };
const empty: MessagesProSelection = { selected: null, linkState: null, press: null };
const pressed = (from: MessagesProSelection, fanId: number, msg: string | null = null): MessagesProSelection =>
  ({ selected: sel(fanId), linkState: null, press: { prev: from.selected, sel: sel(fanId), msg } });

describe("initialMessagesProSelection", () => {
  it.each<[string, FanListSelection | null, MessagesProSelection]>([
    ["a Deep link arrives with its Fan selected", sel(42), settling],
    ["no Deep link: nothing open", null, empty],
  ])("%s", (_, linked, want) => {
    expect(initialMessagesProSelection(linked)).toEqual(want);
  });
});

describe("messagesProSelectionReducer", () => {
  it.each<[string, MessagesProSelection, MessagesProSelectionAction, MessagesProSelection]>([
    ["a pick after a Deep link ends the arrival", arrived, { type: "select", sel: sel(7) }, inApp],
    ["re-picking the linked Fan by hand ends it too", arrived, { type: "select", sel: sel(42) }, { selected: sel(42), linkState: null, press: null }],
    ["a pick in the app", inApp, { type: "select", sel: sel(8) }, { selected: sel(8), linkState: null, press: null }],
    ["a press opens the Fan and remembers what was open", inApp, { type: "press", sel: sel(8), msg: null }, pressed(inApp, 8)],
    ["a press on a Deep link remembers its msg anchor", arrived, { type: "press", sel: sel(8), msg: "555" }, pressed(arrived, 8, "555")],
    ["a committed press keeps the Fan and the same state, so nothing re-renders", pressed(inApp, 8), { type: "pressEnd", commit: true }, pressed(inApp, 8)],
    ["a reverted press puts back the old Fan", pressed(inApp, 8), { type: "pressEnd", commit: false }, inApp],
    ["a reverted press from nothing open clears", pressed(empty, 8), { type: "pressEnd", commit: false }, empty],
    ["a reverted press on the open Fan keeps it", pressed(inApp, 7), { type: "pressEnd", commit: false }, { ...pressed(inApp, 7), press: null }],
    ["a pick mid-press drops the press", pressed(inApp, 8), { type: "select", sel: sel(9) }, { selected: sel(9), linkState: null, press: null }],
    ["a press ending after another pick changes nothing", { selected: sel(9), linkState: null, press: null }, { type: "pressEnd", commit: false }, { selected: sel(9), linkState: null, press: null }],
    ["clear mid-press drops the press", pressed(inApp, 8), { type: "clear" }, empty],
    ["scope settles and keeps the linked Fan", settling, { type: "scopeSettled" }, arrived],
    ["settling twice keeps the arrival", arrived, { type: "scopeSettled" }, arrived],
    ["settling has no effect after a manual selection", inApp, { type: "scopeSettled" }, inApp],
    ["clear during scope settling", settling, { type: "clear" }, empty],
    ["clear on a Deep link drops both", arrived, { type: "clear" }, empty],
    ["clear in the app", inApp, { type: "clear" }, empty],
  ])("%s", (_, state, action, want) => {
    expect(messagesProSelectionReducer(state, action)).toEqual(want);
  });

  it("a committed press returns the same state, so pointerup re-renders nothing", () => {
    const state = pressed(inApp, 8);
    expect(messagesProSelectionReducer(state, { type: "pressEnd", commit: true })).toBe(state);
  });

  it("clear when nothing is open is a no-op (same state)", () => {
    expect(messagesProSelectionReducer(empty, { type: "clear" })).toBe(empty);
  });

  it.each<[string, MessagesProSelection, string | null | undefined]>([
    ["no press: nothing to put back", inApp, undefined],
    ["press on the open Fan: nothing to put back", pressed(inApp, 7, "555"), undefined],
    ["press from a Deep link: its msg anchor comes back", pressed(arrived, 8, "555"), "555"],
    ["press from nothing open: no anchor", pressed(empty, 8), null],
  ])("pressRevert: %s", (_, state, msg) => {
    expect(pressRevert(state)?.msg).toBe(msg);
  });
});
