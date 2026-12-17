import { describe, expect, it } from "vitest";

import type { FanList } from "@/components/audience/fanLists";
import { RelayError, type VaultMedia } from "@/lib/relay";
import { SENSITIVE_BLOCK_MESSAGE } from "@/lib/sensitiveWords";
import {
  allModelsConfirm, allModelsError, buildPayload, creatorPayload, initPriorityMass, launchError, priorityMassReducer,
  recipientEstimate, RUN_CLOCK_SKEW_MS, tookRun, unsureFailure,
  type PriorityMassAction, type PriorityMassState,
} from "./priorityMassForm";

const m = (id: number) => ({ id }) as VaultMedia;
const run = (actions: PriorityMassAction[], s = initPriorityMass("a")): PriorityMassState =>
  actions.reduce(priorityMassReducer, s);

describe("priorityMassReducer", () => {
  it("a real account switch resets audience and clears attached vault media; text and price stay", () => {
    const s = run([
      { type: "setText", text: "hi" }, { type: "setAttached", attached: [m(1)] }, { type: "setPreviewCount", n: 1 },
      { type: "setPrice", price: "5" }, { type: "toggleExclude", id: "9" }, { type: "setAccount", id: "b" },
    ]);
    expect(s).toMatchObject({ accountId: "b", text: "hi", attached: [], previewCount: 0, price: "5", seededFor: null });
    expect([...s.includes]).toEqual(["fans", "following"]);
    expect([...s.excludes]).toEqual([]);
  });

  it("same-account setAccount keeps attached media", () => {
    const s = run([
      { type: "setAttached", attached: [m(1)] }, { type: "setPreviewCount", n: 1 },
      { type: "setAccount", id: "a" },
    ]);
    expect(s.attached).toEqual([m(1)]);
    expect(s.previewCount).toBe(1);
  });
});

describe("buildPayload pins the old inline body", () => {
  it.each<[string, PriorityMassAction[], unknown]>([
    ["free text, default audience", [{ type: "setText", text: "  Hey {name}  " }], {
      account_id: "a", text: "Hey {name}", media_files: [], previews: [], price: 0, locked_text: false,
      user_lists: ["fans", "following"], excluded_user_lists: [],
    }],
    ["free with media: previews and lock ignored", [
      { type: "setAttached", attached: [m(1), m(2)] }, { type: "setPreviewCount", n: 1 }, { type: "setLockedText", on: true },
    ], {
      account_id: "a", text: "", media_files: [1, 2], previews: [], price: 0, locked_text: false,
      user_lists: ["fans", "following"], excluded_user_lists: [],
    }],
    ["priced: previews sliced, lock kept, audience in click order", [
      { type: "setAttached", attached: [m(1), m(2), m(3)] }, { type: "setPreviewCount", n: 2 },
      { type: "setPrice", price: "9.5" }, { type: "setLockedText", on: true },
      { type: "toggleInclude", id: "fans" }, { type: "toggleInclude", id: "42" },
      { type: "seedExclude", accountId: "a", listId: "7" }, { type: "toggleExclude", id: "8" },
    ], {
      account_id: "a", text: "", media_files: [1, 2, 3], previews: [1, 2], price: 9.5, locked_text: true,
      user_lists: ["following", "42"], excluded_user_lists: ["7", "8"],
    }],
    ["a price that isn't a number is free", [{ type: "setPrice", price: "." }, { type: "setLockedText", on: true }], {
      account_id: "a", text: "", media_files: [], previews: [], price: 0, locked_text: false,
      user_lists: ["fans", "following"], excluded_user_lists: [],
    }],
  ])("%s", (_, actions, body) => {
    expect(buildPayload(run(actions))).toEqual(body);
  });
});

describe("launchError: the old launch() checks, in order", () => {
  it.each<[string, PriorityMassState, boolean, string | null]>([
    ["sensitive words first", run([], initPriorityMass(null)), true, SENSITIVE_BLOCK_MESSAGE],
    ["no Creator", run([{ type: "setText", text: "x" }], initPriorityMass(null)), false, "Pick a Creator."],
    ["blank text, no media", run([{ type: "setText", text: "  " }]), false, "Add a text or media."],
    ["nothing included", run([{ type: "setText", text: "x" }, { type: "toggleInclude", id: "fans" },
      { type: "toggleInclude", id: "following" }]), false, "Pick at least one audience to include."],
    ["priced text without media", run([{ type: "setText", text: "x" }, { type: "setPrice", price: "3" }]), false,
      "A priced message needs media."],
    ["media only: ok", run([{ type: "setAttached", attached: [m(1)] }, { type: "setPrice", price: "3" }]), false, null],
    ["text only: ok", run([{ type: "setText", text: "x" }]), false, null],
  ])("%s", (_, s, sensitive, want) => {
    expect(launchError(s, sensitive)).toBe(want);
  });
});

