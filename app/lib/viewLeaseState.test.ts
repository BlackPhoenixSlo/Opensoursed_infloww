import { describe, expect, it } from "vitest";

import {
  canPost, INITIAL_LEASE, leaseBody, nextSend, RESUME_WARM_MS, SELECTED_SOURCE, shouldPostNow, sortedIds, startLease,
  union, viewLeaseReducer, type Action, type Send, type ViewLeaseState,
} from "./viewLeaseState";

const run = (actions: Action[], from: ViewLeaseState = INITIAL_LEASE) => actions.reduce(viewLeaseReducer, from);
const select = (id: string): Action => ({ type: "Hold", source: SELECTED_SOURCE, accountIds: [id] });
const unselect: Action = { type: "Release", source: SELECTED_SOURCE };
const opened: Action = { type: "Opened" };
const posted = (o: boolean, opens = 0): Action => ({ type: "Posted", opened: o, opens });
const hold = (source: string, ...ids: string[]): Action => ({ type: "Hold", source, accountIds: ids });
const release = (source: string): Action => ({ type: "Release", source });
const hidden = (h: boolean, at = 0): Action => ({ type: h ? "Hidden" : "Shown", at });
const idle = (i: boolean): Action => ({ type: "Idle", idle: i });

describe("viewLeaseReducer: Opened and Posted", () => {
  it.each<[string, Action[], { ready: boolean; openSent: boolean; opened: boolean }]>([
    ["a fresh load is not ready and its first post carries opened", [], { ready: false, openSent: false, opened: true }],
    ["the stream opening (or the wait) makes it ready", [opened], { ready: true, openSent: false, opened: true }],
    ["Opened twice is one", [opened, opened], { ready: true, openSent: false, opened: true }],
    ["the answered opening post ends opened", [opened, posted(true)], { ready: true, openSent: true, opened: false }],
    ["a renewal without opened leaves it pending", [opened, posted(false)], { ready: true, openSent: false, opened: true }],
    ["later renewals never carry opened again", [opened, posted(true), posted(false)],
      { ready: true, openSent: true, opened: false }],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect({ ready: s.ready, openSent: s.openSent, opened: leaseBody(s, "t").opened }).toEqual(want);
  });

  it("an action that changes nothing keeps the same state object", () => {
    const s = run([opened, posted(true), select("A")]);
    expect(viewLeaseReducer(s, opened)).toBe(s);
    expect(viewLeaseReducer(s, posted(true))).toBe(s);
    expect(viewLeaseReducer(s, select("A"))).toBe(s);
    expect(viewLeaseReducer(run([]), unselect)).toBe(INITIAL_LEASE);
  });
});

describe("leaseBody: the selected Creator is the first lease source", () => {
  it.each<[string, Action[], { account_ids: string[]; selected: string | null }]>([
    ["nothing selected (the All view, a Settings page)", [opened], { account_ids: [], selected: null }],
    ["a selected Creator is leased and named", [opened, select("B")], { account_ids: ["B"], selected: "B" }],
    ["a new selection replaces it", [opened, select("B"), select("A")], { account_ids: ["A"], selected: "A" }],
    ["back to the All view releases it", [opened, select("B"), unselect], { account_ids: [], selected: null }],
    ["another source's Creators join the union, sorted", [opened, select("B"),
      { type: "Hold", source: "strip", accountIds: ["C", "A", "C"] }], { account_ids: ["A", "B", "C"], selected: "B" }],
  ])("%s", (_name, actions, want) => {
    const b = leaseBody(run(actions), "tab-1");
    expect({ account_ids: b.account_ids, selected: b.selected }).toEqual(want);
    expect(b.tab).toBe("tab-1");
  });

  it("union lists each Creator once", () => {
    expect(union(run([select("A"), { type: "Hold", source: "chat", accountIds: ["A"] }]))).toEqual(["A"]);
  });
});

