import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";

const { gallery, history } = vi.hoisted(() => ({ gallery: { list: [] as unknown[] }, history: { currency: null as string | null } }));
vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({
    data: { pages: [{ list: gallery.list }] }, isLoading: false, isFetching: false, isError: false, error: null,
    hasNextPage: false, isFetchingNextPage: false, fetchNextPage: vi.fn(), refetch: vi.fn(),
  }),
}));
vi.mock("@/hooks/useAccounts", async (orig) => ({
  ...(await orig<object>()),
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", async (orig) => ({
  ...(await orig<object>()),
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: null, notes: null, lifetime_spend_cents: 1250 }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({ ...(await orig<object>()), useScope: () => ({ accountId: "acct-1" }) }));
vi.mock("@/hooks/useMassExclude", () => ({ useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }) }));
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: undefined }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({ useFanPpvHistory: () => ({ data: { items: [], summary: { total_cents: 1250 }, currency: history.currency }, isLoading: false }) }));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));

import { EntryList, ScriptRow } from "@/components/growth/ScriptsParts";
import MessageRow from "@/components/messages/MessageRow";
import MessageRowGeneric from "@/components/messages/MessageRowGeneric";
import TipRow from "@/components/messages/TipRow";
import { Row as MoneyRow } from "@/components/MoneyRailRow";
import { dmArrival, mirrorNotification, purchaseArrival } from "@/components/toastStore";
import { mergeMoneyRows } from "@/components/useMoneyRailFeed";
import { ofUserFullKey } from "@/hooks/useOFUser";
import { CHATTER_ACCOUNTS_PATH } from "@/lib/bootPaths";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { clearNotifHistory, readNotifHistory } from "@/lib/notifSettings";
import { PLATFORMS, resetPlatformForTests, UNKNOWN_PLATFORM } from "@/lib/platform";
import type { FanSentScript, SavedReply } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { BubbleActions } from "./BubbleActions";
import { ChatGallery } from "./ChatGallery";
import { ComposerPpvSection } from "./ComposerPpvSection";
import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanDrawer } from "./FanDrawer";
import { INSIGHTS_BLOCKS } from "./insightsLayout";
import { Bubble } from "./MessageBubble";
import { fromLocal } from "./pickedTemplate";
import { ScheduledForChat } from "./ScheduledForChat";
import { ManageScripts } from "./ScriptsPopover";
import { ScriptHoverPreview } from "./ScriptsPopoverPreview";
import { sentBadge } from "./scriptsPopoverState";
import { TemplatePicker } from "./TemplatePicker";

const ACCT = "acct-1";
const FAN = 7;
const WHEN = "2026-12-01T10:00:00Z";
const noop = () => {};
const fan = { username: "fan7", display_name: null, avatar_url: null };
const media = [{ id: 9, type: "photo", canView: true, files: { thumb: { url: "https://cdn.test/t.jpg" }, full: { url: "https://cdn.test/f.jpg" } } }];

const paidRow = (over: object) => ({
  account_id: ACCT, fan_id: FAN, message_id: 1, fan, body: "x", media_count: 0, price_cents: 1250, is_paid: false,
  sent_at: WHEN, purchased_at: null, sent_by_employee_id: null, employee_name: null, ...over,
}) as never;
const script = {
  id: 1, account_id: ACCT, title: "Pitch", text: "hello", price: 12.5, locked_text: false, media: [], script_id: null, script_step: null,
} as unknown as SavedReply;
const sentScript = {
  id: 1, script_id: null, script_step: null, title: null, last_sent_at: WHEN, sends: 1, price_cents: 1250,
  bought: true, bought_cents: null, match: "link",
} as FanSentScript;