describe("all models", () => {
  const loaded: PriorityMassAction[] = [
    { type: "setText", text: " hi " }, { type: "setAttached", attached: [m(1)] }, { type: "setPreviewCount", n: 1 },
    { type: "setPrice", price: "5" }, { type: "setLockedText", on: true },
    { type: "toggleInclude", id: "42" }, { type: "seedExclude", accountId: "a", listId: "7" },
  ];

  it("on drops media, price, lock, custom lists and the Creator; text stays", () => {
    const s = run([...loaded, { type: "setAllModels", on: true }]);
    expect(s).toMatchObject({
      allModels: true, accountId: null, text: " hi ", attached: [], previewCount: 0, price: "", lockedText: false, seededFor: null,
    });
    expect([...s.includes]).toEqual(["fans", "following"]);
    expect([...s.excludes]).toEqual([]);
  });

  it("the preset opens with all models on", () => {
    expect(initPriorityMass("a", { allModels: true })).toMatchObject({ allModels: true, accountId: null, results: null });
    expect(initPriorityMass("a")).toMatchObject({ allModels: false, accountId: "a", progress: null, results: null });
  });

  it("a Creator that took the run locks the content until Start over", () => {
    const s = run([
      { type: "setAllModels", on: true }, { type: "setText", text: "x" },
      { type: "results", v: [{ accountId: "a", ok: true }, { accountId: "b", ok: false, error: "e" }] },
      { type: "setText", text: "y" }, { type: "setAllModels", on: false }, { type: "toggleInclude", id: "fans" },
    ]);
    expect(s).toMatchObject({ text: "x", allModels: true });
    expect([...s.includes]).toEqual(["fans", "following"]);
    expect(run([{ type: "discardResults" }, { type: "setText", text: "y" }], s)).toMatchObject({ text: "y", results: null });
  });

  it("a clean all-failed round stays editable; a maybe-sent Creator locks", () => {
    const failed: PriorityMassAction[] = [
      { type: "setAllModels", on: true }, { type: "setText", text: "x" },
      { type: "results", v: [{ accountId: "a", ok: false, error: "e" }] },
    ];
    expect(run([...failed, { type: "setText", text: "y" }])).toMatchObject({ text: "y" });
    expect(run([...failed, { type: "unsure", id: "a", at: 5 }, { type: "setText", text: "y" }])).toMatchObject({ text: "x" });
  });

  it("preflight progress locks edits; idle unlocks a cancelled preflight", () => {
    const s = run([{ type: "setAllModels", on: true }, { type: "progress", done: 0, total: 2 }, { type: "setText", text: "y" }]);
    expect(s).toMatchObject({ text: "", progress: { done: 0, total: 2 } });
    expect(run([{ type: "idle" }, { type: "setText", text: "y" }], s)).toMatchObject({ text: "y", progress: null, results: null });
  });
});

describe("creatorPayload: one text-only body per Creator with its own exclude", () => {
  const on: PriorityMassAction = { type: "setAllModels", on: true };
  it.each<[string, PriorityMassAction[], string, string | null, unknown]>([
    ["with MASSDMEXCLUDE", [on, { type: "setText", text: " Hey {name} " }], "c1", "77", {
      account_id: "c1", text: "Hey {name}", media_files: [], previews: [], price: 0, locked_text: false,
      user_lists: ["fans", "following"], excluded_user_lists: ["77"],
    }],
    ["no MASSDMEXCLUDE list", [on, { type: "setText", text: "x" }], "c2", null, {
      account_id: "c2", text: "x", media_files: [], previews: [], price: 0, locked_text: false,
      user_lists: ["fans", "following"], excluded_user_lists: [],
    }],
    ["media, price and custom lists after on are never sent", [
      on, { type: "setText", text: "x" }, { type: "setAttached", attached: [m(1)] }, { type: "setPrice", price: "9" },
      { type: "setLockedText", on: true }, { type: "toggleInclude", id: "fans" }, { type: "toggleInclude", id: "42" },
      { type: "toggleExclude", id: "8" },
    ], "c1", "77", {
      account_id: "c1", text: "x", media_files: [], previews: [], price: 0, locked_text: false,
      user_lists: ["following"], excluded_user_lists: ["77"],
    }],
  ])("%s", (_, actions, aid, exclude, body) => {
    expect(creatorPayload(run(actions), aid, exclude)).toEqual(body);
  });
});

