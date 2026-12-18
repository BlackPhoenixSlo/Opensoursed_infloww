import { describe, expect, it } from "vitest";

import type { AutomationRule } from "@/hooks/useAutomations";

import {
  autoUnsendReducer, unsendMinutes, type AutoUnsendAction, type UnsendDraft,
} from "./autoUnsend";
import {
  buildSave, initWelcomeState, mergeTarget, stopOnReplyOf, welcomeReducer, type WelcomeAction, type WelcomeEdit,
} from "./delayedWelcomeForm";
import { extrasDraft } from "./SmartMessageFields";

const OFF: UnsendDraft = { unsendOn: false, unsendH: "0", unsendM: "0", stop: true };
const UNSEND = "Unsend after 1 minute to 23 hours";
const run = (actions: AutoUnsendAction[]) => actions.reduce(autoUnsendReducer, null);

describe("autoUnsendReducer: the modal draft stays local until Save", () => {
  it.each<[string, AutoUnsendAction[], UnsendDraft | null]>([
    ["closed by default", [], null],
    ["open seeds from the stored values", [{ type: "open", from: OFF }], OFF],
    ["an edit changes the draft only", [{ type: "open", from: OFF }, { type: "patch", patch: { unsendOn: true, unsendM: "5" } }],
      { ...OFF, unsendOn: true, unsendM: "5" }],
    ["Cancel discards", [{ type: "open", from: OFF }, { type: "patch", patch: { stop: false } }, { type: "close" }], null],
    ["a reopen after Cancel starts from the stored values again",
      [{ type: "open", from: OFF }, { type: "patch", patch: { stop: false } }, { type: "close" }, { type: "open", from: OFF }], OFF],
    ["an edit while closed is ignored", [{ type: "patch", patch: { stop: false } }], null],
  ])("%s", (_, actions, want) => {
    expect(run(actions)).toEqual(want);
  });
});

describe("unsend validation unchanged: 1 minute to 23 hours", () => {
  it.each<[string, Partial<UnsendDraft>, number | string]>([
    ["off ignores the inputs", { unsendOn: false, unsendH: "x" }, 0],
    ["0:01", { unsendOn: true, unsendH: "0", unsendM: "1" }, 1],
    ["2:05", { unsendOn: true, unsendH: "2", unsendM: "5" }, 125],
    ["empty hours read as 0", { unsendOn: true, unsendH: "", unsendM: "30" }, 30],
    ["23:00", { unsendOn: true, unsendH: "23", unsendM: "0" }, 1380],
    ["0:00", { unsendOn: true, unsendH: "0", unsendM: "0" }, UNSEND],
    ["23:01", { unsendOn: true, unsendH: "23", unsendM: "1" }, UNSEND],
    ["24:00", { unsendOn: true, unsendH: "24", unsendM: "0" }, UNSEND],
    ["minutes 60", { unsendOn: true, unsendH: "1", unsendM: "60" }, UNSEND],
    ["not whole", { unsendOn: true, unsendH: "1.5", unsendM: "0" }, UNSEND],
  ])("%s", (_, patch, want) => {
    const d = { ...OFF, ...patch };
    expect(unsendMinutes(d)).toBe(want);
  });
});

describe("welcome Save writes stop_on_reply", () => {
  const RULE = (payload: Record<string, unknown>): AutomationRule => ({
    id: 7, account_id: "a", name: "Welcome", kind: "send_welcome", is_enabled: true, every_seconds: 600,
    trigger: null as unknown as AutomationRule["trigger"], payload, quiet_hours: null, created_at: null, last_run: null,
    next_due_at: null, has_pending_job: false,
  });
  const save = (rule: AutomationRule | null, actions: WelcomeEdit[]) => {
    const s = actions.reduce(welcomeReducer, initWelcomeState(rule));
    return buildSave(s.draft, rule, "a", { refusal: null });
  };
  const payload = (r: ReturnType<typeof save>) => (r && ("create" in r ? r.create.payload : r.patch.payload)) as
    Record<string, unknown>;
  const stopOff: WelcomeEdit = { type: "patch", patch: { stopOnReply: false } };
  it.each<[string, Record<string, unknown> | null, WelcomeEdit[], unknown]>([
    ["absent reads on", {}, [], true],
    ["stored off reads off", { stop_on_reply: false }, [], false],
  ])("init: %s", (_, stored, actions, want) => {
    const rule = stored && RULE(stored);
    const s = actions.reduce(welcomeReducer, initWelcomeState(rule));
    expect(stopOnReplyOf(s.draft, rule)).toBe(want);
  });
  it("a background refresh that turns it off while another field is dirty is kept, not overwritten", () => {
    const fresh = RULE({ message: "m", stop_on_reply: false });
    const s = ([
      { type: "setVariant", id: 0, text: "typed" }, { type: "live", rule: fresh },
    ] as WelcomeAction[]).reduce(welcomeReducer, initWelcomeState(RULE({ message: "m" })));
    expect(stopOnReplyOf(s.draft, mergeTarget(s))).toBe(false);
    expect(payload(buildSave(s.draft, mergeTarget(s), "a", { refusal: null }))).toMatchObject({
      message: "typed", stop_on_reply: false,
    });
  });
  it.each<[string, Record<string, unknown> | null, WelcomeEdit[], unknown]>([
    ["create untouched: the default on", null, [], true],
    ["create turned off", null, [stopOff], false],
    ["update untouched, absent: not written", { message: "m" }, [], undefined],
    ["update untouched, stored off: kept off", { message: "m", stop_on_reply: false }, [], false],
    ["update turned off", { message: "m" }, [stopOff], false],
    ["update turned back on", { message: "m", stop_on_reply: false }, [{ type: "patch", patch: { stopOnReply: true } }], true],
  ])("%s", (_, stored, actions, want) => {
    expect(payload(save(stored && RULE(stored), actions)).stop_on_reply).toBe(want);
  });
  it("the modal's Save lands in the welcome draft", () => {
    const r = save(RULE({ message: "m" }), [
      { type: "patchExtras", patch: { unsendOn: true, unsendH: "0", unsendM: "30" } },
      { type: "patch", patch: { stopOnReply: false } },
    ]);
    expect(payload(r)).toMatchObject({ unsend_minutes: 30, stop_on_reply: false });
  });
});

describe("open seeds from the editor's extras", () => {
  it("stored 125 minutes", () => {
    const x = extrasDraft({ unsend_minutes: 125 });
    expect(run([{ type: "open", from: { unsendOn: x.unsendOn, unsendH: x.unsendH, unsendM: x.unsendM, stop: true } }]))
      .toEqual({ unsendOn: true, unsendH: "2", unsendM: "5", stop: true });
  });
});
