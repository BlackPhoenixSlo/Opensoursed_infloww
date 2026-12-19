"use client";

import { errText } from "@/lib/errText";
import { avatarOf, type Fan, type MirrorImg } from "@/lib/ofMirrorAvatar";
import { linkUser, plain, userHref } from "@/lib/ofMirrorDom";
import { usd } from "@/lib/ofMirrorMoney";
import { dateOf, dayText, isObj, num } from "@/lib/ofMirrorStatsDom";
import { openModal } from "@/lib/ofMirrorWrites";
import { relay } from "@/lib/relay";

export type StatementUser = Fan & { isActive?: boolean | null; isDeleted?: boolean | null };
export type DescPart = { text: string; fan?: true };

export const FAN_INFO = "data-oi-fan-info";
const CUT = "\uE000";

export const fanGrey = (u: StatementUser | null | undefined) => !!u && (!!u.isDeleted || u.isActive === false);
export const fanKey = (u: StatementUser | null | undefined) => (u?.id != null && u.id !== "" ? String(u.id) : u?.username || null);

function pathOf(href: string | null) {
  try {
    return href ? new URL(href, "https://onlyfans.com").pathname.replace(/^\/+|\/+$/g, "").toLowerCase() : "";
  } catch {
    return "";
  }
}

export function descriptionParts(html: string | null | undefined, user: StatementUser | null | undefined): DescPart[] {
  const text = plain(html);
  if (!text) return [];
  if (!fanKey(user)) return [{ text }];
  const body = new DOMParser().parseFromString(html!, "text/html").body;
  const name = (user!.name ?? "").trim();
  const handle = (user!.username ?? "").toLowerCase();
  const marks = [...body.querySelectorAll("a, span")].filter((el) => el.textContent?.trim());
  const mark =
    marks.find((el) => (handle && pathOf(el.getAttribute("href")) === handle) || (!!name && el.textContent!.trim() === name)) ??
    marks.findLast((el) => el.tagName === "A") ??
    marks.at(-1);
  let fan = "";
  let rest = text;
  if (mark) {
    fan = mark.textContent!.trim();
    mark.replaceWith(CUT);
    rest = plain(body.innerHTML);
  } else if (name && text.includes(name)) {
    fan = name;
    const at = text.lastIndexOf(name);
    rest = text.slice(0, at) + CUT + text.slice(at + name.length);
  }
  if (!fan || !rest.includes(CUT)) return [{ text }];
  const [before, after] = rest.split(CUT, 2);
  return [{ text: before }, { text: fan, fan: true as const }, { text: after }].filter((p) => p.text);
}

const seeds = new WeakMap<Element, StatementUser>();

export function markFan(els: Iterable<Element>, u: StatementUser) {
  const key = fanKey(u);
  if (!key) return;
  for (const el of els) {
    el.setAttribute(FAN_INFO, key);
    el.setAttribute("data-oi-wired", "");
    el.classList.add("g-pointer-cursor");
    seeds.set(el, u);
  }
}

export function fanLink(doc: Document, u: StatementUser, text: string): HTMLAnchorElement {
  const a = doc.createElement("a");
  linkUser([a], userHref(u));
  if (!a.hasAttribute("href")) a.setAttribute("href", "#");
  const span = doc.createElement("span");
  span.textContent = text;
  a.append(span);
  markFan([a], u);
  return a;
}

export function fanDescription(doc: Document, holder: Element, html: string | null | undefined, user: StatementUser | null | undefined) {
  holder.classList.toggle("m-disabled-username", fanGrey(user));
  holder.replaceChildren(...descriptionParts(html, user).map((p) => (p.fan ? fanLink(doc, user!, p.text) : doc.createTextNode(p.text))));
}

export type FanTab = "subscription" | "earnings";
export type FanInfoUser = StatementUser & { lastSeen?: string | null; subscribedOnDuration?: string | null; subscribedOnData?: Record<string, unknown> | null };

const day = (v: unknown, tz: string | null) => {
  const d = dateOf(v);
  return d ? dayText(d, tz, false) : "";
};
const EARNINGS: [label: string, field: string][] = [
  ["Subscriptions", "subscribesSumm"], ["Posts", "postsSumm"], ["Messages", "messagesSumm"], ["Streams", "streamsSumm"], ["Tips", "tipsSumm"], ["Total", "totalSumm"],
];

export function fanInfoRows(u: FanInfoUser, tab: FanTab, tz: string | null, now: Date): [label: string, value: string][] {
  const d = isObj(u.subscribedOnData) ? u.subscribedOnData : null;
  if (tab === "earnings") {
    const last: [string, string] = ["Last Activity", day(d?.lastActivity ?? u.lastSeen, tz)];
    const sums = d ? EARNINGS.map(([label, f]): [string, string] => [label, usd(num(d[f]) ?? 0)]) : [];
    return [last, ...sums].filter(([, v]) => v);
  }
  if (!d) return [];
  const price = num(d.price ?? d.subscribePrice);
  const expired = dateOf(d.expiredAt);
  const ended = !!expired && expired.getTime() <= now.getTime();
  const rebill = typeof d.status === "string" ? d.status.trim().toLowerCase() === "active" : !ended && !!d.renewedAt;
  const rows: [string, string][] = [
    ["Current subscription", price ? usd(price) : "free"],
    ["Started", day(d.subscribeAt, tz)],
    ["Total duration", plain((d.duration as string | null | undefined) ?? u.subscribedOnDuration)],
    ended ? ["Expired", day(d.expiredAt, tz)] : ["Renews", day(d.renewedAt ?? d.expiredAt, tz)],
    ["Rebill", rebill ? "On" : "Off"],
  ];
  return rows.filter(([, v]) => v);
}

