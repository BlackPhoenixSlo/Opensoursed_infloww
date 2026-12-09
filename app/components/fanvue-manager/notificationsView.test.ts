import { describe, expect, it } from "vitest";

import { NOTIFICATION_TYPES, isNotificationType } from "@/lib/fanvueManagerRoute";

import { fanvueListView } from "./fanvueListView";
import {
  NOTIFICATIONS_PAGE, NOTIFICATION_TABS, buildNotificationsQuery, isReadable, notificationsInitial, notificationsMore, unreadOf,
  type NotificationsView,
} from "./notificationsView";

describe("notification type table", () => {
  it("has exactly the 12 route types, each with a label", () => {
    expect(Object.keys(NOTIFICATION_TABS)).toEqual([...NOTIFICATION_TYPES]);
    for (const t of NOTIFICATION_TYPES) expect(NOTIFICATION_TABS[t].label).not.toBe("");
  });

  it.each([
    ["all", {}], ["comments", { type: "commented" }], ["likes", { type: "favorited" }], ["purchases", { type: "purchases" }],
    ["subscriptions", { type: "subscribed" }], ["tips", { type: "tip" }], ["follows", { type: "followed" }],
    ["polls", { type: "poll" }], ["promotions", { type: "promotion" }], ["account-health", { type: "account_health" }],
    ["at-risk", { type: "at_risk" }],
  ] as const)("%s reads %j", (tab, read) => {
    expect(NOTIFICATION_TABS[tab]).toEqual({ label: expect.any(String), read });
    expect(isReadable(tab)).toBe(true);
  });

  it("payouts has no Fanvue type: no read, greyed by its Lacks control", () => {
    expect(NOTIFICATION_TABS.payouts).toEqual({ label: "Payouts", lacks: "/notifications/{type}#payouts" });
    expect(isReadable("payouts")).toBe(false);
  });

  it.each([["all", true], ["at-risk", true], ["tip", false], ["__proto__", false], ["", false]] as const)("isNotificationType(%s) → %s", (s, want) => {
    expect(isNotificationType(s)).toBe(want);
  });
});

describe("notifications query", () => {
  it.each([
    ["all", [], [{ limit: NOTIFICATIONS_PAGE, offset: 0 }]],
    ["tips", [], [{ limit: NOTIFICATIONS_PAGE, offset: 0, type: "tip" }]],
    ["comments", [notificationsMore(1)], [0, 20].map((offset) => ({ limit: NOTIFICATIONS_PAGE, offset, type: "commented" }))],
    ["all", [notificationsMore(1), notificationsMore(2)], [0, 20, 40].map((offset) => ({ limit: NOTIFICATIONS_PAGE, offset }))],
    ["at-risk", [], [{ limit: NOTIFICATIONS_PAGE, offset: 0, type: "at_risk" }]],
    ["payouts", [], null],
  ] as const)("%s after %j", (tab, actions, want) => {
    const v = (actions as readonly ReturnType<typeof notificationsMore>[]).reduce(fanvueListView<NotificationsView>, notificationsInitial(tab));
    expect(buildNotificationsQuery(v)).toEqual(want);
  });
});

describe("unread counts", () => {
  const counts = { all: 6, tip: 2, subscribed: 1, commented: 0, purchases: null, followed: 4 };
  it.each([
    ["all", 6], ["tips", 2], ["subscriptions", 1], ["comments", 0], ["purchases", 0], ["likes", 0], ["follows", 4], ["payouts", 0],
  ] as const)("%s → %d", (tab, want) => expect(unreadOf(counts, tab)).toBe(want));

  it("no counts → 0", () => expect(unreadOf(undefined, "all")).toBe(0));
});
