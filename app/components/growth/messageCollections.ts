export const MAX_COLLECTIONS = 10;

export const COLLECTION_INFO = {
  title: "What is a collection",
  lead: "Adding more content collection can make your dialogue appear more human-like.",
  body: "Add multiple content collections. Each time a fan hits the rule, we will randomly select a piece of information to send. Therefore, fans will not frequently receive the same information, creating a more authentic chat experience that doesn't feel like communicating with a machine.",
};

export const MEDIA_PRICE_NOTE = "Sent with the first message of every collection.";

export const SHARED_FOLLOW_UPS_NOTE = "Sent after every collection.";

export const collectionName = (i: number) => `Collection${i + 1}`;

export interface Collections<T> {
  items: T[];
  ids: number[];
  nextId: number;
  selected: number;
}

export const collectionIds = (n: number) => ({ ids: Array.from({ length: n }, (_, i) => i), nextId: n });

export type CollectionAction =
  | { type: "add" }
  | { type: "select"; i: number }
  | { type: "remove"; i: number };

export const canAddCollection = (n: number) => n < MAX_COLLECTIONS;
export const canDeleteCollection = (n: number) => n > 1;

export function collectionsReducer<T>(s: Collections<T>, a: CollectionAction, blank: T): Collections<T> {
  const n = s.items.length;
  switch (a.type) {
    case "add":
      return canAddCollection(n)
        ? { items: [...s.items, blank], ids: [...s.ids, s.nextId], nextId: s.nextId + 1, selected: n } : s;
    case "select": return a.i >= 0 && a.i < n ? { ...s, selected: a.i } : s;
    case "remove": {
      if (!canDeleteCollection(n) || a.i < 0 || a.i >= n) return s;
      const items = s.items.filter((_, j) => j !== a.i);
      return { items, ids: s.ids.filter((_, j) => j !== a.i), nextId: s.nextId, selected: s.selected > a.i ? s.selected - 1 : Math.min(s.selected, items.length - 1) };
    }
  }
}
