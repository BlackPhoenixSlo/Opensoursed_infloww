import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  clearReminder,
  reminderCount,
  reminderKey,
  startReminder,
  TIMED_REMINDER_CAP,
} from "@/components/chat/timedReminders";
import {
  loadFanMru,
  loadFanState,
  saveFanMru,
  saveFanState,
  VAULT_FAN_STORAGE_CAP,
} from "@/components/chat/vaultPickerPersist";
import { SCRIPT_CURSOR_CAP, useScriptCursor } from "@/hooks/useScriptCursor";
import {
  closeOpenFanChannel,
  flushOpenFanDiscovery,
  PEER_DISCOVERY_MS,
  registerOpenFan,
  resetStoragePrefixOrder,
  STORAGE_LRU_PREFIX,
  touchStorageKey,
  trimStoragePrefix,
} from "@/lib/boundedStoragePrefix";
import { useFanLanguage } from "@/lib/fanLanguage";
import {
  GROUP_HEARTBEAT_TTL_MS,
  GROUP_TAB_KEY_PREFIX,
  readAllLiveGroupTabs,
  writeGroupTabRegistry,
} from "@/lib/groupChannel";
import { runIdentityResets } from "@/lib/identityReset";

function countPrefix(prefix: string): number {
  let n = 0;
  for (let i = 0; i < window.localStorage.length; i++) {
    if (window.localStorage.key(i)?.startsWith(prefix)) n++;
  }
  return n;
}

afterEach(() => {
  runIdentityResets();
  resetStoragePrefixOrder();
  window.localStorage.clear();
  vi.useRealTimers();
});

