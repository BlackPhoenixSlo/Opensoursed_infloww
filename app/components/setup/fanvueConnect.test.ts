import { afterEach, describe, expect, it } from "vitest";

import { claimTabDrafts } from "@/lib/draftOwner";

import {
  canStart, errorText, initialConnect, LINK_DEADLINE_MS, markConsentWindow, NOT_CONFIGURED, POLL_TIMEOUT_MS, pollDelay, pollTimeout, reduce,
  saveLinkContext, takeConsentWindowMark, takeLinkContext, takePendingLinkContext, type ConnectAction, type ConnectState, type LinkContext,
} from "./fanvueConnect";

const IDLE: ConnectState = { kind: "idle" };
const NOT_CONF: ConnectState = { kind: "not_configured" };
const STARTING: ConnectState = { kind: "starting" };
const T0 = 1_000_000;
const DEADLINE = T0 + LINK_DEADLINE_MS;
const LATE = DEADLINE;
const AWAIT: ConnectState = { kind: "awaiting", linkId: "L1", polls: 0, deadline: DEADLINE };
const CLOSED_WIN: ConnectState = { ...AWAIT, windowClosed: true };
const LINKED: ConnectState = { kind: "linked", accountId: "acc-1" };
const ERR: ConnectState = { kind: "error", reason: "expired" };
const STATES: [string, ConnectState][] = [
  ["idle", IDLE], ["not_configured", NOT_CONF], ["starting", STARTING], ["awaiting", AWAIT], ["linked", LINKED], ["error", ERR],
];

const START: ConnectAction = { type: "start" };
const STARTED: ConnectAction = { type: "started", linkId: "L1", now: T0 };
const PENDING: ConnectAction = { type: "poll", linkId: "L1", result: { state: "pending" }, now: T0 + 1 };
const PENDING_LATE: ConnectAction = { type: "poll", linkId: "L1", result: { state: "pending" }, now: LATE };
const POLL_LINKED: ConnectAction = { type: "poll", linkId: "L1", result: { state: "linked", account_id: "acc-1" }, now: T0 + 1 };
const POLL_LINKED_LATE: ConnectAction = { type: "poll", linkId: "L1", result: { state: "linked", account_id: "acc-1" }, now: LATE };
const POLL_WARN: ConnectAction = { type: "poll", linkId: "L1", result: { state: "linked", account_id: "acc-1", warning: "agency_link_missing" }, now: T0 + 1 };
const POLL_ERR: ConnectAction = { type: "poll", linkId: "L1", result: { state: "error", error: "account_mismatch" }, now: T0 + 1 };
const POLL_NOT_CONF: ConnectAction = { type: "poll", linkId: "L1", result: { state: "error", error: NOT_CONFIGURED }, now: T0 + 1 };
const STARTED_CLOSED: ConnectAction = { type: "started", linkId: "L1", closed: true, now: T0 };
const failed = (status: number, linkId = "L1", now = T0 + 1): ConnectAction => ({ type: "pollFailed", linkId, status, now });
const OTHER_LINK: ConnectAction = { type: "poll", linkId: "L2", result: { state: "linked", account_id: "acc-2" }, now: T0 + 1 };
const WIN_CLOSED: ConnectAction = { type: "windowClosed", linkId: "L1" };
const FAIL: ConnectAction = { type: "error", reason: "boom" };
const FAIL_NOT_CONF: ConnectAction = { type: "error", reason: NOT_CONFIGURED };
const RESET: ConnectAction = { type: "reset" };

const SAME = "same";
type Want = ConnectState | typeof SAME;

