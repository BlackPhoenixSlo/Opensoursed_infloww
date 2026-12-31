import { cleanup, render, screen } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { OFChatItem } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";
import { FanRow } from "./FanRow";
import { fanRowPreview } from "./fanRowPreview";

vi.mock("./fanRowPreview", async (importOriginal) => {
  const real = await importOriginal<typeof import("./fanRowPreview")>();
  return { ...real, fanRowPreview: vi.fn(real.fanRowPreview) };
});
const renders = vi.mocked(fanRowPreview);

const NOW = Date.parse("2026-10-13T12:00:00Z");
const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
const at = (ms: number) => new Date(NOW + ms).toISOString();

beforeEach(() => { vi.useFakeTimers({ now: NOW, toFake: ["Date"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const fan = { id: 200000001, name: "Fixture Fan One", username: "fixturefanone" };
const handlers = { onSelect: vi.fn(), schedulePrefetch: vi.fn(), cancelPrefetch: vi.fn(), prefetchNow: vi.fn(), selectedRowRef: vi.fn() };

type Facts = Partial<Parameters<typeof FanRow>[0]> & { lastMessageAt?: string; chatSeen?: string };

function rowOverTime({ lastMessageAt = at(-HOUR), chatSeen, ...facts }: Facts) {
  const chat = {
    withUser: { ...fan, avatar: null, lastSeen: chatSeen },
    lastMessage: { id: 800000001, text: "Hello there", fromUser: fan, createdAt: lastMessageAt },
    hasUnread: false, unreadMessagesCount: 0,
  } as OFChatItem;
  const client = makeTestQueryClient();
  const ui = (now: number) => (
    <QueryClientProvider client={client}>
      <FanRow
        chat={chat} accountId="100000001" profile={undefined} totalSpendCents={null} spendCurrency="USD"
        subscriptionStatus={null} expiredAt={null} lastPurchase={null} lastPpvPurchase={null}
        selected={false} oweDot={false} account={null} now={now} {...handlers} {...facts}
      />
    </QueryClientProvider>
  );
  const view = render(ui(NOW));
  renders.mockClear();
  return {
    tick(ms: number) {
      vi.setSystemTime(NOW + ms);
      view.rerender(ui(NOW + ms));
      return screen.getByRole("button", { name: /Fixture Fan One/ });
    },
  };
}

it("a minute tick renders no row whose texts stay the same", () => {
  const row = rowOverTime({ lastPurchase: at(-3 * DAY - HOUR), subscriptionStatus: "active", expiredAt: at(20 * DAY + HOUR), lastPpvPurchase: at(-2 * DAY) });
  for (let m = 1; m <= 30; m++) row.tick(m * MIN);
  expect(renders).not.toHaveBeenCalled();
});

it.each<[string, Facts, number, (row: HTMLElement) => void]>([
  ["time turns into a weekday at midnight", {}, 24 * HOUR, (r) => expect(r).toHaveTextContent(/Tue/)],
  ["weekday turns into a date after 7 days", { lastMessageAt: at(-6 * DAY) }, 2 * DAY, (r) => expect(r).toHaveTextContent(/Oct 7/)],
  ["cold badge after 72 hours", { lastMessageAt: at(-72 * HOUR) }, MIN, (r) => expect(r.querySelector('[aria-label="No message for over 72 hours"]')).not.toBeNull()],
  ["expired badge when the subscription ends", { subscriptionStatus: "active", expiredAt: at(MIN / 2) }, MIN, (r) => expect(r.querySelector('[aria-label="Subscription expired"]')).not.toBeNull()],
  ["PPV badge gone after 7 days", { lastPpvPurchase: at(-7 * DAY) }, MIN, (r) => expect(r.querySelector('[aria-label="Bought a PPV within 7 days"]')).toBeNull()],
  ["last buy in the tooltip", { lastPurchase: at(-5 * MIN) }, MIN, (r) => expect(r).toHaveAttribute("title", "last buy 6m ago")],
])("still updates: %s", (_name, facts, later, check) => {
  const row = rowOverTime(facts);
  check(row.tick(later));
  expect(renders).toHaveBeenCalledTimes(1);
});

it.each<[string, Facts]>([
  ["the chat row", { chatSeen: at(-2 * MIN) }],
  ["the profile", { profile: { ...fan, lastSeen: at(-2 * MIN) } as Facts["profile"] }],
])("the dot goes offline 5 min after lastSeen on %s", (_name, facts) => {
  const row = rowOverTime(facts);
  const dot = (ms: number) => row.tick(ms).querySelector('[aria-label="Online"], [aria-label="Offline"]')?.getAttribute("aria-label");
  expect([dot(MIN), dot(2 * MIN)]).toEqual(["Online", "Online"]);
  expect(renders).not.toHaveBeenCalled();
  expect(dot(3 * MIN)).toBe("Offline");
  expect(renders).toHaveBeenCalledTimes(1);
  expect(dot(30 * MIN)).toBe("Offline");
  expect(renders).toHaveBeenCalledTimes(1);
});

it("adds up skipped ticks: 7 skipped minutes, then the hour turns", () => {
  const row = rowOverTime({ lastPurchase: at(-2 * HOUR + 7.5 * MIN) });
  for (let m = 1; m <= 7; m++) row.tick(m * MIN);
  expect(renders).not.toHaveBeenCalled();
  expect(row.tick(8 * MIN)).toHaveAttribute("title", "last buy 2h ago");
});

it("list renders after a skipped minute format no time again (NKP2)", () => {
  const row = rowOverTime({ lastPurchase: at(-3 * DAY - HOUR) });
  row.tick(MIN);
  const formatted = vi.spyOn(Date.prototype, "toDateString");
  for (let i = 0; i < 20; i++) row.tick(MIN);
  expect(formatted).not.toHaveBeenCalled();
  row.tick(2 * MIN);
  expect(formatted).toHaveBeenCalled();
  expect(renders).not.toHaveBeenCalled();
  formatted.mockRestore();
});
