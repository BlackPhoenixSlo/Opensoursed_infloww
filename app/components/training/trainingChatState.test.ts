import { describe, expect, it } from "vitest";

import type { Msg, ScriptBlock } from "@/lib/training";
import {
  buildPayload, buildPickerPayload, canSend, canSendPicker, cardPrefill, debounceReady, INITIAL_CHAT, scriptLinePayload,
  trainingChatReducer, traineePpvs, type Action, type ChatState, type Picker,
} from "./trainingChatState";
import { buildCreatePayload, effectiveForm, INITIAL_NEW_SESSION, newSessionReducer, type FormAction } from "./newSessionForm";
import type { Catalog } from "@/lib/training";

const run = (actions: Action[], from: ChatState = INITIAL_CHAT) => actions.reduce(trainingChatReducer, from);
const edit = (text: string): Action => ({ type: "edit", text });

describe("trainingChatReducer: draft, sends in flight, debounce", () => {
  it.each<[string, Action[], Partial<ChatState> & { ready: boolean }]>([
    ["typing alone never arms", [edit("hi")], { draft: "hi", armed: false, seq: 0, ready: false }],
    ["submit clears the draft, waits on the post", [edit("hi"), { type: "submit", from: "draft" }],
      { draft: "", inFlight: 1, armed: false, ready: false }],
    ["a landed send arms and bumps seq", [edit("hi"), { type: "submit", from: "draft" }, { type: "sent" }],
      { inFlight: 0, armed: true, seq: 1, ready: true }],
    ["typing while armed restarts the timer", [{ type: "submit", from: "draft" }, { type: "sent" }, edit("a"), edit("ab")],
      { armed: true, seq: 3, ready: true }],
    ["a second send in flight holds the timer", [{ type: "submit", from: "draft" }, { type: "sent" }, { type: "submit", from: "script" }],
      { armed: true, inFlight: 1, ready: false }],
    ["fan turn disarms", [{ type: "submit", from: "draft" }, { type: "sent" }, { type: "fanTurnFired" }], { armed: false, ready: false }],
    ["a failed draft send restores the text", [{ type: "submit", from: "draft" }, { type: "sendFailed", error: "x", draft: "hi" }],
      { draft: "hi", inFlight: 0, error: "x", ready: false }],
    ["a failed send never overwrites new typing", [{ type: "submit", from: "draft" }, edit("new"), { type: "sendFailed", error: "x", draft: "old" }],
      { draft: "new", ready: false }],
    ["a script send keeps the draft", [edit("keep"), { type: "submit", from: "script" }], { draft: "keep", ready: false }],
    ["a failed fan turn stays armed with its error, no auto retry",
      [{ type: "submit", from: "draft" }, { type: "sent" }, { type: "fanTurnFired" }, { type: "fanTurnFailed", error: "down" }],
      { armed: true, turnError: "down", ready: false }],
    ["retrying the turn clears its error", [{ type: "sent" }, { type: "fanTurnFired" }, { type: "fanTurnFailed", error: "down" },
      { type: "fanTurnFired" }], { armed: false, turnError: null, ready: false }],
    ["a new send after a failed turn re-arms the timer", [{ type: "sent" }, { type: "fanTurnFired" }, { type: "fanTurnFailed", error: "down" },
      { type: "submit", from: "draft" }, { type: "sent" }], { armed: true, turnError: null, ready: true }],
  ])("%s", (_n, actions, want) => {
    const s = run(actions);
    const { ready, ...fields } = want;
    expect(s).toMatchObject(fields);
    expect(debounceReady(s)).toBe(ready);
  });

  it("fanTurnFired when not armed keeps the same object", () => {
    expect(trainingChatReducer(INITIAL_CHAT, { type: "fanTurnFired" })).toBe(INITIAL_CHAT);
  });
});

describe("trainingChatReducer: PPV picker", () => {
  it.each<[string, Action[], Picker | null]>([
    ["open empty", [{ type: "openPicker" }], { media: [], price: "", caption: "", block: null }],
    ["toggle twice removes", [{ type: "openPicker" }, { type: "toggleMedia", id: "v1" }, { type: "toggleMedia", id: "v2" },
      { type: "toggleMedia", id: "v1" }], { media: ["v2"], price: "", caption: "", block: null }],
    ["price and caption", [{ type: "openPicker" }, { type: "setPrice", price: "12.5" }, { type: "setCaption", caption: "hey" }],
      { media: [], price: "12.5", caption: "hey", block: null }],
    ["edits with no picker do nothing", [{ type: "setPrice", price: "1" }, { type: "toggleMedia", id: "v1" }], null],
    ["picker stays open while its send is in flight", [{ type: "openPicker" }, { type: "setPrice", price: "1" }, { type: "submit", from: "picker" }],
      { media: [], price: "1", caption: "", block: null, sending: true }],
    ["edits, close and reopen wait for the picker's send", [{ type: "openPicker" }, { type: "setPrice", price: "5" }, { type: "submit", from: "picker" },
      { type: "setPrice", price: "9" }, { type: "setCaption", caption: "x" }, { type: "toggleMedia", id: "v1" }, { type: "closePicker" }, { type: "openPicker" }],
      { media: [], price: "5", caption: "", block: null, sending: true }],
    ["a refused picker send keeps the draft", [{ type: "openPicker" }, { type: "setCaption", caption: "c" }, { type: "submit", from: "picker" },
      { type: "sendFailed", error: "x" }], { media: [], price: "", caption: "c", block: null, sending: false }],
    ["a landed picker send closes it", [{ type: "openPicker" }, { type: "submit", from: "picker" }, { type: "sent", from: "picker" }], null],
    ["a landed script send leaves the picker", [{ type: "openPicker" }, { type: "submit", from: "script" }, { type: "sent" }],
      { media: [], price: "", caption: "", block: null }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions).picker).toEqual(want);
  });
});