describe("reduce: every state × action", () => {
  const table: [string, ConnectState, ConnectAction, Want][] = [
    ["idle start", IDLE, START, STARTING],
    ["not_configured start retries once keys exist", NOT_CONF, START, STARTING],
    ["starting start", STARTING, START, SAME],
    ["awaiting start", AWAIT, START, SAME],
    ["linked start", LINKED, START, SAME],
    ["error start", ERR, START, STARTING],

    ["idle started", IDLE, STARTED, SAME],
    ["not_configured started", NOT_CONF, STARTED, SAME],
    ["starting started", STARTING, STARTED, AWAIT],
    ["starting started but the window was closed: retryable error, no polling", STARTING, STARTED_CLOSED, { kind: "error", reason: "window_closed" }],
    ["awaiting started closed", AWAIT, STARTED_CLOSED, SAME],
    ["awaiting started", AWAIT, STARTED, SAME],
    ["linked started", LINKED, STARTED, SAME],
    ["error started", ERR, STARTED, SAME],

    ["idle poll", IDLE, POLL_LINKED, SAME],
    ["not_configured poll", NOT_CONF, POLL_LINKED, SAME],
    ["starting poll", STARTING, POLL_LINKED, SAME],
    ["awaiting poll pending counts", AWAIT, PENDING, { ...AWAIT, polls: 1 }],
    ["awaiting poll linked", AWAIT, POLL_LINKED, LINKED],
    ["awaiting poll linked with warning", AWAIT, POLL_WARN, { ...LINKED, warning: "agency_link_missing" }],
    ["awaiting poll error", AWAIT, POLL_ERR, { kind: "error", reason: "account_mismatch" }],
    ["awaiting poll for another link", AWAIT, OTHER_LINK, SAME],
    ["awaiting poll not_configured shows the Keys state", AWAIT, POLL_NOT_CONF, NOT_CONF],

    ["idle pollFailed", IDLE, failed(500), SAME],
    ["not_configured pollFailed", NOT_CONF, failed(500), SAME],
    ["starting pollFailed", STARTING, failed(500), SAME],
    ["awaiting pollFailed network retries", AWAIT, failed(0), { ...AWAIT, polls: 1 }],
    ["awaiting pollFailed 5xx retries", AWAIT, failed(502), { ...AWAIT, polls: 1 }],
    ["awaiting pollFailed retry past the deadline times out", AWAIT, failed(500, "L1", LATE), { kind: "error", reason: "timeout" }],
    ["awaiting many fast polls before the deadline keep waiting", { ...AWAIT, polls: 500 }, failed(0, "L1", DEADLINE - 1), { ...AWAIT, polls: 501 }],
    ["awaiting pollFailed 401 is a lost session", AWAIT, failed(401), { kind: "error", reason: "session_expired" }],
    ["awaiting pollFailed 403 is someone else's link", AWAIT, failed(403), { kind: "error", reason: "principal_mismatch" }],
    ["awaiting pollFailed 404 expired", AWAIT, failed(404), { kind: "error", reason: "expired" }],
    ["awaiting pollFailed other 4xx stops", AWAIT, failed(422), { kind: "error", reason: "poll_failed:422" }],
    ["awaiting pollFailed for another link", AWAIT, failed(401, "L2"), SAME],
    ["linked pollFailed", LINKED, failed(500), SAME],
    ["error pollFailed", ERR, failed(500), SAME],
    ["awaiting pending past the deadline times out", AWAIT, PENDING_LATE, { kind: "error", reason: "timeout" }],
    ["awaiting linked past the deadline still links", AWAIT, POLL_LINKED_LATE, LINKED],
    ["linked poll", LINKED, POLL_ERR, SAME],
    ["error poll", ERR, POLL_LINKED, SAME],

    ["idle error", IDLE, FAIL, SAME],
    ["not_configured error", NOT_CONF, FAIL, SAME],
    ["starting error", STARTING, FAIL, { kind: "error", reason: "boom" }],
    ["starting not_configured", STARTING, FAIL_NOT_CONF, NOT_CONF],
    ["awaiting error", AWAIT, FAIL, { kind: "error", reason: "boom" }],
    ["awaiting not_configured shows the Keys state", AWAIT, FAIL_NOT_CONF, NOT_CONF],
    ["linked error", LINKED, FAIL, SAME],
    ["error error", ERR, FAIL, SAME],

    ["idle windowClosed", IDLE, WIN_CLOSED, SAME],
    ["not_configured windowClosed", NOT_CONF, WIN_CLOSED, SAME],
    ["starting windowClosed", STARTING, WIN_CLOSED, SAME],
    ["awaiting windowClosed asks for one final read", AWAIT, WIN_CLOSED, CLOSED_WIN],
    ["awaiting windowClosed twice", CLOSED_WIN, WIN_CLOSED, SAME],
    ["awaiting windowClosed for another link", AWAIT, { type: "windowClosed", linkId: "L2" }, SAME],
    ["linked windowClosed", LINKED, WIN_CLOSED, SAME],
    ["error windowClosed", ERR, WIN_CLOSED, SAME],
    ["window closed, final read pending: window_closed error", CLOSED_WIN, PENDING, { kind: "error", reason: "window_closed" }],
    ["window closed, final read failed in transit: window_closed error", CLOSED_WIN, failed(0), { kind: "error", reason: "window_closed" }],
    ["window closed, final read linked", CLOSED_WIN, POLL_LINKED, LINKED],
    ["window closed, final read error", CLOSED_WIN, POLL_ERR, { kind: "error", reason: "account_mismatch" }],
    ["window closed, final read 404", CLOSED_WIN, failed(404), { kind: "error", reason: "expired" }],

    ["idle reset", IDLE, RESET, SAME],
    ["not_configured reset", NOT_CONF, RESET, IDLE],
    ["starting reset", STARTING, RESET, SAME],
    ["awaiting reset", AWAIT, RESET, IDLE],
    ["linked reset", LINKED, RESET, SAME],
    ["error reset", ERR, RESET, IDLE],
  ];
  it.each(table)("%s", (_name, from, action, want) => {
    const out = reduce(from, action);
    if (want === SAME) expect(out).toBe(from);
    else expect(out).toEqual(want);
  });
});