describe("shouldPostNow", () => {
  const ready = run([opened, posted(true)]);
  it.each<[string, ViewLeaseState, ViewLeaseState, boolean]>([
    ["never before ready, whatever changed", INITIAL_LEASE, run([select("A")]), false],
    ["becoming ready posts the opening post at once", run([select("A")]), run([select("A"), opened]), true],
    ["becoming ready with nothing selected still posts (Settings, Dashboard)", INITIAL_LEASE, run([opened]), true],
    ["a selection posts at once (its Select refresh)", ready, run([select("A")], ready), true],
    ["a changed selection posts at once", run([select("A")], ready), run([select("A"), select("B")], ready), true],
    ["a selection to a Creator already in the union still posts", run([{ type: "Hold", source: "strip",
      accountIds: ["A"] }], ready), run([{ type: "Hold", source: "strip", accountIds: ["A"] }, select("A")], ready), true],
    ["the same selection does not post", run([select("A")], ready), run([select("A"), posted(false)], ready), false],
    ["a union gain posts at once", ready, run([{ type: "Hold", source: "strip", accountIds: ["C"] }], ready), true],
    ["a union loss waits for the next tick", run([{ type: "Hold", source: "strip", accountIds: ["C", "D"] }], ready),
      run([{ type: "Hold", source: "strip", accountIds: ["C"] }], ready), false],
    ["back to the All view (selection to none) posts", run([select("A")], ready), run([select("A"), unselect], ready),
      true],
  ])("%s", (_name, prev, next, want) => {
    expect(shouldPostNow(prev, next)).toBe(want);
  });
});

describe("Hold and Release: the on-screen sources (the open chat, the rail's and the strip's visible rows)", () => {
  it.each<[string, Action[], string[]]>([
    ["the strip's visible tabs are leased", [hold("strip", "B", "A")], ["A", "B"]],
    ["scrolling the strip replaces its set", [hold("strip", "A", "B"), hold("strip", "C", "D")], ["C", "D"]],
    ["sources union, each Creator once", [hold("strip", "A", "B"), hold("rail", "B", "C"), hold("chat", "A")],
      ["A", "B", "C"]],
    ["releasing one source keeps another's hold on the same Creator", [hold("strip", "A", "B"), hold("chat", "A"),
      release("strip")], ["A"]],
    ["releasing every source leases nothing", [hold("strip", "A"), hold("rail", "B"), release("strip"),
      release("rail")], []],
    ["the All view's strip leases only what it shows, nothing selected", [hold("strip", "A", "B")], ["A", "B"]],
  ])("%s", (_name, actions, want) => {
    expect(leaseBody(run([opened, ...actions]), "t").account_ids).toEqual(want);
  });

  it("the All view (nothing selected) names no selected Creator", () => {
    expect(leaseBody(run([opened, hold("strip", "A", "B")]), "t").selected).toBeNull();
  });
});

