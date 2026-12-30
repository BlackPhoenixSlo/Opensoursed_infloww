import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";
import { dropFakeLocks, fakeLocks } from "@/test-support/fakeLocks";
import type { OFChatItem } from "@/lib/relay";
import {
  GROUP_CHANNEL_NAME, GROUP_HEARTBEAT_MS, GROUP_REPLACE_EVENT, GROUP_TAB_KEY_PREFIX, LOCKED_HEARTBEAT, type GroupChannelMessage,
} from "@/lib/groupChannel";

const renders = vi.hoisted(() => ({ fanList: 0, pane: 0, desktop: true }));
vi.mock("@/components/chat/FanList", () => ({
  FanList: () => { renders.fanList += 1; return <div data-testid="fan-list" />; },
}));
vi.mock("@/components/group/GroupPane", () => ({
  GroupPane: ({ fanId }: { fanId: number | string }) => {
    renders.pane += 1;
    return <div data-testid="pane" data-fan={`${typeof fanId}:${fanId}`} />;
  },
}));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => renders.desktop }));

import { copyPlatformName, type Platform } from "@/lib/platform";
import GroupChatPage from "./page";

const ACCOUNT = "100000001";
const FAN = 200000001;
const mountedTabId = () => sessionStorage.getItem("chatterly:group-tab-id") ?? "";
const row = (fanId: number, fromId: number, id: number) => ({
  withUser: { id: fanId, name: `Fan ${fanId}`, username: `fan${fanId}` },
  lastMessage: { id, text: "hi", fromUser: { id: fromId }, createdAt: new Date().toISOString() },
  __accountId: ACCOUNT,
}) as OFChatItem;

beforeEach(() => {
  renders.fanList = 0; renders.pane = 0; renders.desktop = true;
  sessionStorage.clear();
  window.history.replaceState(null, "", `/group?add=${ACCOUNT}:${FAN}`);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); dropFakeLocks(); localStorage.clear(); });