describe("canStart", () => {
  it.each<[string, ConnectState, boolean]>([
    ["idle", IDLE, true], ["not_configured", NOT_CONF, true], ["starting", STARTING, false],
    ["awaiting", AWAIT, false], ["linked", LINKED, false], ["error", ERR, true],
  ])("%s → %s", (_name, s, ok) => {
    expect(canStart(s)).toBe(ok);
    expect(reduce(s, START) !== s).toBe(ok);
  });
});

describe("pollDelay", () => {
  it.each<[string, ConnectState, number | null]>([
    ...STATES.filter(([n]) => n !== "awaiting").map(([n, s]) => [n, s, null] as [string, ConnectState, null]),
    ["awaiting, first poll", AWAIT, 1500],
    ["awaiting, after a minute", { ...AWAIT, polls: 40 }, 5000],
    ["awaiting, much later", { ...AWAIT, polls: 140 }, 5000],
    ["awaiting, window closed: final read at once", CLOSED_WIN, 0],
  ])("%s → %s", (_name, s, ms) => {
    expect(pollDelay(s)).toBe(ms);
  });
});

describe("pollTimeout caps each read by the time left", () => {
  it.each<[string, ConnectState, number, number]>([
    ["idle", IDLE, T0, 0],
    ["awaiting, plenty left", AWAIT, T0, POLL_TIMEOUT_MS],
    ["awaiting, 4 s left", AWAIT, DEADLINE - 4000, 4000],
    ["awaiting, past the deadline", AWAIT, DEADLINE + 1, 0],
  ])("%s", (_name, s, now, ms) => {
    expect(pollTimeout(s, now)).toBe(ms);
  });
});

describe("initialConnect", () => {
  it.each<[string, Parameters<typeof initialConnect>[0], ConnectState]>([
    ["no resume", undefined, IDLE],
    ["iOS return with a link id polls it until 10 minutes from now", { linkId: "L1" }, AWAIT],
    ["iOS return with an error", { error: "expired" }, ERR],
  ])("%s", (_name, resume, want) => {
    expect(initialConnect(resume, T0)).toEqual(want);
  });
});

