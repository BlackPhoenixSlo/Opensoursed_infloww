export function extendQueryResult<Q extends object, E extends object>(
  query: Q,
  extras: E,
): Omit<Q, keyof E> & E {
  return new Proxy(query as unknown as Omit<Q, keyof E> & E, {
    get(target, prop) {
      if (Reflect.has(extras, prop)) return Reflect.get(extras, prop, extras);
      return Reflect.get(target, prop, target);
    },
    has(target, prop) {
      return Reflect.has(extras, prop) || Reflect.has(target, prop);
    },
    ownKeys(target) {
      return [...new Set([...Reflect.ownKeys(target), ...Reflect.ownKeys(extras)])];
    },
    getOwnPropertyDescriptor(target, prop) {
      if (Reflect.has(extras, prop)) return Reflect.getOwnPropertyDescriptor(extras, prop);
      return Reflect.getOwnPropertyDescriptor(target, prop);
    },
  });
}