const composer = (
  <ComposerPpvSection
    price="12.5" onPrice={noop} lockText={false} onLockText={noop} scheduleOn={false} at="" onAt={noop} onClear={noop}
    attached={media as never} previews={0} paid={12.5} onStepPreviews={noop}
    view={{ previews: 0, paid: 12.5, priceLabel: "$12.50", showDivider: false }}
    uploads={{ chips: [], retry: noop, remove: noop } as never} accountId={ACCT}
    reorder={{ draggingIndex: null, dragOverIndex: null, onDragStart: noop, onDragOver: noop, onDrop: noop, onDragEnd: noop, onKeyboardMove: noop }}
    onRemove={noop} gifs={[]} onRemoveGif={noop}
  />
);
const bubble = (row: object) => (
  <Bubble
    msg={{ id: 1, text: "x", createdAt: WHEN, price: 12.5, media, ...row } as never} replyTo={null} isOutgoing isOptimisticOutgoing={false}
    accountId={ACCT} fanId={FAN} ownerUserId={1} onRetry={noop} eagerMediaIds={new Set()} target="en" hideOriginal={false}
    fanLanguage={null} threadTranslate={false} translateAllowed={false} runFirst runLast avatarUrl={null} fanOnline={false}
    mediaView={{ blurCls: "", compactMedia: false, fanVaultReady: true }}
  />
);

interface Site {
  name: string;
  ui: (row: object) => ReactElement;
  usd: string[];
  open?: () => Promise<void> | void;
  carriesRow?: boolean;
}

const SITES: Site[] = [
  { name: "price field and draft tag", ui: () => composer, usd: ["Fan pays $12.50 to read", "$12.50"] },
  {
    name: "template", ui: () => <TemplatePicker accountId={ACCT} onPick={noop} />, usd: ["🔒 $12.50"],
    open: async () => { fireEvent.click(screen.getByTitle("Insert saved template")); await screen.findByText("Pitch"); },
  },
  {
    name: "script preview",
    ui: () => (
      <ScriptHoverPreview
        preview={{ row: { pick: fromLocal(script), reply: script, sequence: null }, anchor: { top: 0, left: 0, right: 0, bottom: 0 } as never }}
        accountId={ACCT} fanSent={sentScript} now={Date.parse(WHEN)} previewRef={{ current: null }} onKeepOpen={noop} onLeave={noop} onOpenMedia={noop}
      />
    ),
    usd: ["Bought $12.50", "$12.50"],
  },
  {
    name: "locked message", ui: bubble, usd: ["$12.50 · not paid", "$12.50 · not unlocked"], carriesRow: true,
    open: () => {
      fireEvent.click(screen.getByRole("button", { name: "More message actions" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Details" }));
    },
  },
  {
    name: "scheduled message", usd: ["🔒 $12.50"], carriesRow: true,
    ui: (row) => {
      routeRelay("/api/of/v2/schedules?", () => ({
        list: [{ type: "chat", publishDateTime: WHEN, entity: { id: 77, text: "x", price: 12.5, userIds: [FAN], ...row } }],
      }));
      return <ScheduledForChat accountId={ACCT} fanId={FAN} />;
    },
    open: async () => { fireEvent.click(await screen.findByRole("button", { name: /Scheduled\s*1/ })); },
  },
  {
    name: "chat gallery",
    ui: (row) => {
      gallery.list = [{ id: 1, price: 12.5, createdAt: WHEN, media, ...row }];
      return <ChatGallery accountId={ACCT} fanId={FAN} onClose={noop} />;
    },
    usd: ["$12.50"], carriesRow: true,
  },
  {
    name: "scripts page card", usd: ["$12.50"],
    ui: () => (
      <ScriptRow
        r={script} stats={{ sends: 0, paidSends: 0, buys: 0, revenueCents: 0 }} accountId={ACCT} expanded checked={false} busy={false} lock={null}
        onToggle={noop} onEdit={noop} onShare={noop} onDelete={noop}
      />
    ),
  },
  {
    name: "scripts popover card", usd: ["$12.50"],
    ui: () => <ManageScripts items={[{ pick: fromLocal(script), reply: script }]} metas={new Map()} phone={false} accountId={ACCT} loading={false} error={null} onClose={noop} />,
  },
  {
    name: "script group revenue", usd: ["$12.50"],
    ui: () => (
      <EntryList kind="tag" selected={null} onSelect={noop} statsRow accountId={ACCT}
        items={[{ id: "a", name: "VIP", count: 1, stats: { count: 1, convPct: 50, revenueCents: 1250 } }]} />
    ),
  },
  { name: "PPV row", ui: (row) => <MessageRow row={paidRow(row)} />, usd: ["$12.50"], carriesRow: true },
  { name: "message row", ui: (row) => <MessageRowGeneric row={paidRow(row)} />, usd: ["$12.50"], carriesRow: true },
  {
    name: "mass row", ui: (row) => <MessageRowGeneric row={paidRow({ is_mass_summary: true, purchased_count: 2, earnings_cents: 2500, ...row })} />,
    usd: ["$12.50", "2 bought · $25"], carriesRow: true,
  },
  {
    name: "tip row",
    ui: (row) => <TipRow row={{ transaction_id: 1, account_id: ACCT, fan_id: FAN, fan, amount_cents: 1250, occurred_at: WHEN, tip_note: null, attribution_source: null, ...row } as never} />,
    usd: ["$12.50"], carriesRow: true,
  },
  {
    name: "money rail",
    ui: () => <MoneyRow m={{ n: { id: 1, text: "Fan sent you $12.50", createdAt: WHEN, user: { id: FAN, name: "Fan" } }, accountId: ACCT, typeKey: "tip", ts: 0 } as never} accountLabel={null} reply={null} />,
    usd: ["$12.50", "Fan sent you $12.50"],
  },
];

function renderOn(platform: string, ui: ReactElement, client = makeTestQueryClient()) {
  const roster = [{ account_id: ACCT, platform }];
  routeRelay(CHATTER_ACCOUNTS_PATH, () => roster);
  client.setQueryData(chatterAccountsQuery.queryKey, roster as never);
  renderWithProviders(ui, client);
}

async function shown(site: Site, platform: string, row: object = {}): Promise<string[]> {
  renderOn(platform, site.ui(row));
  await site.open?.();
  await waitFor(() => expect(document.body.textContent).toContain("12.50"));
  const titles = [...document.body.querySelectorAll("[title]")].map((el) => el.getAttribute("title")!);
  return [document.body.textContent!, ...titles];
}

beforeEach(() => {
  resetComposerHarness();
  resetPlatformForTests();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  localStorage.setItem("chatterly:fan-insights-blocks:v3", JSON.stringify({ order: [], hidden: [], seen: INSIGHTS_BLOCKS }));
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: [script] }));
});
afterEach(() => { cleanup(); resetPlatformForTests(); });

