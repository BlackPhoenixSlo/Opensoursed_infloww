const CREATOR_HUB = {
  "plans-promos": "/creator/plans",
  "tracking-links": "/creator/trackinglinks",
  subscribers: "/creator/subscribers",
  followers: "/creator/followers",
  streaming: "/creator/streaming",
  management: "/creator/management",
  uploads: "/creator/uploads",
  lists: "/lists",
  vault: "/creator/vault",
  messages: "/messages",
  "profile-statistics": "/creator/stats/overview",
  earnings: "/creator/wallet/payouts",
  "top-supporters": "/creator/topsupporters",
  "tax-documentation": "/creator/payout/documentation",
  back: "/creator",
};

export const MENU = {
  "creator-dashboard": "/creator",
  ...Object.fromEntries(Object.entries(CREATOR_HUB).map(([k, v]) => [`creator-dashboard-${k}`, v])),
  settings: "/settings/account",
  lists: "/lists",
  "vault-back": "/creator",
  "scheduled-back": "/creator",
  "tracking-links": "/creator/trackinglinks",
  coperformers: "/creator/coperformers",
  "coperformers-new": "/creator/coperformers/new",
  profile: "/{username}",
  subscriptions: "/subscriptions",
  "scheduled-posts": "/scheduled",
  notifications: "/notifications",
  message: "/messages",
  bookmarks: "/bookmarks",
  payments: "/settings/payments",
  "balance-payment-methods": "/settings/payments",
  "balance-earnings-payouts": "/creator/wallet/payouts",
  "media-vault": "/creator/vault",
  messages: "/messages",
  "profile-statistics": "/creator/stats/overview",
  "earning-statistics": "/creator/stats/earnings",
  "tax-documentation": "/creator/payout/documentation",
};

export const TABS = [
  ["statistics", (p) => p.section === "statistics", { overview: "/creator/stats/overview", content: "/creator/stats/content", audience: "/creator/stats/audience", earnings: "/creator/stats/earnings", streams: "/creator/stats/streams" }],
  ["co-performers", (p) => p.section === "creator" && /^coperformers(?:\/|$)/.test(p.sub), { "co-performers": "/creator/coperformers", requests: "/creator/coperformers/requests" }],
  ["wallet", (p) => p.section === "creator" && /^wallet(?:\/|$)/.test(p.sub), { payouts: "/creator/wallet/payouts", "wallet history": "/creator/wallet/history" }],
  ["profile", (p) => p.section === "profile", { posts: "/{username}", media: "/{username}/media", followers: "/{username}/followers", following: "/{username}/following" }],
];

const SELECTORS = [
  [".notifications.dropdown-trigger", "/notifications"],
  [".cp-choice:has(> .cp-choice-ic.manual)", "/creator/coperformers/new/manual"],
  [".cp-choice:has(> .cp-choice-ic.request)", "/creator/coperformers/new/request"],
  [".cp-choice:has(> .cp-choice-ic.sign)", "/creator/coperformers/new/sign"],
  [".cv-actions > .btn", "/creator/coperformers/new"],
  [".cp-footer > .btn.solid-grey, .cp-reqform-footer > .btn.solid-grey", "/creator/coperformers/new"],
  [".profile-stat.pointer, .creator-stat.pointer", "/{username}/followers"],
  [".creator-name-container > .creator-avatar.pointer, .creator-name-container > .creator-name.pointer", "/{username}"],
  [".message-content-header .back-button", "/messages"],
  [".input-container .form-look > i.fa-pencil", "/settings/account"],
  ["app-nav-bar-top .middle-side > a.sm-mobile-visible, app-nav-bar-mobile .nav-bar-item:has(.fa-house-window)", "/home"],
];

const SHOWN = 'button.segment.active, .bubble.active, [data-menu-item="settings"]:not(:has(> .fa-chevron-left)), .nav-bar-item[data-menu-item="message"], app-nav-bar-top .middle-side > a.sm-mobile-visible';

export const labelOf = (el) => el.textContent.replace(/\s+/g, " ").trim().toLowerCase();

export function menuWires(doc, { page, here, shown, go, taken, missed }) {
  const out = [];
  const overlaps = (el) => taken.some((w) => w.contains(el) || el.contains(w));
  const free = (el) => !overlaps(el) && (el.closest("a")?.getAttribute("href") ?? "#") === "#";
  const wire = (el, target, what) => {
    if (!target || !free(el)) return;
    const href = go(target);
    if (!href) return void missed.add(`${what} -> ${target}`);
    if (href !== here) out.push([el, "oi-state-link", href, "Open"]);
  };
  for (const el of doc.querySelectorAll("[data-menu-item]")) {
    const name = el.getAttribute("data-menu-item");
    if (Object.hasOwn(MENU, name)) wire(el, MENU[name], `menu ${name}`);
  }
  for (const [sel, target] of SELECTORS) for (const el of doc.querySelectorAll(sel)) wire(el, target, `selector ${sel}`);
  for (const el of doc.querySelectorAll(SHOWN)) if (free(el) && !out.some(([w]) => w === el)) out.push([el, "oi-state-link", shown, "Open"]);
  const scope = TABS.find(([, match]) => match(page));
  if (scope)
    for (const el of doc.querySelectorAll(".tab-nav-item, .tab-nav-item2")) {
      const label = labelOf(el);
      if (Object.hasOwn(scope[2], label)) wire(el, scope[2][label], `tab ${scope[0]} "${label}"`);
    }
  return out;
}

export function openDropdowns(doc) {
  for (const el of doc.querySelectorAll(".transparent-dropdown > .dropdown-title, .transparent-dropdown:has(> .dropdown-list) > :is(div.btn, div.bubble, div.pointer), .fansly-chip.transparent-dropdown, .media-dropdown:has(> .dropdown-list), div.balance-dropdown, .user-account > .avatar-container")) if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "0");
}
