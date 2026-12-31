import { hashKey, matchQuery, QueryCache, type DefaultError, type Query, type QueryFilters } from "@tanstack/react-query";

type KeyFilters = Parameters<QueryCache["find"]>[0];

export class KeyedQueryCache extends QueryCache {
  private byKey(filters: KeyFilters): Query | undefined {
    const q = this.get(hashKey(filters.queryKey));
    return q && matchQuery({ ...filters, queryKey: undefined }, q) ? q : undefined;
  }

  override find<T = unknown, E = DefaultError, D = T>(filters: KeyFilters): Query<T, E, D> | undefined {
    if (filters.exact === false) return super.find<T, E, D>(filters);
    return this.byKey(filters) as Query<T, E, D> | undefined;
  }

  override findAll(filters: QueryFilters = {}): Query[] {
    if (!filters.exact || !filters.queryKey) return super.findAll(filters);
    const q = this.byKey(filters as KeyFilters);
    return q ? [q] : [];
  }
}