describe("recipientEstimate: included system lists, capped per Creator", () => {
  const lists = (fans?: number, following?: number) => [
    { id: "fans", name: "Fans", usersCount: fans }, { id: "following", name: "Following", usersCount: following },
    { id: 9, name: "VIP", usersCount: 50 },
  ] as FanList[];
  it.each<[string, string[], FanList[], number | null]>([
    ["both system lists", ["fans", "following"], lists(1200, 300), 1500],
    ["fans only", ["fans"], lists(1200, 300), 1200],
    ["over the cap", ["fans", "following"], lists(4800, 900), 5000],
    ["no counts", ["fans", "following"], lists(), null],
    ["one included count missing", ["fans", "following"], lists(1200), null],
    ["an unincluded count missing", ["fans"], lists(1200), 1200],
    ["included system row missing", ["fans", "following"], [{ id: "fans", name: "Fans", usersCount: 5 }] as FanList[], null],
    ["custom list ignored", ["fans", "9"], lists(10, 300), 10],
  ])("%s", (_, includes, l, want) => {
    expect(recipientEstimate(new Set(includes), l)).toBe(want);
  });
});

describe("allModelsError", () => {
  const on: PriorityMassAction = { type: "setAllModels", on: true };
  it.each<[string, PriorityMassAction[], boolean, number, string | null]>([
    ["sensitive words first", [on], true, 2, SENSITIVE_BLOCK_MESSAGE],
    ["no Creator included", [on, { type: "setText", text: "x" }], false, 0, "No models picked for broadcast"],
    ["blank text", [on, { type: "setText", text: " " }], false, 2, "Add a text."],
    ["nothing included", [on, { type: "setText", text: "x" }, { type: "toggleInclude", id: "fans" },
      { type: "toggleInclude", id: "following" }], false, 2, "Pick at least one audience to include."],
    ["ok", [on, { type: "setText", text: "x" }], false, 2, null],
  ])("%s", (_, actions, sensitive, targets, want) => {
    expect(allModelsError(run(actions), sensitive, targets)).toBe(want);
  });
});

it.each<[number, number, string]>([
  [2, 6300, "Send a priority message from 2 Creators to about 6,300 fans?"],
  [1, 0, "Send a priority message from 1 Creator to about 0 fans?"],
])("allModelsConfirm(%i, %i)", (creators, fans, want) => {
  expect(allModelsConfirm(creators, fans)).toBe(want);
});

describe("unsure: maybe-sent marks live in the form, not in the shared results", () => {
  const on: PriorityMassAction = { type: "setAllModels", on: true };
  it.each<[string, PriorityMassAction[], Record<string, number>]>([
    ["a mark is kept through a failed result", [on, { type: "unsure", id: "a", at: 5 },
      { type: "results", v: [{ accountId: "a", ok: false, error: "e" }] }], { a: 5 }],
    ["the first mark wins", [on, { type: "unsure", id: "a", at: 5 }, { type: "unsure", id: "a", at: 9 }], { a: 5 }],
    ["an ok result drops only its own mark", [on, { type: "unsure", id: "a", at: 5 }, { type: "unsure", id: "b", at: 6 },
      { type: "results", v: [{ accountId: "a", ok: true }] }], { b: 6 }],
    ["Start over drops every mark", [on, { type: "unsure", id: "a", at: 5 },
      { type: "results", v: [{ accountId: "a", ok: false }] }, { type: "discardResults" }], {}],
  ])("%s", (_, actions, want) => {
    expect(run(actions).unsure).toEqual(want);
  });
});

describe("unsureFailure: did the run maybe get created?", () => {
  it.each<[string, unknown, boolean]>([
    ["network error", new TypeError("Failed to fetch"), true],
    ["5xx", new RelayError(502, null), true],
    ["clean 4xx", new RelayError(422, null), false],
    ["409 repeat guard", new RelayError(409, null), false],
  ])("%s", (_, e, want) => {
    expect(unsureFailure(e)).toBe(want);
  });
});

describe("tookRun: a run this fan-out created", () => {
  const since = Date.parse("2026-12-17T12:00:00Z");
  it.each<[string, { text: string; created_at: string }, boolean]>([
    ["same text, created after (zone-less UTC)", { text: "hi", created_at: "2026-12-17T12:00:05.123456" }, true],
    ["same text, within the clock skew", { text: "hi", created_at: new Date(since - RUN_CLOCK_SKEW_MS + 1000).toISOString() }, true],
    ["same text, client clock 5 minutes ahead", { text: "hi", created_at: "2026-12-17T11:55:00" }, true],
    ["same text, long before", { text: "hi", created_at: "2026-12-17T11:00:00" }, false],
    ["other text", { text: "yo", created_at: "2026-12-17T12:00:05" }, false],
  ])("%s", (_, r, want) => {
    expect(tookRun(r, "hi", since)).toBe(want);
  });
});