const OWN_CURRENCY = ["privacy", UNKNOWN_PLATFORM];
const USD = PLATFORMS.map((p) => p.key as string).filter((k) => !OWN_CURRENCY.includes(k));

describe.each(SITES)("$name", (site) => {
  it.each(USD)("%s keeps its dollar text", async (platform) => {
    const text = await shown(site, platform);
    for (const want of site.usd) expect(text.some((t) => t.includes(want)), `${want} in ${text}`).toBe(true);
  });

  it.each(OWN_CURRENCY)("%s shows the amount without a dollar sign", async (platform) => {
    const text = await shown(site, platform);
    for (const want of site.usd) expect(text.some((t) => t.includes(want.replace("$", ""))), `${want} in ${text}`).toBe(true);
    expect(text.filter((t) => t.includes("$"))).toEqual([]);
  });

  it.runIf(site.carriesRow)("a privacy row that carries EUR shows the euro sign", async () => {
    const text = await shown(site, "privacy", { currency: "EUR" });
    expect(text.some((t) => t.includes("€12.50")), String(text)).toBe(true);
    expect(text.filter((t) => t.includes("$"))).toEqual([]);
  });
});

describe("fan drawer spend", () => {
  it.each([
    ...USD.map((p) => [p, "USD", "$12.50"] as const),
    ["privacy", "EUR", "€12.50"], ["privacy", null, "—"], [UNKNOWN_PLATFORM, null, "—"],
  ] as const)("%s with history currency %s reads %s", async (platform, currency, want) => {
    history.currency = currency;
    const profile = { id: FAN, subscribedOnData: { price: 9.5 } };
    routeRelay(`/api/of/v2/users/${FAN}`, () => profile);
    const client = makeTestQueryClient();
    client.setQueryData(ofUserFullKey(ACCT, FAN), profile);
    renderOn(platform, <FanDrawer open onClose={noop} accountId={ACCT} fanId={FAN} chat={{ withUser: { id: FAN, name: "Fan", username: "fan7", avatar: null } } as never} />, client);
    const block = await screen.findByRole("region", { name: "Spending behavior" });
    expect(block.textContent).toContain(`Total spend${want}`);
    expect(await screen.findByText(`${want.startsWith("$") ? "$" : ""}9.50/month`)).toBeTruthy();
    if (!want.startsWith("$")) expect(document.body.textContent).not.toContain("$");
  });
});