const picker = (p: Partial<Picker>): Picker => ({ media: [], price: "", caption: "", block: null, ...p });

describe("payloads", () => {
  it.each<[string, string, boolean, object | null]>([
    ["blank", "  ", false, null],
    ["trimmed", "  hey  ", true, { text: "hey" }],
  ])("draft %s", (_n, draft, ok, body) => {
    const s = { ...INITIAL_CHAT, draft };
    expect(canSend(s)).toBe(ok);
    expect(buildPayload(s)).toEqual(body);
  });

  it.each<[string, Picker | null, object | null]>([
    ["no picker", null, null],
    ["no media", picker({ price: "5" }), null],
    ["bad price", picker({ media: ["v1"], price: "abc" }), null],
    ["negative price", picker({ media: ["v1"], price: "-1" }), null],
    ["under the $3 minimum", picker({ media: ["v1"], price: "1" }), null],
    ["over the $200 maximum", picker({ media: ["v1"], price: "200.01" }), null],
    ["zero is a free send", picker({ media: ["v1"], price: "0" }), { media: ["v1"], price_cents: 0 }],
    ["$3 edge", picker({ media: ["v1"], price: "3" }), { media: ["v1"], price_cents: 300 }],
    ["$200 edge", picker({ media: ["v1"], price: "200" }), { media: ["v1"], price_cents: 20000 }],
    ["blank price is a free send", picker({ media: ["v1"] }), { media: ["v1"], price_cents: 0 }],
    ["dollars to cents, caption, block", picker({ media: ["v1", "v2"], price: "12.5", caption: " hi ", block: { script: "s", n: 2 } }),
      { media: ["v1", "v2"], price_cents: 1250, text: "hi", block: { script: "s", n: 2 } }],
  ])("picker %s", (_n, p, body) => {
    expect(canSendPicker(p)).toBe(body !== null);
    expect(buildPickerPayload(p)).toEqual(body);
  });

  const block: ScriptBlock = {
    n: 3, wait: 0,
    say: [{ text: "hi" }, { text: "look", free_media: ["v4"] }],
    card: { caption: "for you", price_cents: 2500, media: ["v1", "v2"], content_note: "" },
  };
  it.each([
    [0, { text: "hi", block: { script: "warm", n: 3 } }],
    [1, { text: "look", block: { script: "warm", n: 3 }, media: ["v4"], price_cents: 0 }],
  ])("script line %i", (i, body) => {
    expect(scriptLinePayload("warm", block, block.say[i])).toEqual(body);
  });

  it("a card prefills the picker; no card none", () => {
    expect(cardPrefill("warm", block)).toEqual({ media: ["v1", "v2"], price: "25", caption: "for you", block: { script: "warm", n: 3 } });
    expect(cardPrefill("warm", { ...block, card: undefined })).toBeNull();
  });
});

describe("traineePpvs", () => {
  const msg = (p: Partial<Msg>): Msg => ({
    id: 1, side: "trainee", text: "", media: [], price_cents: 0, ppv_status: null, block: null, created_at: "2026-11-20T10:00:00Z", ...p,
  });
  it("lists priced trainee sends", () => {
    const msgs = [msg({ id: 1, side: "fan", text: "hey" }), msg({ id: 3, media: ["v1"], price_cents: 1500 }),
      msg({ id: 5, media: ["v6"] })];
    expect(traineePpvs(msgs).map((m) => m.id)).toEqual([3]);
  });
});

describe("newSessionForm", () => {
  const catalog = {
    scenarios: [{ id: "s1", label: "S1", blurb: "" }, { id: "s2", label: "S2", blurb: "" }],
    fan_types: [{ id: "f1", label: "F1", blurb: "" }],
    sliders: [{ id: "pushiness", label: "P", min: 1, max: 5, default: 3 }],
  } as unknown as Catalog;
  const runForm = (a: FormAction[]) => a.reduce(newSessionReducer, INITIAL_NEW_SESSION);
  it.each<[string, FormAction[], object | null]>([
    ["defaults", [], { scenario: "s1", fan_type: "f1", difficulty: { pushiness: 3 } }],
    ["picks", [{ type: "scenario", id: "s2" }, { type: "slider", id: "pushiness", value: 5 }],
      { scenario: "s2", fan_type: "f1", difficulty: { pushiness: 5 } }],
    ["unknown pick falls back, slider clamps", [{ type: "fanType", id: "gone" }, { type: "slider", id: "pushiness", value: 9 }],
      { scenario: "s1", fan_type: "f1", difficulty: { pushiness: 5 } }],
  ])("%s", (_n, actions, want) => {
    expect(buildCreatePayload(runForm(actions), catalog)).toEqual(want);
  });
  it.each<[string, boolean, boolean, object]>([
    ["meter off, paid", true, true, { scenario: "s1", fan_type: "f1", difficulty: { pushiness: 3 }, meter_hidden: true }],
    ["meter off, demo drops it", true, false, { scenario: "s1", fan_type: "f1", difficulty: { pushiness: 3 } }],
    ["meter on, paid", false, true, { scenario: "s1", fan_type: "f1", difficulty: { pushiness: 3 } }],
  ])("%s", (_n, hidden, paid, want) => {
    expect(buildCreatePayload(runForm([{ type: "meterHidden", value: hidden }]), catalog, paid)).toEqual(want);
  });
  it("no catalog, no payload", () => {
    expect(buildCreatePayload(INITIAL_NEW_SESSION, undefined)).toBeNull();
    expect(effectiveForm(INITIAL_NEW_SESSION, undefined)).toBe(INITIAL_NEW_SESSION);
  });
});
