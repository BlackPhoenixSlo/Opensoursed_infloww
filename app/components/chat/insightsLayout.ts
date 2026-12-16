export const INSIGHTS_BLOCKS = [
  "spending", "subscription", "profile", "lists", "notes",
  "org", "fan", "massExclude", "unsoldPpvs", "fanExtras",
  "aiProfile", "personaClaims",
] as const;

export type InsightsBlockId = (typeof INSIGHTS_BLOCKS)[number];

export const NOTES_TAB_BLOCKS: readonly InsightsBlockId[] = ["aiProfile", "personaClaims"];

const DEFAULT_HIDDEN: readonly InsightsBlockId[] = [
  "org", "fan", "massExclude", "unsoldPpvs", "fanExtras", "aiProfile", "personaClaims",
];

export type Layout = { order: InsightsBlockId[]; hidden: InsightsBlockId[]; seen: InsightsBlockId[] };

const isId = (v: unknown): v is InsightsBlockId =>
  (INSIGHTS_BLOCKS as readonly unknown[]).includes(v);

const ids = (v: unknown): InsightsBlockId[] => (Array.isArray(v) ? [...new Set(v.filter(isId))] : []);

export function parse(raw: string | null): Layout {
  let order: InsightsBlockId[] = [];
  let hiddenSeen: InsightsBlockId[] = [];
  let seen: InsightsBlockId[] = [];
  if (raw !== null) {
    try {
      const v = JSON.parse(raw) as Record<string, unknown>;
      if (Array.isArray(v.order) && Array.isArray(v.hidden)) {
        order = ids(v.order);
        hiddenSeen = ids(v.hidden);
        seen = ids(v.seen);
      }
    } catch { }
  }
  const hidden = INSIGHTS_BLOCKS.filter((id) => (seen.includes(id) ? hiddenSeen : DEFAULT_HIDDEN).includes(id));
  return { order: [...order, ...INSIGHTS_BLOCKS.filter((id) => !order.includes(id))], hidden, seen };
}

const withHidden = (layout: Layout, hide: (id: InsightsBlockId) => boolean): Layout => ({
  order: layout.order, hidden: INSIGHTS_BLOCKS.filter(hide), seen: [...INSIGHTS_BLOCKS],
});

export function toggle(layout: Layout, id: InsightsBlockId): Layout {
  const on = layout.hidden.includes(id);
  return withHidden(layout, (h) => (h === id ? !on : layout.hidden.includes(h)));
}

export function show(layout: Layout, id: InsightsBlockId): Layout {
  return layout.hidden.includes(id) ? toggle(layout, id) : layout;
}

export function reorder(layout: Layout, next: InsightsBlockId[]): Layout {
  const moved = new Set(next);
  const queue = [...next];
  return { ...layout, order: layout.order.map((id) => (moved.has(id) ? queue.shift() ?? id : id)), seen: [...INSIGHTS_BLOCKS] };
}

export function view(layout: Layout, withheld: InsightsBlockId | null) {
  const offered = layout.order.filter((id) => id !== withheld);
  const on = offered.filter((id) => !layout.hidden.includes(id));
  return {
    shown: on.filter((id) => !NOTES_TAB_BLOCKS.includes(id)),
    notes: on.filter((id) => NOTES_TAB_BLOCKS.includes(id)),
    menu: offered.map((id) => ({ id, on: !layout.hidden.includes(id) })),
  };
}
