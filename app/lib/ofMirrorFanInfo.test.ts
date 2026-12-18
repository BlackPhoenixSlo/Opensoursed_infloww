import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./relay", async (orig) => ({ ...(await orig<typeof import("./relay")>()), relay: { get: vi.fn() } }));

import { relay } from "./relay";
import { bindFanInfo, descriptionParts, fanDescription, fanInfoRows, type FanInfoUser, type StatementUser } from "./ofMirrorFanInfo";

const ACTIVE: StatementUser = { id: 1, name: "Fan One", username: "fanone", isActive: true, isDeleted: false };
const DELETED: StatementUser = { id: 2, name: "Fan Two", username: "fantwo", isActive: true, isDeleted: true };
const INACTIVE: StatementUser = { id: 3, name: "Fan Three", username: "fanthree", isActive: false };
const XSS: StatementUser = { id: 4, name: "<img src=x onerror=alert(1)>", username: "evil" };

const render = (html: string | null, u: StatementUser | null) => {
  const holder = document.createElement("span");
  holder.className = "m-disabled-username";
  fanDescription(document, holder, html, u);
  return holder;
};

describe("fan link in a statements description", () => {
  it.each([
    ["active fan: blue link, the rest plain", 'Subscription from <a href="https://onlyfans.com/fanone">Fan One</a>', ACTIVE, "Subscription from Fan One", false, [["/of-manager/profile?user=fanone", "1", "Fan One"]]],
    ["deleted fan (OF's span form): grey link", "Payment for message from <span>Fan Two</span>", DELETED, "Payment for message from Fan Two", true, [["/of-manager/profile?user=fantwo", "2", "Fan Two"]]],
    ["inactive fan: grey link", "Tip from <span>Fan Three</span> on a post", INACTIVE, "Tip from Fan Three on a post", true, [["/of-manager/profile?user=fanthree", "3", "Fan Three"]]],
    ["no user: plain text", 'Subscription from <a href="https://onlyfans.com/fanone">Fan One</a>', null, "Subscription from Fan One", false, []],
    ["name only in the text: still linked", "Tip from Fan One, thanks", ACTIVE, "Tip from Fan One, thanks", false, [["/of-manager/profile?user=fanone", "1", "Fan One"]]],
    ["the fan's name nowhere: plain text", "Payout", ACTIVE, "Payout", false, []],
    ["a nameless fan: OF's own mark", "Tip from <span>Someone</span>", { id: 5, isDeleted: true }, "Tip from Someone", true, [["/of-manager/profile?user=5", "5", "Someone"]]],
    ["XSS in the name stays text", "Tip from <a href=\"https://onlyfans.com/evil\">&lt;img src=x onerror=alert(1)&gt;</a><script>alert(1)</script>", XSS, "Tip from <img src=x onerror=alert(1)>alert(1)", false, [["/of-manager/profile?user=evil", "4", "<img src=x onerror=alert(1)>"]]],
    ["XSS name with no mark stays text", "Tip from <img src=x onerror=alert(1)>", XSS, "Tip from", false, []],
  ] as const)("%s", (_, html, u, text, grey, links) => {
    const h = render(html, u);
    expect(h.textContent).toBe(text);
    expect(h.classList.contains("m-disabled-username")).toBe(grey);
    expect([...h.querySelectorAll("a")].map((a) => [a.getAttribute("href"), a.getAttribute("data-oi-fan-info"), a.textContent])).toEqual(links);
    expect(h.querySelectorAll("img, script")).toHaveLength(0);
    for (const a of h.querySelectorAll("a")) expect([a.getAttribute("target"), a.getAttribute("rel"), a.firstElementChild?.tagName]).toEqual(["_top", null, "SPAN"]);
  });

  it("splits around the fan's own mark, not another link", () => {
    expect(descriptionParts('Tip on <a href="https://onlyfans.com/1/post">post</a> from <a href="https://onlyfans.com/fanone">Fanny</a>', ACTIVE)).toEqual([
      { text: "Tip on post from " },
      { text: "Fanny", fan: true },
    ]);
    expect(descriptionParts(null, ACTIVE)).toEqual([]);
  });
});

const NOW = new Date("2026-10-17T10:00:00Z");
const TZ = "Europe/Ljubljana";
const fan = (d: Record<string, unknown> | null, extra: Partial<FanInfoUser> = {}): FanInfoUser => ({ id: 1, name: "Fan One", username: "fanone", subscribedOnData: d, ...extra });
const SUB = { price: 9.99, subscribeAt: "2026-01-05T10:00:00+00:00", renewedAt: "2026-11-05T10:00:00+00:00", expiredAt: "2026-11-05T10:00:00+00:00", duration: "10 months", status: "active" };
const SUMS = { subscribesSumm: 50, postsSumm: 12.5, messagesSumm: 100.255, streamsSumm: 0, tipsSumm: 7, totalSumm: 169.75, lastActivity: "2026-10-15T08:00:00+00:00" };