describe("Visibility and Idle: a hidden or idle tab renews nothing", () => {
  const sent = [opened, posted(true)];
  it.each<[string, Action[], boolean]>([
    ["a ready, visible, active tab posts", sent, true],
    ["not before ready", [], false],
    ["a hidden tab does not", [...sent, hidden(true)], false],
    ["an idle tab does not", [...sent, idle(true)], false],
    ["hidden and idle: not", [...sent, hidden(true), idle(true)], false],
    ["shown again posts", [...sent, hidden(true), hidden(false)], true],
    ["back from Idle mode posts", [...sent, idle(true), idle(false)], true],
    ["shown again while still idle: not", [...sent, idle(true), hidden(true), hidden(false)], false],
    ["a load opening hidden still sends its opening post", [opened, hidden(true)], true],
    ["a load opening in Idle mode still sends its opening post", [opened, idle(true)], true],
  ])("%s", (_name, actions, want) => {
    expect(canPost(run(actions))).toBe(want);
  });

  it("Visibility or Idle that changes nothing keeps the same state object", () => {
    const s = run([opened, hidden(true), idle(true)]);
    expect(viewLeaseReducer(s, hidden(true))).toBe(s);
    expect(viewLeaseReducer(s, idle(true))).toBe(s);
  });

  const ready = run([opened, posted(true), hold("strip", "A")]);
  const away = (a: Action) => run([a], ready);
  it.each<[string, ViewLeaseState, ViewLeaseState, boolean]>([
    ["going hidden posts nothing", ready, away(hidden(true)), false],
    ["going idle posts nothing", ready, away(idle(true)), false],
    ["a union gain while hidden posts nothing", away(hidden(true)), run([hidden(true), hold("strip", "A", "B")], ready),
      false],
    ["a selection while idle posts nothing", away(idle(true)), run([idle(true), select("B")], ready), false],
    ["shown again posts at once", away(hidden(true)), run([hidden(true), hidden(false)], ready), true],
    ["back from Idle mode posts at once", away(idle(true)), run([idle(true), idle(false)], ready), true],
    ["shown again while still idle posts nothing", run([idle(true), hidden(true)], ready),
      run([idle(true), hidden(true), hidden(false)], ready), false],
    ["a union gain posts at once", ready, run([hold("rail", "C")], ready), true],
    ["a union loss (a tab scrolled away) waits for the next tick", run([hold("strip", "A", "B")], ready),
      run([hold("strip", "B")], ready), false],
    ["a released source waits for the next tick", run([hold("chat", "C")], ready),
      run([hold("chat", "C"), release("chat")], ready), false],
  ])("%s", (_name, prev, next, want) => {
    expect(shouldPostNow(prev, next)).toBe(want);
  });

  it("a load that opens hidden sends its opening post at once, leasing nothing; shown, it leases at once", () => {
    const loadHidden = run([hidden(true), hold("strip", "A"), select("B"), opened]);
    expect(shouldPostNow(run([hidden(true), hold("strip", "A"), select("B")]), loadHidden)).toBe(true);
    expect(leaseBody(loadHidden, "t")).toEqual({ tab: "t", account_ids: [], selected: null, opened: true });
    const answered = viewLeaseReducer(loadHidden, posted(true));
    expect(canPost(answered)).toBe(false);
    const shown = viewLeaseReducer(answered, hidden(false));
    expect(shouldPostNow(answered, shown)).toBe(true);
    expect(leaseBody(shown, "t")).toEqual({ tab: "t", account_ids: ["A", "B"], selected: "B", opened: false });
  });

  it("a hidden load's opening post the Relay did not answer is retried by the tick, still leasing nothing", () => {
    const s = run([hidden(true), hold("strip", "A"), opened, posted(false)]);
    expect(canPost(s)).toBe(true);
    expect(leaseBody(s, "t").account_ids).toEqual([]);
    expect(shouldPostNow(s, viewLeaseReducer(s, hold("strip", "A", "B")))).toBe(false);
  });
});

describe("Resume: shown after RESUME_WARM_MS hidden, or a bfcache restore, re-sends opened", () => {
  const MIN = 60_000;
  const sent = run([opened, posted(true), hold("strip", "A")]);
  const gone = run([hidden(true, 1_000)], sent);
  const away = (ms: number, a: Action[] = []) => run([...a, hidden(false, 1_000 + ms)], gone);
  const resumed: Action = { type: "Resumed" };
  it.each<[string, ViewLeaseState, ViewLeaseState, boolean, string[]]>([
    ["hidden 6 min, shown: opened posted at once", gone, away(6 * MIN), true, ["A"]],
    ["hidden exactly RESUME_WARM_MS: opened", gone, away(RESUME_WARM_MS), true, ["A"]],
    ["hidden 1 min, shown: a plain renewal", gone, away(MIN), false, ["A"]],
    ["hidden just under RESUME_WARM_MS: a plain renewal", gone, away(RESUME_WARM_MS - 1), false, ["A"]],
    ["hidden 6 min, shown in Idle mode: opened, leasing nothing", run([idle(true)], gone),
      away(6 * MIN, [idle(true)]), true, []],
    ["pageshow persisted (bfcache restore): opened", sent, run([resumed], sent), true, ["A"]],
    ["pageshow persisted while hidden: opened, leasing nothing", gone, run([resumed], gone), true, []],
  ])("%s", (_name, prev, next, open, leased) => {
    expect(shouldPostNow(prev, next)).toBe(true);
    const b = leaseBody(next, "t");
    expect({ opened: b.opened, account_ids: b.account_ids }).toEqual({ opened: open, account_ids: leased });
  });

  it("each resume is one new open; its answer ends it", () => {
    const once = away(6 * MIN, [{ type: "Cached", at: 1_000 }]);
    expect(once.opens).toBe(1);
    expect(viewLeaseReducer(once, resumed).opens).toBe(1);
    const done = run([resumed, posted(true, 1)], once);
    expect(leaseBody(done, "t").opened).toBe(false);
    expect(run([resumed], done).opens).toBe(2);
  });

  it("an older open's late answer does not end a newer resume's open", () => {
    const back = run([resumed], sent);
    const late = viewLeaseReducer(back, posted(true, 0));
    expect(late).toBe(back);
    expect(leaseBody(late, "t").opened).toBe(true);
  });

  it("a load not yet answered advances on a qualifying return", () => {
    const loading = run([opened, hidden(true, 0), hidden(false, 10 * MIN), posted(true, 0)]);
    expect(loading.opens).toBe(1);
    expect(leaseBody(loading, "t").opened).toBe(true);
  });

  it("a visible tab's bfcache restore posts even with no lease change", () => {
    expect(shouldPostNow(sent, run([resumed], sent))).toBe(true);
    expect(shouldPostNow(sent, run([posted(false)], sent))).toBe(false);
  });
});