describe("texts built outside a component", () => {
  const tip = { accountId: ACCT, fanId: FAN, fromId: FAN, msg: { id: 1, isTip: true, tipAmount: 12.5 } };
  const sale = { notif_id: "1", fan_id: FAN, amount_cents: 1250 };

  it.each(USD)("%s keeps its dollar text", (platform) => {
    expect(sentBadge(sentScript, 0, platform as never).text).toBe("Bought $12.50");
    expect(dmArrival(tip, platform as never).text).toBe("Tipped you $12.50");
    expect(purchaseArrival(ACCT, sale, platform as never).text).toBe("Unlocked your PPV — $12.50");
  });

  it.each(OWN_CURRENCY)("%s shows the amount without a dollar sign, or in the event's own currency", (platform) => {
    expect(sentBadge(sentScript, 0, platform as never).text).toBe("Bought 12.50");
    expect(dmArrival(tip, platform as never).text).toBe("Tipped you 12.50");
    expect(dmArrival({ ...tip, msg: { ...tip.msg, currency: "EUR" } } as never, platform as never).text).toBe("Tipped you €12.50");
    expect(purchaseArrival(ACCT, sale, platform as never).text).toBe("Unlocked your PPV — 12.50");
  });
});

describe("a live event in the money rail", () => {
  const tip = (currency?: string) => ({ accountId: ACCT, fanId: FAN, fromId: FAN, msg: { id: 1, isTip: true, tipAmount: 12.5, currency } });
  const sale = () => ({ notif_id: "1", fan_id: FAN, amount_cents: 1250 });

  it.each([
    ...USD.map((p) => [p, undefined, "$12.50"] as const),
    ...OWN_CURRENCY.map((p) => [p, undefined, "12.50"] as const), ["privacy", "EUR", "€12.50"],
  ] as const)("%s with currency %s shows %s for a tip and a sale", (platform, currency, want) => {
    const sales = currency ? [] : [purchaseArrival(ACCT, sale(), platform as never)];
    for (const arrival of [dmArrival(tip(currency), platform as never), ...sales]) {
      clearNotifHistory();
      mirrorNotification(arrival);
      const [row] = mergeMoneyRows([], readNotifHistory(), [ACCT]);
      renderOn(platform, <MoneyRow m={row} accountLabel={null} reply={null} />);
      expect(screen.getByText(want)).toBeTruthy();
      expect(document.body.querySelector(`[title$="${want}"]`)).toBeTruthy();
      cleanup();
    }
  });
});

describe("a tip without words", () => {
  const tip = { text: "", isTip: true, price: undefined, media: [] };

  it.each([[1, "💰 Tip $1"], [12.5, "💰 Tip $12.50"], [undefined, "💰 Tip"]] as const)("of %s says %s", (tipAmount, want) => {
    renderOn("loyalfans", bubble({ ...tip, tipAmount }));
    expect(screen.getByText(want)).toBeTruthy();
  });

  it("with words shows only the words", () => {
    renderOn("loyalfans", bubble({ ...tip, text: "for you", tipAmount: 1 }));
    expect(screen.queryByText(/💰 Tip/)).toBeNull();
  });
});

describe("unsend title", () => {
  it.each(PLATFORMS.map((p) => p.key as string).concat(UNKNOWN_PLATFORM))("%s names OF's window only where it applies", (platform) => {
    renderOn(platform, (
      <BubbleActions
        platform={platform as never} msg={{ id: 1, text: "x", createdAt: WHEN, fromUser: { id: 1 } } as never} side="right"
        canPin={false} canReply={false} canLike={false} canUnsend onUnsend={noop} translation={{ kind: "off" }} translateTo="en"
      />
    ));
    fireEvent.click(screen.getByRole("button", { name: "More message actions" }));
    expect(screen.getByRole("menuitem", { name: "Unsend" }).title)
      .toBe(platform === "onlyfans" ? "Unsend (within OF's 24h window)" : "Unsend");
  });
});
