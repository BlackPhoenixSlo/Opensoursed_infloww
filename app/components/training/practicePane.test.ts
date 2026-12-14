import { describe, expect, it } from "vitest";

import { INITIAL_PANE, phonePanes, practicePaneReducer, type PaneAction, type PracticePane } from "./practicePane";

const run = (a: PaneAction[], from: PracticePane = INITIAL_PANE) => a.reduce(practicePaneReducer, from);

describe("practicePaneReducer", () => {
  it.each<[string, PaneAction[], PracticePane]>([
    ["starts open on insights, phone on the chat", [], { open: true, tab: "insights", phone: "chat" }],
    ["scored opens the score tab and the phone report", [{ type: "close" }, { type: "show", tab: "score" }], { open: true, tab: "score", phone: "report" }],
    ["slash opens scripts, phone stays on the chat", [{ type: "close" }, { type: "show", tab: "scripts" }], { open: true, tab: "scripts", phone: "chat" }],
    ["scripts toggle closes an open scripts pane", [{ type: "show", tab: "scripts" }, { type: "toggleScripts" }], { open: false, tab: "scripts", phone: "chat" }],
    ["scripts toggle opens scripts from another tab", [{ type: "toggleScripts" }], { open: true, tab: "scripts", phone: "chat" }],
    ["header toggle flips open", [{ type: "toggle" }], { open: false, tab: "insights", phone: "chat" }],
    ["close returns the phone to the chat", [{ type: "show", tab: "score" }, { type: "close" }], { open: false, tab: "score", phone: "chat" }],
    ["phone report reopens the score pane", [{ type: "show", tab: "score" }, { type: "close" }, { type: "phone", view: "report" }],
      { open: true, tab: "score", phone: "report" }],
    ["a jump shows the chat on the phone", [{ type: "show", tab: "score" }, { type: "jump" }], { open: true, tab: "score", phone: "chat" }],
    ["phone: Insights on an open desktop pane shows the panel", [{ type: "toggle", phone: true }], { open: true, tab: "insights", phone: "report" }],
    ["phone: Insights again returns to the chat", [{ type: "toggle", phone: true }, { type: "toggle", phone: true }],
      { open: false, tab: "insights", phone: "chat" }],
    ["phone: Scripts shows the scripts panel", [{ type: "toggleScripts", phone: true }], { open: true, tab: "scripts", phone: "report" }],
    ["phone: Scripts on an open desktop scripts pane still shows it", [{ type: "show", tab: "scripts" }, { type: "toggleScripts", phone: true }],
      { open: true, tab: "scripts", phone: "report" }],
    ["phone: slash shows the scripts panel", [{ type: "show", tab: "scripts", phone: true }], { open: true, tab: "scripts", phone: "report" }],
    ["phone: close returns to the chat", [{ type: "toggleScripts", phone: true }, { type: "close" }], { open: false, tab: "scripts", phone: "chat" }],
    ["tab keeps the phone view", [{ type: "show", tab: "score" }, { type: "tab", tab: "sales" }], { open: true, tab: "sales", phone: "report" }],
  ])("%s", (_n, actions, want) => expect(run(actions)).toEqual(want));
});

describe("phonePanes", () => {
  it.each<[string, PracticePane, { transcript: boolean; panel: boolean }]>([
    ["chat view: transcript only", { open: true, tab: "insights", phone: "chat" }, { transcript: true, panel: false }],
    ["an active chat's panel view: panel only", { open: true, tab: "scripts", phone: "report" }, { transcript: false, panel: true }],
    ["scored report: panel only", { open: true, tab: "score", phone: "report" }, { transcript: false, panel: true }],
    ["scored chat: transcript only", { open: true, tab: "score", phone: "chat" }, { transcript: true, panel: false }],
    ["closed: transcript", { open: false, tab: "score", phone: "report" }, { transcript: true, panel: false }],
  ])("%s", (_n, pane, want) => expect(phonePanes(pane)).toEqual(want));
});