describe("/group", () => {
  it.each([true, false])("mounts one Fan List and one pane (desktop=%s)", async (desktop) => {
    renders.desktop = desktop;
    renderWithProviders(<GroupChatPage />);
    await screen.findAllByTestId("pane");
    expect(screen.getAllByTestId("fan-list")).toHaveLength(1);
    expect(screen.getAllByTestId("pane")).toHaveLength(1);
  });

  it("desktop: the Fan List column does not clip, so its gear menu can open over the panes", async () => {
    renderWithProviders(<GroupChatPage />);
    await screen.findAllByTestId("pane");
    for (let el = screen.getByTestId("fan-list").parentElement; el && el !== document.body; el = el.parentElement) {
      if (el.className.includes("lg:grid")) break;
      expect(el.className).not.toMatch(/overflow-(hidden|auto|clip)/);
    }
  });

  it("phone drawer stays open through an outside tap's pointerdown and closes once its click lands; Escape closes at once", async () => {
    renders.desktop = false;
    renderWithProviders(<GroupChatPage />);
    const pane = await screen.findByTestId("pane");
    const drawer = screen.getByText("Group chat").closest("details")!;
    const toggle = async (open: boolean) => {
      await act(async () => {
        drawer.open = open;
        drawer.dispatchEvent(new Event("toggle"));
      });
    };
    await toggle(true);

    fireEvent.pointerDown(pane);
    fireEvent.mouseDown(pane);
    expect(drawer.open).toBe(true);
    fireEvent.click(pane);
    expect(drawer.open).toBe(false);

    await toggle(true);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(drawer.open).toBe(false);
  });

  it("phone drawer: Escape drops a pending outside close, which registers once and never fires on a click inside the drawer", async () => {
    renders.desktop = false;
    renderWithProviders(<GroupChatPage />);
    const pane = await screen.findByTestId("pane");
    const drawer = screen.getByText("Group chat").closest("details")!;
    const toggle = async (open: boolean) => {
      await act(async () => {
        drawer.open = open;
        drawer.dispatchEvent(new Event("toggle"));
      });
    };
    await toggle(true);
    fireEvent.pointerDown(pane);
    fireEvent.mouseDown(pane);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(drawer.open).toBe(false);

    await toggle(true);
    fireEvent.click(pane);
    expect(drawer.open).toBe(true);

    fireEvent.pointerDown(pane);
    fireEvent.click(screen.getByTestId("fan-list"));
    expect(drawer.open).toBe(true);
  });

  it("re-renders on a chats write only when the unresponded count changes", async () => {
    const { queryClient: qc } = renderWithProviders(<GroupChatPage />);
    await screen.findByTestId("pane");
    const write = async (rows: OFChatItem[]) => {
      await act(async () => {
        qc.setQueryData(["chats", "all", "recent"], { pages: [{ rows }], pageParams: [0] });
        await Promise.resolve();
      });
    };
    await write([row(FAN, FAN, 1)]);
    expect(document.title).toBe("(1) Group chat · Inflowwww");
    const after = renders.fanList;
    const pane = renders.pane;
    for (let i = 0; i < 50; i++) await write([row(300000000 + i, 300000000 + i, 10 + i), row(FAN, FAN, 1)]);
    expect(renders.fanList).toBe(after);
    expect(renders.pane).toBe(pane);
    await write([row(FAN, Number(ACCOUNT), 99)]);
    expect(document.title).toBe("Group chat · Inflowwww");
  });

  it("acks every add truthfully, including ones that queue behind another", async () => {
    const seeded = [1, 2, 3, 4, 5, 6].map((i) => `${ACCOUNT}:${200000000 + i}`).join(",");
    window.history.replaceState(null, "", `/group?slots=${seeded}`);
    renderWithProviders(<GroupChatPage />);
    await waitFor(() => expect(screen.getAllByTestId("pane")).toHaveLength(6));
    const tabId = mountedTabId();
    await waitFor(() => expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + tabId)).not.toBeNull());

    vi.spyOn(window, "focus").mockImplementation(() => {});
    const sender = new BroadcastChannel(GROUP_CHANNEL_NAME);
    const acks = new Map<string, boolean>();
    sender.onmessage = (e: MessageEvent<GroupChannelMessage>) => {
      if (e.data?.type === "add-ack") acks.set(e.data.reqId, e.data.ok);
    };
    const add = (reqId: string, fanId: number | string) => sender.postMessage(
      { type: "add", tabId, reqId, accountId: ACCOUNT, fanId },
    );
    try {
      add("bad", "abc");
      add("a", 300000001);
      add("b", 300000002);
      add("c", 300000003);
      add("dup", "200000001");
      await waitFor(() => expect(acks.size).toBe(5));
      expect(Object.fromEntries(acks)).toEqual({ bad: false, a: true, b: true, c: false, dup: true });
      await waitFor(() => expect(screen.getAllByTestId("pane")).toHaveLength(8));
    } finally {
      sender.close();
    }
  });

  it.each<[string, number, number]>([
    ["older tab reloaded keeps the fan", 1000, 1],
    ["younger tab reloaded yields him", 3000, 0],
  ])("%s", async (_name, ownAge, panes) => {
    sessionStorage.setItem("chatterly:group-tab-id", "me");
    sessionStorage.setItem("chatterly:group-tab-created-at", String(ownAge));
    sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
    localStorage.setItem(GROUP_TAB_KEY_PREFIX + "other", JSON.stringify(
      { tabId: "other", createdAt: 2000, heartbeat: Date.now(), slots: [{ accountId: ACCOUNT, fanId: String(FAN) }] }));
    window.history.replaceState(null, "", "/group");
    renderWithProviders(<GroupChatPage />);
    await waitFor(() => expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me")).not.toBeNull());
    expect(screen.queryAllByTestId("pane")).toHaveLength(panes);
    expect(JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "{}").createdAt).toBe(ownAge);
  });

  it.each<[string, number, number]>([
    ["stale older tab reloaded yields to the younger holder", 60_000, 0],
    ["quick older tab reload keeps the fan", 1000, 1],
  ])("%s", async (_name, sinceBeat, panes) => {
    sessionStorage.setItem("chatterly:group-tab-id", "me");
    sessionStorage.setItem("chatterly:group-tab-created-at", "1000");
    sessionStorage.setItem("chatterly:group-tab-last-beat", String(Date.now() - sinceBeat));
    sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
    localStorage.setItem(GROUP_TAB_KEY_PREFIX + "other", JSON.stringify(
      { tabId: "other", createdAt: 2000, heartbeat: Date.now(), slots: [{ accountId: ACCOUNT, fanId: String(FAN) }] }));
    window.history.replaceState(null, "", "/group");
    renderWithProviders(<GroupChatPage />);
    await waitFor(() => expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me")).not.toBeNull());
    expect(screen.queryAllByTestId("pane")).toHaveLength(panes);
    const mine = JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "{}");
    expect(mine.slots).toHaveLength(panes);
    if (panes === 0) expect(mine.createdAt).toBeGreaterThan(2000);
    else expect(mine.createdAt).toBe(1000);
    expect(Number(sessionStorage.getItem("chatterly:group-tab-last-beat"))).toBeGreaterThan(Date.now() - 1000);
  });

  it.each<[string, number, number]>([
    ["an older tab holds him too: this (younger) tab drops him on its next beat", 1000, 0],
    ["a younger tab holds him too: this tab keeps him", 5000, 1],
  ])("%s", async (_name, otherAge, panes) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      sessionStorage.setItem("chatterly:group-tab-id", "me");
      sessionStorage.setItem("chatterly:group-tab-created-at", "3000");
      sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
      window.history.replaceState(null, "", "/group");
      renderWithProviders(<GroupChatPage />);
      await waitFor(() => expect(screen.getAllByTestId("pane")).toHaveLength(1));
      localStorage.setItem(GROUP_TAB_KEY_PREFIX + "other", JSON.stringify(
        { tabId: "other", createdAt: otherAge, heartbeat: Date.now(), slots: [{ accountId: ACCOUNT, fanId: String(FAN) }] }));
      await act(async () => { await vi.advanceTimersByTimeAsync(GROUP_HEARTBEAT_MS + 10); });
      expect(screen.queryAllByTestId("pane")).toHaveLength(panes);
      const mine = JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "{}").slots;
      expect(mine).toHaveLength(panes);
    } finally {
      vi.useRealTimers();
    }
  });

  it.each<[string, "interval" | "visibilitychange", boolean, number]>([
    ["stale older tab yields to the younger holder (interval)", "interval", true, 0],
    ["stale older tab yields to the younger holder (visibilitychange)", "visibilitychange", true, 0],
    ["stale tab keeps a fan nobody else holds", "interval", false, 1],
  ])("%s", async (_name, wake, held, panes) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      sessionStorage.setItem("chatterly:group-tab-id", "me");
      sessionStorage.setItem("chatterly:group-tab-created-at", "1000");
      sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
      window.history.replaceState(null, "", "/group");
      renderWithProviders(<GroupChatPage />);
      await waitFor(() => expect(screen.getAllByTestId("pane")).toHaveLength(1));
      vi.setSystemTime(Date.now() + 60_000);
      if (held) localStorage.setItem(GROUP_TAB_KEY_PREFIX + "other", JSON.stringify(
        { tabId: "other", createdAt: 5000, heartbeat: Date.now(), slots: [{ accountId: ACCOUNT, fanId: String(FAN) }] }));
      await act(async () => {
        if (wake === "visibilitychange") document.dispatchEvent(new Event("visibilitychange"));
        else await vi.advanceTimersByTimeAsync(GROUP_HEARTBEAT_MS + 10);
      });
      expect(screen.queryAllByTestId("pane")).toHaveLength(panes);
      const mine = JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "{}");
      expect(mine.slots).toHaveLength(panes);
      expect(mine.createdAt).toBeGreaterThan(5000);
    } finally {
      vi.useRealTimers();
    }
  });

  describe("with Web Locks", () => {
    const other = GROUP_TAB_KEY_PREFIX + "other";
    const fanRow = (createdAt: number) => JSON.stringify(
      { tabId: "other", createdAt, heartbeat: LOCKED_HEARTBEAT, slots: [{ accountId: ACCOUNT, fanId: FAN }] });
    const mine = () => JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "null") as { createdAt: number; slots: unknown[] } | null;
    const mount = async (createdAt: number) => {
      sessionStorage.setItem("chatterly:group-tab-id", "me");
      sessionStorage.setItem("chatterly:group-tab-created-at", String(createdAt));
      sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
      window.history.replaceState(null, "", "/group");
      const view = renderWithProviders(<GroupChatPage />);
      await waitFor(() => expect(mine()).not.toBeNull());
      return view;
    };
    const wake = (key: string) => act(async () => {
      window.dispatchEvent(new StorageEvent("storage", { key }));
      await new Promise((r) => setTimeout(r, 0));
    });

    it("NLW2: an idle tab writes nothing to storage", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        fakeLocks();
        await mount(1000);
        const set = vi.spyOn(Storage.prototype, "setItem");
        const get = vi.spyOn(Storage.prototype, "getItem");
        await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
        expect(set.mock.calls.filter(([k]) => k.startsWith("chatterly:group"))).toEqual([]);
        expect(get.mock.calls.filter(([k]) => k.startsWith("chatterly:group"))).toEqual([]);
      } finally {
        vi.useRealTimers();
      }
    });

    it("yields a fan to an older live tab, not to a crashed one's leftover row", async () => {
      const held = fakeLocks();
      await mount(3000);
      localStorage.setItem(other, fanRow(1000));
      await wake(other);
      expect(screen.getAllByTestId("pane")).toHaveLength(1);
      expect(localStorage.getItem(other)).toBeNull();
      held.add(other);
      localStorage.setItem(other, fanRow(1000));
      await wake(other);
      await waitFor(() => expect(screen.queryAllByTestId("pane")).toHaveLength(0));
      await waitFor(() => expect(mine()?.slots).toEqual([]));
    });

    it("a tab whose row was given up comes back young and yields its fan", async () => {
      fakeLocks([other]);
      await mount(1000);
      localStorage.setItem(other, fanRow(5000));
      await wake(other);
      expect(screen.getAllByTestId("pane")).toHaveLength(1);
      localStorage.removeItem(GROUP_TAB_KEY_PREFIX + "me");
      await wake(GROUP_TAB_KEY_PREFIX + "me");
      await waitFor(() => expect(screen.queryAllByTestId("pane")).toHaveLength(0));
      expect(mine()?.createdAt).toBeGreaterThan(5000);
    });

    it("closing drops the row and the lock; a quick reload keeps the tab's age", async () => {
      const held = fakeLocks();
      const { unmount } = await mount(1000);
      expect(held.has(GROUP_TAB_KEY_PREFIX + "me")).toBe(true);
      unmount();
      expect(mine()).toBeNull();
      await waitFor(() => expect(held.size).toBe(0));
      renderWithProviders(<GroupChatPage />);
      await waitFor(() => expect(mine()?.createdAt).toBe(1000));
    });

    const beat = () => (JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "me") ?? "{}") as { heartbeat?: number }).heartbeat;
    it.each<[string, (held: Set<string>) => void, boolean]>([
      ["still holding its lock stays locked", () => {}, true],
      ["that lost its lock goes back to the heartbeat", (held) => held.delete(GROUP_TAB_KEY_PREFIX + "me"), false],
      ["that cannot ask for its lock goes back to the heartbeat",
        () => { vi.spyOn(navigator.locks, "query").mockRejectedValue(new Error("no")); }, false],
    ])("a tab restored from bfcache %s", async (_name, lose, locked) => {
      const held = fakeLocks();
      await mount(1000);
      await waitFor(() => expect(beat()).toBe(LOCKED_HEARTBEAT));
      const beating = vi.spyOn(window, "setInterval");
      window.dispatchEvent(new Event("pagehide"));
      expect(beat()).toBeUndefined();
      lose(held);
      await act(async () => {
        window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
        await new Promise((r) => setTimeout(r, 20));
      });
      if (locked) expect(beat()).toBe(LOCKED_HEARTBEAT);
      else expect(beat()).toBeLessThanOrEqual(Date.now());
      expect(beating.mock.calls.some(([, ms]) => ms === GROUP_HEARTBEAT_MS)).toBe(!locked);
    });

    it("a restored tab whose fans change during the lock check still goes back to the heartbeat", async () => {
      const held = fakeLocks();
      await mount(1000);
      await waitFor(() => expect(beat()).toBe(LOCKED_HEARTBEAT));
      window.dispatchEvent(new Event("pagehide"));
      held.delete(GROUP_TAB_KEY_PREFIX + "me");
      const query = navigator.locks.query.bind(navigator.locks);
      let answer = () => {};
      vi.spyOn(navigator.locks, "query").mockImplementationOnce(async () => {
        await new Promise<void>((r) => { answer = r; });
        return query();
      });
      act(() => { window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true })); });
      act(() => {
        window.dispatchEvent(new CustomEvent(GROUP_REPLACE_EVENT, { detail: { slots: [{ accountId: ACCOUNT, fanId: 77 }] } }));
      });
      await act(async () => { answer(); await new Promise((r) => setTimeout(r, 20)); });
      expect(beat()).toBeLessThanOrEqual(Date.now());
    });

    const reopen = () => {
      sessionStorage.setItem("chatterly:group-tab-id", "me");
      sessionStorage.setItem("chatterly:group-tab-created-at", "1000");
      sessionStorage.setItem("chatterly:group-slots", JSON.stringify([{ accountId: ACCOUNT, fanId: FAN }]));
      window.history.replaceState(null, "", "/group");
      return renderWithProviders(<GroupChatPage />);
    };

    it("Duplicate Tab copies the tab id: the copy takes its own, yields the fan and leaves the original's row alone", async () => {
      const me = GROUP_TAB_KEY_PREFIX + "me";
      const held = fakeLocks([me]);
      const original = JSON.stringify({ tabId: "me", createdAt: 1000, heartbeat: LOCKED_HEARTBEAT, slots: [{ accountId: ACCOUNT, fanId: FAN }] });
      localStorage.setItem(me, original);
      const { unmount } = reopen();
      await waitFor(() => expect(mountedTabId()).not.toBe("me"), { timeout: 3000 });
      const copy = GROUP_TAB_KEY_PREFIX + mountedTabId();
      await waitFor(() => expect(JSON.parse(localStorage.getItem(copy) ?? "{}")).toMatchObject({ heartbeat: LOCKED_HEARTBEAT, slots: [] }));
      expect(JSON.parse(localStorage.getItem(copy) ?? "{}").createdAt).toBeGreaterThan(1000);
      expect(screen.queryAllByTestId("pane")).toHaveLength(0);
      expect(held.has(copy)).toBe(true);
      expect(localStorage.getItem(me)).toBe(original);
      unmount();
      expect(localStorage.getItem(copy)).toBeNull();
      expect(localStorage.getItem(me)).toBe(original);
    });

    it("a reload whose old page still holds the lock for a moment keeps its tab id, age and fan", async () => {
      const me = GROUP_TAB_KEY_PREFIX + "me";
      const held = fakeLocks([me]);
      setTimeout(() => held.delete(me), 100);
      reopen();
      await waitFor(() => expect(mine()?.createdAt).toBe(1000));
      expect(mountedTabId()).toBe("me");
      expect(screen.getAllByTestId("pane")).toHaveLength(1);
      expect(held.has(me)).toBe(true);
    });
  });

  it("a freshly opened tab does not inherit a copied tab id", async () => {
    sessionStorage.setItem("chatterly:group-tab-id", "opener");
    sessionStorage.setItem("chatterly:group-tab-created-at", "1000");
    renderWithProviders(<GroupChatPage />);
    await screen.findByTestId("pane");
    const id = mountedTabId();
    expect(id).not.toBe("opener");
    await waitFor(() => expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + id)).not.toBeNull());
    expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + "opener")).toBeNull();
    expect(JSON.parse(localStorage.getItem(GROUP_TAB_KEY_PREFIX + id) ?? "{}").createdAt).toBeGreaterThan(1000);
  });

  it("acks a slotless replace ok:false and ignores garbage", async () => {
    renderWithProviders(<GroupChatPage />);
    await screen.findByTestId("pane");
    const tabId = mountedTabId();
    await waitFor(() => expect(localStorage.getItem(GROUP_TAB_KEY_PREFIX + tabId)).not.toBeNull());
    vi.spyOn(window, "focus").mockImplementation(() => {});
    const sender = new BroadcastChannel(GROUP_CHANNEL_NAME);
    const acks = new Map<string, boolean>();
    sender.onmessage = (e: MessageEvent<GroupChannelMessage>) => {
      if (e.data?.type === "add-ack") acks.set(e.data.reqId, e.data.ok);
    };
    try {
      for (const junk of [null, "add", 7, { type: "add" }, { type: "add", tabId, reqId: 5 }]) {
        sender.postMessage(junk);
      }
      sender.postMessage({ type: "replace", tabId, reqId: "rep" });
      sender.postMessage({ type: "add", tabId, reqId: "bad", accountId: ACCOUNT, fanId: { n: 1 } });
      sender.postMessage({ type: "add", tabId, reqId: "ok", accountId: ACCOUNT, fanId: "900234567890123456" });
      await waitFor(() => expect(acks.size).toBe(3));
      expect(Object.fromEntries(acks)).toEqual({ rep: false, bad: false, ok: true });
      await waitFor(() => expect(screen.getAllByTestId("pane").map((p) => p.dataset.fan))
        .toEqual([`number:${FAN}`, "string:900234567890123456"]));
    } finally {
      sender.close();
    }
  });

  it("restores a string (Fansly) fan id on reload", async () => {
    const snow = "900234567890123456";
    sessionStorage.setItem("chatterly:group-slots", JSON.stringify([
      { accountId: ACCOUNT, fanId: FAN }, { accountId: ACCOUNT, fanId: snow }, { accountId: ACCOUNT, fanId: "abc" },
    ]));
    window.history.replaceState(null, "", "/group");
    renderWithProviders(<GroupChatPage />);
    await waitFor(() => expect(screen.getAllByTestId("pane")).toHaveLength(2));
    expect(screen.getAllByTestId("pane").map((p) => p.dataset.fan)).toEqual([`number:${FAN}`, `string:${snow}`]);
    expect(JSON.parse(sessionStorage.getItem("chatterly:group-slots") ?? "[]")).toEqual([
      { accountId: ACCOUNT, fanId: FAN }, { accountId: ACCOUNT, fanId: snow },
    ]);
  });
});

describe("GroupPane load error names the Creator's platform", () => {
  it.each<[Platform, string]>([
    ["onlyfans", "This conversation no longer exists on OnlyFans."],
    ["privacy", "This conversation no longer exists on privacy.com.br."],
  ])("%s", async (p, want) => {
    const { goneText } = await vi.importActual<typeof import("@/components/group/GroupPane")>("@/components/group/GroupPane");
    expect(goneText(copyPlatformName(p))).toBe(want);
  });
});