describe("nextSend: the reducer owns the in-flight open and its generation", () => {
  const G = 7;
  const at = (actions: Action[]) => run(actions, startLease(G));
  const posting = (opens: number): Action => ({ type: "Posting", opens });
  const failed = (opens: number): Action => ({ type: "Failed", opened: true, opens });
  const back = [hidden(true, 0), hidden(false, 10 * 60_000)];
  it.each<[string, Action[], Send | null, boolean]>([
    ["not ready: nothing", [], null, true],
    ["the load's open is plain, on the mount's generation", [opened], "plain", true],
    ["while it is out a visible tab still renews, without opened", [opened, posting(G)], "plain", false],
    ["while it is out a hidden tab sends nothing", [opened, posting(G), hidden(true)], null, false],
    ["a failed open is sent again", [opened, posting(G), failed(G)], "plain", true],
    ["an answered open renews plain", [opened, posting(G), posted(true, G)], "plain", false],
    ["a qualifying return is a resume", [opened, posting(G), posted(true, G), ...back], "resume", true],
    ["a return while the load's open is out is a resume", [opened, posting(G), ...back], "resume", true],
    ["the load's late answer leaves the resume pending", [opened, posting(G), ...back, posted(true, G)], "resume", true],
    ["the resume out: plain renewals", [opened, posting(G), ...back, posting(G + 1)], "plain", false],
    ["the resume failed: resumed again", [opened, ...back, posting(G + 1), failed(G + 1)], "resume", true],
    ["a plain post's failure does not release the open", [opened, posting(G),
      { type: "Failed", opened: false, opens: G }], "plain", false],
  ])("%s", (_name, actions, send, open) => {
    const s = at(actions);
    expect(nextSend(s)).toBe(send);
    expect(leaseBody(s, "t").opened).toBe(open);
  });

  it("the generation is the mount's, plus one per reopen", () => {
    expect(at([opened, ...back, ...back]).opens).toBe(G + 2);
  });

  it.each<[string, Action[], Action]>([
    ["Posting", [opened], posting(G)],
    ["a Failed open while hidden (the tick retries it)", [opened, posting(G), hidden(true)], failed(G)],
    ["a Posted open", [opened, posting(G)], posted(true, G)],
  ])("%s posts nothing by itself", (_name, actions, action) => {
    const prev = at(actions);
    expect(shouldPostNow(prev, viewLeaseReducer(prev, action))).toBe(false);
  });

  it("a union gain while the open is out posts a renewal at once", () => {
    const prev = at([opened, posting(G)]);
    const next = viewLeaseReducer(prev, hold("strip", "A"));
    expect(shouldPostNow(prev, next)).toBe(true);
    expect(leaseBody(next, "t")).toEqual({ tab: "t", account_ids: ["A"], selected: null, opened: false });
  });
});

describe("sortedIds: each Creator once, sorted; the same array when nothing changed", () => {
  const prev = ["A", "B"];
  it.each<[string, string[], readonly string[] | undefined, string[], boolean]>([
    ["sorts and drops repeats", ["B", "A", "B"], undefined, ["A", "B"], false],
    ["the same Creators keep the previous array", ["B", "A"], prev, ["A", "B"], true],
    ["a change is a new array", ["A"], prev, ["A"], false],
    ["empty", [], undefined, [], false],
  ])("%s", (_name, ids, before, want, kept) => {
    const got = sortedIds(ids, before);
    expect(got).toEqual(want);
    expect(got === before).toBe(kept);
  });
});