describe("NH4 bounded localStorage prefixes", () => {
  it("caps vault-state and vault-mru per-fan keys at VAULT_FAN_STORAGE_CAP", () => {
    flushOpenFanDiscovery();
    for (let i = 1; i <= VAULT_FAN_STORAGE_CAP + 30; i++) {
      saveFanState("a1", i, { listId: null, sort: "newest", type: "all" });
      saveFanMru("a1", i, [i]);
    }
    expect(countPrefix("chatterly:vault-state:")).toBe(VAULT_FAN_STORAGE_CAP);
    expect(countPrefix("chatterly:vault-mru:")).toBe(VAULT_FAN_STORAGE_CAP);
    expect(loadFanState("a1", 1)).toBeNull();
    expect(loadFanState("a1", VAULT_FAN_STORAGE_CAP + 30)).not.toBeNull();
    expect(loadFanMru("a1", 1)).toEqual([]);
    expect(loadFanMru("a1", VAULT_FAN_STORAGE_CAP + 30)).toEqual([VAULT_FAN_STORAGE_CAP + 30]);
  });

  it("caps chatterly:scriptCursor: keys at SCRIPT_CURSOR_CAP", () => {
    flushOpenFanDiscovery();
    for (let i = 1; i <= SCRIPT_CURSOR_CAP + 15; i++) {
      window.localStorage.setItem(`chatterly:scriptCursor:a1:${i}`, JSON.stringify({ scriptId: "s1", step: 1 }));
    }
    const { result, unmount } = renderHook(() => useScriptCursor("a1", SCRIPT_CURSOR_CAP + 16));
    act(() => result.current[1]({ scriptId: "s1", step: 2 }));
    unmount();
    expect(countPrefix("chatterly:scriptCursor:")).toBe(SCRIPT_CURSOR_CAP);
    expect(window.localStorage.getItem(`chatterly:scriptCursor:a1:${SCRIPT_CURSOR_CAP + 16}`)).not.toBeNull();
  });

  it("keeps mp:fan-lang: uncapped so per-fan language choices survive permanently", () => {
    for (let i = 1; i <= 215; i++) {
      window.localStorage.setItem(`mp:fan-lang:a1:${i}`, "es");
    }
    const { result, unmount } = renderHook(() => useFanLanguage("a1", 216));
    act(() => result.current[1]("fr"));
    unmount();
    expect(countPrefix("mp:fan-lang:")).toBe(216);
    expect(window.localStorage.getItem("mp:fan-lang:a1:1")).toBe("es");
    expect(window.localStorage.getItem("mp:fan-lang:a1:216")).toBe("fr");
  });

  it("timedReminders evicts only fired/past reminders and never drops pending future timers or storage keys", () => {
    vi.useFakeTimers();
    const base = Date.UTC(2026, 11, 13, 12, 0, 0);
    vi.setSystemTime(base);

    for (let i = 1; i <= TIMED_REMINDER_CAP + 10; i++) {
      startReminder(reminderKey("a1", i)!, 60);
    }
    expect(reminderCount()).toBe(TIMED_REMINDER_CAP + 10);
    expect(countPrefix("chatterly:timed-reminder:")).toBe(TIMED_REMINDER_CAP + 10);

    vi.advanceTimersByTime(61 * 60_000);
    startReminder(reminderKey("a1", 9999)!, 60);
    expect(reminderCount()).toBe(TIMED_REMINDER_CAP);
    expect(countPrefix("chatterly:timed-reminder:")).toBe(TIMED_REMINDER_CAP);
    expect(window.localStorage.getItem(reminderKey("a1", 9999)!)).not.toBeNull();

    runIdentityResets();
    expect(reminderCount()).toBe(0);
    for (let i = 1; i <= TIMED_REMINDER_CAP + 10; i++) clearReminder(reminderKey("a1", i)!);
    clearReminder(reminderKey("a1", 9999)!);
  });

  it("persists real LRU order per prefix across reloads instead of evicting alphabetically", async () => {
    const pref = "test:lru:";
    for (const id of ["a1:z9", "a1:m5", "a1:a1"]) {
      window.localStorage.setItem(`${pref}${id}`, "1");
      touchStorageKey(pref, `${pref}${id}`, 3);
    }
    expect(JSON.parse(window.localStorage.getItem(`${STORAGE_LRU_PREFIX}${pref}`)!)).toEqual(["a1:z9", "a1:m5", "a1:a1"]);

    vi.resetModules();
    const fresh = await import("@/lib/boundedStoragePrefix");
    try {
      fresh.flushOpenFanDiscovery();
      window.localStorage.setItem(`${pref}a1:new`, "1");
      fresh.trimStoragePrefix(pref, `${pref}a1:new`, 3);
      expect(window.localStorage.getItem(`${pref}a1:z9`)).toBeNull();
      expect(window.localStorage.getItem(`${pref}a1:a1`)).toBe("1");
      expect(window.localStorage.getItem(`${pref}a1:m5`)).toBe("1");
      expect(window.localStorage.getItem(`${pref}a1:new`)).toBe("1");
    } finally {
      fresh.resetStoragePrefixOrder();
    }
  });

  it("never evicts keys of fans open in a live sibling window or live group tab, even before who replies land", async () => {
    const pref = "chatterly:scriptCursor:";
    for (let i = 1; i <= 5; i++) {
      const k = `${pref}a1:${i}`;
      window.localStorage.setItem(k, String(i));
      touchStorageKey(pref, k, 5);
    }

    vi.resetModules();
    const tabB = await import("@/lib/boundedStoragePrefix");
    const tabA = await (async () => {
      vi.resetModules();
      return import("@/lib/boundedStoragePrefix");
    })();
    const releaseB = tabB.registerOpenFan("a1", 1);
    writeGroupTabRegistry("grp-live", Date.now(), [{ accountId: "a1", fanId: 2 }]);

    try {
      window.localStorage.setItem(`${pref}a1:6`, "6");
      tabA.trimStoragePrefix(pref, `${pref}a1:6`, 5);
      expect(window.localStorage.getItem(`${pref}a1:1`)).toBe("1");

      await new Promise((r) => setTimeout(r, PEER_DISCOVERY_MS + 30));
      expect(window.localStorage.getItem(`${pref}a1:1`)).toBe("1");
      expect(window.localStorage.getItem(`${pref}a1:2`)).toBe("2");
      expect(window.localStorage.getItem(`${pref}a1:3`)).toBeNull();
      expect(window.localStorage.getItem(`${pref}a1:6`)).toBe("6");
    } finally {
      releaseB();
      tabB.closeOpenFanChannel();
      tabA.closeOpenFanChannel();
      closeOpenFanChannel();
    }
  });

  it("protects overdue unfired reminders persisted before reload from over-cap eviction", () => {
    vi.useFakeTimers();
    const base = Date.UTC(2026, 11, 13, 12, 0, 0);
    vi.setSystemTime(base);
    flushOpenFanDiscovery();

    const overdueKey = reminderKey("a1", 777)!;
    window.localStorage.setItem(overdueKey, String(base - 60_000));
    for (let i = 1; i <= TIMED_REMINDER_CAP; i++) {
      startReminder(reminderKey("a1", i)!, 1);
    }
    vi.advanceTimersByTime(2 * 60_000);
    startReminder(reminderKey("a1", 888)!, 30);

    expect(window.localStorage.getItem(overdueKey)).toBe(String(base - 60_000));
    expect(window.localStorage.getItem(reminderKey("a1", 1)!)).toBeNull();
    clearReminder(overdueKey);
    clearReminder(reminderKey("a1", 888)!);
    for (let i = 1; i <= TIMED_REMINDER_CAP; i++) clearReminder(reminderKey("a1", i)!);
  });

  it("does not overwrite a newer deadline rescheduled by another tab when an older timer fires", () => {
    vi.useFakeTimers();
    const base = Date.UTC(2026, 11, 13, 12, 0, 0);
    vi.setSystemTime(base);
    flushOpenFanDiscovery();

    const k = reminderKey("a1", 42)!;
    startReminder(k, 1);
    const laterDeadline = base + 30 * 60_000;
    window.localStorage.setItem(k, String(laterDeadline));

    vi.advanceTimersByTime(2 * 60_000);
    expect(window.localStorage.getItem(k)).toBe(String(laterDeadline));
    clearReminder(k);
  });

  it("refreshes LRU recency on reads without extra localStorage writes", () => {
    flushOpenFanDiscovery();
    for (let i = 1; i <= VAULT_FAN_STORAGE_CAP; i++) {
      saveFanState("a1", i, { listId: null, sort: "newest", type: "all" });
    }
    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    expect(loadFanState("a1", 1)).not.toBeNull();
    expect(setSpy).not.toHaveBeenCalled();
    setSpy.mockRestore();

    saveFanState("a1", VAULT_FAN_STORAGE_CAP + 1, { listId: null, sort: "newest", type: "all" });
    expect(loadFanState("a1", 1)).not.toBeNull();
    expect(loadFanState("a1", 2)).toBeNull();
  });

  it("re-announces mounted open fans after bfcache pagehide -> pageshow persisted", async () => {
    const pref = "chatterly:scriptCursor:";
    for (let i = 1; i <= 4; i++) {
      const k = `${pref}a1:${i}`;
      window.localStorage.setItem(k, String(i));
      touchStorageKey(pref, k, 4);
    }

    vi.resetModules();
    const tabB = await import("@/lib/boundedStoragePrefix");
    const tabA = await (async () => {
      vi.resetModules();
      return import("@/lib/boundedStoragePrefix");
    })();
    const releaseB = tabB.registerOpenFan("a1", 1);
    await new Promise((r) => setTimeout(r, PEER_DISCOVERY_MS + 30));

    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
    await new Promise((r) => setImmediate(r));
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    await new Promise((r) => setTimeout(r, PEER_DISCOVERY_MS + 30));

    try {
      window.localStorage.setItem(`${pref}a1:5`, "5");
      tabA.trimStoragePrefix(pref, `${pref}a1:5`, 4);
      expect(window.localStorage.getItem(`${pref}a1:1`)).toBe("1");
      expect(window.localStorage.getItem(`${pref}a1:2`)).toBeNull();
    } finally {
      releaseB();
      tabB.closeOpenFanChannel();
      tabA.closeOpenFanChannel();
      closeOpenFanChannel();
    }
  });

  it("prunes expired and malformed chatterly:group-tab: keys on readAllLiveGroupTabs", () => {
    const staleAt = Date.now() - GROUP_HEARTBEAT_TTL_MS - 10_000;
    window.localStorage.setItem(
      `${GROUP_TAB_KEY_PREFIX}dead-1`,
      JSON.stringify({ tabId: "dead-1", createdAt: staleAt, heartbeat: staleAt, slots: [] }),
    );
    window.localStorage.setItem(`${GROUP_TAB_KEY_PREFIX}corrupt`, "{bad-json");
    writeGroupTabRegistry("live-1", Date.now(), [{ accountId: "a1", fanId: 1 }]);

    const live = readAllLiveGroupTabs();
    expect(live.map((t) => t.tabId)).toEqual(["live-1"]);
    expect(window.localStorage.getItem(`${GROUP_TAB_KEY_PREFIX}dead-1`)).toBeNull();
    expect(window.localStorage.getItem(`${GROUP_TAB_KEY_PREFIX}corrupt`)).toBeNull();
    expect(countPrefix(GROUP_TAB_KEY_PREFIX)).toBe(1);
  });

  it("trimStoragePrefix keeps the newest key and respects unrelated keys", () => {
    flushOpenFanDiscovery();
    window.localStorage.setItem("other:key", "stay");
    for (let i = 1; i <= 10; i++) {
      const k = `test:pref:${i}`;
      window.localStorage.setItem(k, String(i));
      trimStoragePrefix("test:pref:", k, 5);
    }
    expect(countPrefix("test:pref:")).toBe(5);
    expect(window.localStorage.getItem("test:pref:1")).toBeNull();
    expect(window.localStorage.getItem("test:pref:10")).toBe("10");
    expect(window.localStorage.getItem("other:key")).toBe("stay");
  });

  it("registerOpenFan protects the locally open fan synchronously", () => {
    flushOpenFanDiscovery();
    const pref = "test:local:";
    for (let i = 1; i <= 4; i++) {
      const k = `${pref}a1:${i}`;
      window.localStorage.setItem(k, String(i));
      touchStorageKey(pref, k, 4);
    }
    const release = registerOpenFan("a1", 1);
    try {
      window.localStorage.setItem(`${pref}a1:5`, "5");
      trimStoragePrefix(pref, `${pref}a1:5`, 4);
      expect(window.localStorage.getItem(`${pref}a1:1`)).toBe("1");
      expect(window.localStorage.getItem(`${pref}a1:2`)).toBeNull();
    } finally {
      release();
    }
  });
});