export interface FanInfoCtx {
  accountId?: string | null;
  img?: MirrorImg;
  tz?: string | null;
}

const TABS: [FanTab | "offers", string][] = [["subscription", "Subscription"], ["earnings", "Earnings"], ["offers", "Offers"]];

export function openFanInfo(doc: Document, key: string, seed: StatementUser | null, ctx: FanInfoCtx, opener?: Element) {
  let user: FanInfoUser | null = null;
  let failed: string | null = null;
  let tab: FanTab = "subscription";
  const el = (tag: string, cls = "", text?: string) => {
    const e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  let root: HTMLElement | null = null;
  const render = () => {
    if (!root) return;
    const u: FanInfoUser = user ?? seed ?? { id: key };
    const inner = el("div", "b-users__item__inner pl-0 pr-0 m-expanded");
    const head = el("div", "b-fans__item__header");
    const r1 = el("div", "b-username-row m-gap-lg");
    const name = el("span", "b-username");
    name.append(el("div", "g-user-name", ` ${plain(u.name) || u.username || ""} `));
    r1.append(name);
    const r2 = el("div", "b-username-row m-gap-clear");
    const handle = el("span", "g-user-realname__wrapper m-nowrap-text");
    handle.append(el("div", "g-user-username", u.username ? ` @${u.username} ` : ""));
    r2.append(handle);
    head.append(avatarOf(doc, u, 50, ctx.img, "m-absolute"), r1, r2);
    const nav = el("div", "b-tabs__nav m-nv m-tabs-default m-flex-width m-size-sm");
    const ul = el("ul", "b-dragscroll m-native-custom-scrollbar m-scrollbar-x m-invisible-scrollbar b-tabs__nav__list m-scroll-behavior m-reset-overscroll");
    ul.setAttribute("data-v-7dac08ac", "");
    for (const [k, text] of TABS) {
      const on = k === tab;
      const li = el("li", `b-tabs__nav__item${k === "offers" || on ? " m-no-pointer" : ""}`);
      const b = el("button", `b-tabs__nav__link m-reset-wcag-link-focus m-with-rectangle-hover m-tb-sm${on ? " m-current" : ""}${k === "offers" ? " m-disabled" : ""}`) as HTMLButtonElement;
      li.setAttribute("style", "flex:1 1 0;min-width:0");
      b.type = "button";
      b.setAttribute("data-oi-fan-tab", k);
      if (k === "offers") {
        b.disabled = true;
        b.tabIndex = -1;
      } else {
        b.setAttribute("data-oi-wired", "");
        b.addEventListener("click", () => {
          tab = k;
          render();
        });
      }
      b.append(el("span", "b-tabs__nav__text", ` ${text} `));
      li.append(b);
      ul.append(li);
    }
    nav.append(ul);
    const list = el("div", "b-fans__item__list");
    const rows = user ? fanInfoRows(user, tab, ctx.tz ?? null, new Date()) : [];
    if (!user) list.append(el("div", "empty-message", failed === null ? "Loading…" : `Could not load: ${failed}`));
    else if (!rows.length) list.append(el("div", "empty-message", "No data"));
    for (const [label, value] of rows) {
      const item = el("div", "b-fans__item__list__item");
      item.append(el("span", "b-fans__item__list__label", ` ${label} `), el("span", "", value));
      list.append(item);
    }
    inner.append(head, nav, list);
    root.replaceChildren(inner);
  };
  let close = () => {};
  const shown = openModal(
    doc,
    "oi-fan-info",
    "",
    (body) => {
      root = el("div", "b-users__item m-fans");
      body.append(root);
    },
    [{ text: "Close", className: "g-btn m-flat m-btn-gaps m-reset-width", onClick: () => close() }],
    opener,
  );
  close = shown.close;
  shown.modal.querySelector(".modal-header")?.remove();
  const dialog = shown.modal.querySelector<HTMLElement>(".modal-dialog");
  dialog?.classList.replace("modal-sm", "modal-md");
  dialog?.style.setProperty("width", "calc(100% - 16px)");
  dialog?.style.setProperty("max-width", "500px");
  shown.modal.querySelector<HTMLElement>(".modal-backdrop")?.style.setProperty("opacity", "0.8");
  render();
  if (!ctx.accountId) {
    failed = "no model selected";
    return render();
  }
  relay
    .get<unknown>(`/api/of/v2/users/${encodeURIComponent(key)}`, { accountId: ctx.accountId })
    .then((res) => {
      if (!isObj(res)) throw new Error("no such fan");
      user = { ...seed, ...(res as FanInfoUser) };
    })
    .catch((e) => (failed = errText(e)))
    .finally(() => shown.modal.isConnected && render());
}

const ctxs = new WeakMap<Document, FanInfoCtx>();

export function bindFanInfo(doc: Document, ctx: FanInfoCtx) {
  const bound = ctxs.has(doc);
  ctxs.set(doc, ctx);
  if (bound) return;
  doc.addEventListener("click", (ev) => {
    const hit = (ev.target as Element | null)?.closest?.(`[${FAN_INFO}]`);
    if (!hit || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    openFanInfo(doc, hit.getAttribute(FAN_INFO)!, seeds.get(hit) ?? null, ctxs.get(doc) ?? {}, hit);
  });
}
