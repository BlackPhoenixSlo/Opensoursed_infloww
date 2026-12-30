import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  clearChatDrafts,
  chatRichCount,
  DRAFT_RAM_MAX,
  readChatDraft,
  readChatRich,
  writeChatDraft,
  writeChatRich,
} from "@/lib/chatDrafts";
import { ERROR_RECENT_MAX, recentErrorCount, reportError, resetRecentErrors } from "@/lib/errorReporter";
import { runIdentityResets } from "@/lib/identityReset";
import { OP_SEEN_MAX, perfLog, perfOpId, perfOpSeenCount } from "@/lib/perfLog";
import { relay } from "@/lib/relay";
import { MISSED_USERNAME_MAX, missedUsernameCount, resolveUsernameId } from "@/components/toastStore";
import { liveHeadFetched, prefetchChatMessages, THREAD_HEADS_MAX, threadHeadCount } from "@/hooks/useChatMessages";
import { EPISODE_CHATS_MAX, episodeChatCount, episodeSendAccepted } from "@/hooks/useUpdateEpisode";
import { COOLDOWN_MS, GAVE_UP_ACCOUNTS_MAX, GAVE_UP_IDS_MAX, thumbCooldown, thumbGiveUp } from "@/hooks/useThumbAutoRefresh";

afterEach(() => {
  clearChatDrafts();
  resetRecentErrors();
  runIdentityResets();
  vi.restoreAllMocks();
});

describe("NH4 module-level Map/Set bounds", () => {
  it("caps perfLog firstSeenByOp/lastSeenByOp at OP_SEEN_MAX", () => {
    for (let i = 0; i < OP_SEEN_MAX + 80; i++) {
      perfLog(perfOpId("nh4"), "chat.open", "requested");
    }
    expect(perfOpSeenCount()).toBe(OP_SEEN_MAX);
  });

  it("preserves all unsent chatDrafts, deletes riches on clear, and evicts only orphaned riches past DRAFT_RAM_MAX", () => {
    for (let i = 1; i <= DRAFT_RAM_MAX + 40; i++) {
      writeChatDraft("a1", i, `draft-${i}`);
      writeChatRich("a1", i, { html: `<b>${i}</b>`, plain: `draft-${i}` });
    }
    expect(readChatDraft("a1", 1)).toBe("draft-1");
    expect(readChatDraft("a1", 2)).toBe("draft-2");
    expect(readChatRich("a1", 2)?.html).toBe("<b>2</b>");

    const withDrafts = chatRichCount();
    writeChatDraft("a1", 99999, "temp");
    writeChatRich("a1", 99999, { html: "<i>temp</i>", plain: "temp" });
    expect(chatRichCount()).toBe(withDrafts + 1);
    writeChatDraft("a1", 99999, "");
    expect(chatRichCount()).toBe(withDrafts);
    writeChatDraft("a1", 99999, "temp");
    expect(readChatRich("a1", 99999)).toBeNull();

    clearChatDrafts();
    for (let i = 1; i <= DRAFT_RAM_MAX + 30; i++) {
      writeChatRich("a1", i, { html: `<i>orphan-${i}</i>`, plain: `orphan-${i}` });
    }
    expect(chatRichCount()).toBe(DRAFT_RAM_MAX);
  });

  it("caps errorReporter _recent at ERROR_RECENT_MAX", () => {
    vi.spyOn(relay, "post").mockResolvedValue({});
    for (let i = 0; i < ERROR_RECENT_MAX + 40; i++) {
      reportError(new Error(`boom-${i}`), "test");
    }
    expect(recentErrorCount()).toBeLessThanOrEqual(ERROR_RECENT_MAX);
  });

  it("caps toastStore missedAt at MISSED_USERNAME_MAX and clears on identity reset", async () => {
    vi.spyOn(relay, "get").mockRejectedValue(new Error("404"));
    const qc = new QueryClient();
    for (let i = 0; i < MISSED_USERNAME_MAX + 30; i++) {
      await resolveUsernameId("a1", `ghost_${i}`, qc);
    }
    expect(missedUsernameCount()).toBeLessThanOrEqual(MISSED_USERNAME_MAX);
    runIdentityResets();
    expect(missedUsernameCount()).toBe(0);
    qc.clear();
  });

  it("caps useChatMessages heads at THREAD_HEADS_MAX and clears on identity reset", async () => {
    vi.spyOn(relay, "get").mockResolvedValue({ list: [{ id: 1, text: "hi" }], hasMore: false });
    const qc = new QueryClient();
    for (let i = 0; i < THREAD_HEADS_MAX + 25; i++) {
      await prefetchChatMessages(qc, "a1", i + 1);
    }
    expect(liveHeadFetched("a1", 1)).toBe(false);
    expect(liveHeadFetched("a1", THREAD_HEADS_MAX + 25)).toBe(true);
    expect(threadHeadCount()).toBe(THREAD_HEADS_MAX);
    runIdentityResets();
    expect(liveHeadFetched("a1", THREAD_HEADS_MAX + 25)).toBe(false);
    expect(threadHeadCount()).toBe(0);
    qc.clear();
  });

  it("NH42: caps the update episode's chats at EPISODE_CHATS_MAX", () => {
    for (let i = 1; i <= EPISODE_CHATS_MAX + 60; i++) episodeSendAccepted({ text: "hi" }, 0, "a1", i);
    expect(episodeChatCount()).toBe(EPISODE_CHATS_MAX);
    runIdentityResets();
    expect(episodeChatCount()).toBe(0);
  });

  it("caps thumbGiveUp accounts and per-account ids and clears on identity reset", () => {
    for (let i = 0; i < GAVE_UP_IDS_MAX + 40; i++) {
      thumbGiveUp.add("a0", `m-${i}`);
    }
    expect(thumbGiveUp.has("a0", "m-0")).toBe(false);
    expect(thumbGiveUp.has("a0", `m-${GAVE_UP_IDS_MAX + 39}`)).toBe(true);
    expect(thumbGiveUp.size("a0")).toBe(GAVE_UP_IDS_MAX);

    for (let a = 0; a < GAVE_UP_ACCOUNTS_MAX + 15; a++) {
      thumbGiveUp.add(`acct-${a}`, "m-1");
    }
    expect(thumbGiveUp.has("acct-0", "m-1")).toBe(false);
    expect(thumbGiveUp.size()).toBe(GAVE_UP_ACCOUNTS_MAX);

    runIdentityResets();
    expect(thumbGiveUp.has(`acct-${GAVE_UP_ACCOUNTS_MAX + 14}`, "m-1")).toBe(false);
    expect(thumbGiveUp.size()).toBe(0);
  });

  it("thumbCooldown never evicts active cooldowns early, but prunes expired accounts past COOLDOWN_MS", () => {
    const t0 = 1_000_000;
    for (let a = 0; a < GAVE_UP_ACCOUNTS_MAX + 10; a++) {
      expect(thumbCooldown.claim(`cool-${a}`, t0)).toBe(true);
    }
    expect(thumbCooldown.claim("cool-0", t0 + COOLDOWN_MS - 1)).toBe(false);
    expect(thumbCooldown.size()).toBe(GAVE_UP_ACCOUNTS_MAX + 10);

    expect(thumbCooldown.claim("cool-new", t0 + COOLDOWN_MS)).toBe(true);
    expect(thumbCooldown.size()).toBeLessThanOrEqual(GAVE_UP_ACCOUNTS_MAX);
  });
});
