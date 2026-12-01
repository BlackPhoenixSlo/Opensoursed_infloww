import { expect, it, vi } from "vitest";

import { wipeIdentityStorage } from "@/contexts/UserContext";
import { inboxGroupStorageKey } from "@/lib/inboxGroupPicks";

vi.mock("@/lib/rqPersister", () => ({ clearPersistedCache: vi.fn(async () => {}) }));

it("keeps resolved employees' inbox picks through sign-out and clears the anonymous fallback", async () => {
  const storage = window.localStorage;
  storage.setItem(inboxGroupStorageKey("employee-a"), '{"creator-a":2}');
  storage.setItem(inboxGroupStorageKey("employee-b"), '{"creator-a":1}');
  storage.setItem(inboxGroupStorageKey("anon"), '{"creator-a":3}');

  await wipeIdentityStorage();

  expect(storage.getItem(inboxGroupStorageKey("employee-a"))).toBe('{"creator-a":2}');
  expect(storage.getItem(inboxGroupStorageKey("employee-b"))).toBe('{"creator-a":1}');
  expect(storage.getItem(inboxGroupStorageKey("anon"))).toBeNull();
});