describe("fan info rows", () => {
  it.each([
    ["paid, renewing", fan(SUB), [["Current subscription", "$9.99"], ["Started", "Jan 5, 2026"], ["Total duration", "10 months"], ["Renews", "Nov 5, 2026"], ["Rebill", "On"]]],
    ["free, rebill off by status", fan({ ...SUB, price: 0, status: "expired" }), [["Current subscription", "free"], ["Started", "Jan 5, 2026"], ["Total duration", "10 months"], ["Renews", "Nov 5, 2026"], ["Rebill", "Off"]]],
    ["expired: the expiry date, rebill off", fan({ ...SUB, expiredAt: "2026-09-01T10:00:00+00:00", renewedAt: null, status: undefined }), [["Current subscription", "$9.99"], ["Started", "Jan 5, 2026"], ["Total duration", "10 months"], ["Expired", "Sep 1, 2026"], ["Rebill", "Off"]]],
    ["no status: rebill from renewedAt; duration from the user", fan({ subscribePrice: 5, renewedAt: "2026-11-01T10:00:00+00:00", expiredAt: "2026-11-01T10:00:00+00:00" }, { subscribedOnDuration: "2 months" }), [["Current subscription", "$5.00"], ["Total duration", "2 months"], ["Renews", "Nov 1, 2026"], ["Rebill", "On"]]],
    ["no subscription data", fan(null), []],
  ] as const)("subscription: %s", (_, u, want) => {
    expect(fanInfoRows(u, "subscription", TZ, NOW)).toEqual(want);
  });

  it.each([
    ["sums, two decimals", fan(SUMS), [["Last Activity", "Oct 15, 2026"], ["Subscriptions", "$50.00"], ["Posts", "$12.50"], ["Messages", "$100.26"], ["Streams", "$0.00"], ["Tips", "$7.00"], ["Total", "$169.75"]]],
    ["missing sums are $0.00; last activity falls back to lastSeen", fan({}, { lastSeen: "2026-10-16T08:00:00+00:00" }), [["Last Activity", "Oct 16, 2026"], ["Subscriptions", "$0.00"], ["Posts", "$0.00"], ["Messages", "$0.00"], ["Streams", "$0.00"], ["Tips", "$0.00"], ["Total", "$0.00"]]],
    ["no subscription data, no last seen", fan(null), []],
  ] as const)("earnings: %s", (_, u, want) => {
    expect(fanInfoRows(u, "earnings", TZ, NOW)).toEqual(want);
  });
});

describe("fan info modal", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
    vi.mocked(relay.get).mockReset();
  });
  const setup = (accountId: string | null = "acc1") => {
    document.body.innerHTML = "";
    const holder = document.body.appendChild(document.createElement("span"));
    fanDescription(document, holder, 'Subscription from <a href="https://onlyfans.com/fanone">Fan One</a>', ACTIVE);
    bindFanInfo(document, { accountId, tz: TZ });
    return holder.querySelector("a")!;
  };
  const modal = () => document.getElementById("oi-fan-info");
  const list = () => [...modal()!.querySelectorAll(".b-fans__item__list__item")].map((r) => [...r.children].map((c) => c.textContent!.trim()));
  const settle = () => new Promise((r) => setTimeout(r, 0));

  it("click opens it with the fan's header, reads the fan over GET, shows Subscription then Earnings; Offers disabled", async () => {
    vi.mocked(relay.get).mockResolvedValue({ ...fan({ ...SUB, ...SUMS }), avatar: null });
    const link = setup();
    const ev = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 });
    link.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
    expect(modal()!.querySelector(".g-user-name")!.textContent!.trim()).toBe("Fan One");
    expect(modal()!.querySelector(".g-user-username")!.textContent!.trim()).toBe("@fanone");
    expect(modal()!.querySelector(".b-fans__item__list")!.textContent).toBe("Loading…");
    expect(relay.get).toHaveBeenCalledWith("/api/of/v2/users/1", { accountId: "acc1" });
    await settle();
    expect(list()).toEqual([["Current subscription", "$9.99"], ["Started", "Jan 5, 2026"], ["Total duration", "10 months"], ["Renews", "Nov 5, 2026"], ["Rebill", "On"]]);
    const tabs = [...modal()!.querySelectorAll<HTMLButtonElement>("[data-oi-fan-tab]")];
    expect(tabs.map((t) => [t.textContent!.trim(), t.disabled, t.classList.contains("m-current")])).toEqual([["Subscription", false, true], ["Earnings", false, false], ["Offers", true, false]]);
    const row = modal()!.querySelector(".b-tabs__nav__list")!;
    expect([row.matches(".b-dragscroll[data-v-7dac08ac]"), [...row.children].map((li) => li.getAttribute("style"))]).toEqual([true, Array(3).fill("flex:1 1 0;min-width:0")]);
    expect([modal()!.querySelector(".modal-dialog")!.classList.contains("modal-md"), modal()!.querySelector<HTMLElement>(".modal-backdrop")!.style.opacity]).toEqual([true, "0.8"]);
    tabs[1].click();
    expect(list()[0][0]).toBe("Last Activity");
    expect(list().at(-1)).toEqual(["Total", "$169.75"]);
    modal()!.querySelector<HTMLButtonElement>(".modal-footer button")!.click();
    expect(modal()).toBeNull();
  });

  it("Esc and the backdrop close it; a modifier click leaves the link alone; no model or a failed read says so", async () => {
    vi.mocked(relay.get).mockRejectedValue(new Error("boom"));
    const link = setup();
    link.click();
    await settle();
    expect(modal()!.querySelector(".b-fans__item__list")!.textContent).toBe("Could not load: boom");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(modal()).toBeNull();
    link.click();
    modal()!.querySelector<HTMLElement>(".modal-backdrop")!.click();
    expect(modal()).toBeNull();
    const meta = new MouseEvent("click", { bubbles: true, cancelable: true, metaKey: true });
    link.dispatchEvent(meta);
    expect([meta.defaultPrevented, modal()]).toEqual([false, null]);
    vi.mocked(relay.get).mockClear();
    setup(null).click();
    expect(modal()!.querySelector(".b-fans__item__list")!.textContent).toBe("Could not load: no model selected");
    expect(relay.get).not.toHaveBeenCalled();
  });
});
