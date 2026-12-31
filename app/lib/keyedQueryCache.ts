import { hashKey, matchQuery, QueryCache, type DefaultError, type Query, type QueryFilters } from "@tanstack/react-query";

export class KeyedQueryCache extends QueryCache {
  override find<T = unknown, E = DefaultError, D = T>(filters: Parameters<QueryCache["find"]>[0]): Query<T, E, D> | undefined {
    return this.findAll({ exact: true, ...filters }).at(0) as Query<T, E, D> | undefined;
  }

  override findAll(filters: QueryFilters = {}): Query[] {
    if (!filters.exact || !filters.queryKey) return super.findAll(filters);
    const q = this.get(hashKey(filters.queryKey));
    return q && matchQuery({ ...filters, queryKey: undefined }, q) ? [q] : [];
  }
}