describe("errorText", () => {
  it.each<[string, string]>([
    ["expired", "The Fanvue link expired. Try again."],
    ["window_closed", "The Fanvue window was closed before the link finished. Try again."],
    ["account_mismatch", "That Fanvue account is not the creator being relinked."],
    ["not_a_creator", "Connect each creator directly: approve on Fanvue signed in as the creator, not a fan or team account."],
    ["creator_taken", "That Fanvue creator is already linked to another agency."],
    ["not_your_creator", "Only the agency that owns this creator can relink it."],
    ["creator_unowned", "This Fanvue creator's last link did not finish. An admin needs to relink it."],
    ["sign_in_required", "Your session expired during the Fanvue link. Sign in and try again."],
    ["held_elsewhere", "This Creator is held by another agency."],
    ["cell_held", "The server is updating. Try again in a minute."],
    ["consent:access_denied", "Fanvue consent was declined."],
    ["token_exchange:invalid_client", "Fanvue link failed (token_exchange:invalid_client)."],
  ])("%s", (reason, text) => {
    expect(errorText(reason)).toBe(text);
  });
});

describe("link context across a same-window consent", () => {
  const CTX: LinkContext = { fresh: true, details: { name: "Bella", gender: "Female" }, draftId: "d1" };
  const signIn = (who: string) => {
    sessionStorage.removeItem("oi:draft-owner");
    claimTabDrafts(who, () => {});
  };
  afterEach(() => sessionStorage.clear());

  it.each<[string, () => LinkContext | undefined]>([
    ["an error-only return", takePendingLinkContext], ["a link-id return", () => takeLinkContext("L7")],
  ])("%s never hands one person's details to the next, and drops them", (_name, take) => {
    signIn("u:a");
    saveLinkContext("L7", CTX);
    signIn("u:b");
    expect(take()).toBeUndefined();
    expect(Object.keys(sessionStorage)).toEqual(["oi:draft-owner"]);
    signIn("u:a");
    expect(take()).toBeUndefined();
  });
  it("the same person signed in again gets their details back", () => {
    signIn("u:a");
    saveLinkContext("L8", CTX);
    signIn("u:a");
    expect(takePendingLinkContext()).toEqual(CTX);
  });
  it.each([JSON.stringify(CTX), "null", "7", "{"])("an unknown stored shape %s reads as no context", (raw) => {
    sessionStorage.setItem("fanvue-link:L4", raw);
    expect(takeLinkContext("L4")).toBeUndefined();
    expect(sessionStorage.length).toBe(0);
  });
  it("an error-only return takes the pending attempt's context once", () => {
    saveLinkContext("L5", { ...CTX, accountId: "acc-5" });
    expect(takePendingLinkContext()).toEqual({ ...CTX, accountId: "acc-5" });
    expect(takePendingLinkContext()).toBeUndefined();
    expect(takeLinkContext("L5")).toBeUndefined();
  });
  it("a link-id return clears the pending attempt", () => {
    saveLinkContext("L6", CTX);
    expect(takeLinkContext("L6")).toEqual(CTX);
    expect(takePendingLinkContext()).toBeUndefined();
  });
  it("only a window marked as the consent popup reads as one, once", () => {
    expect(takeConsentWindowMark()).toBe(false);
    markConsentWindow(window);
    expect(takeConsentWindowMark()).toBe(true);
    expect(takeConsentWindowMark()).toBe(false);
    expect(() => markConsentWindow({} as Window)).not.toThrow();
  });
  it("is taken back once for its link id", () => {
    saveLinkContext("L1", CTX);
    expect(takeLinkContext("L2")).toBeUndefined();
    expect(takeLinkContext("L1")).toEqual(CTX);
    expect(takeLinkContext("L1")).toBeUndefined();
  });
  it("a storage failure loses the context, never throws", () => {
    const set = Storage.prototype.setItem;
    Storage.prototype.setItem = () => { throw new Error("quota"); };
    try {
      expect(() => saveLinkContext("L3", CTX)).not.toThrow();
    } finally {
      Storage.prototype.setItem = set;
    }
    expect(takeLinkContext("L3")).toBeUndefined();
  });
});
